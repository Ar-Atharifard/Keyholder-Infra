"""Root-owned SSH dispatcher; credentials stay inside the API container."""

import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def configuration() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "legacy_worker": False,
        "api_container": "keyholder-api-1",
        "status_containers": ["keyholder-api-1"],
        "container_python": "/app/.venv/bin/python",
        "api_url": "http://127.0.0.1:18000",
        "panel_access_file": "/etc/keyholder/panel-access.json",
        "backup_dir": "/var/backups/keyholder",
        "backup_retention_count": 2,
        "env_file": "/etc/keyholder/keyholder.env",
        "extra_backups": {},
        "sqlite_backups": {},
        "mysql_backups": {},
        "postgres_backup_config": None,
        "tls_tool": "/usr/local/lib/keyholder-admin/tls.py",
        "telegram_api_base": "https://api.telegram.org",
        "monitor_tool": "/usr/local/lib/keyholder-admin/monitor.py",
        "monitor_config": "/etc/keyholder/monitor.json",
        "management_bot_env": "/etc/keyholder/management-bot.env",
        "management_bot_service": "keyholder-management-bot.service",
        "dnstt_client_file": "/etc/keyholder/dnstt-personal-client.json",
    }
    file = Path(os.getenv("KEYHOLDER_HOST_CONFIG", "/usr/local/lib/keyholder-admin/host.json"))
    if file.exists():
        if file.is_symlink() or file.stat().st_uid != 0 or file.stat().st_mode & 0o077:
            raise ValueError("Host configuration must be root-owned and private")
        supplied = json.loads(file.read_text())
        if not isinstance(supplied, dict) or not supplied.keys() <= defaults.keys():
            raise ValueError("Unknown host configuration field")
        defaults.update(supplied)
    endpoint = urllib.parse.urlsplit(defaults["telegram_api_base"])
    local = endpoint.hostname in {"127.0.0.1", "::1", "localhost"}
    if (
        endpoint.scheme not in {"http", "https"}
        or not endpoint.hostname
        or (endpoint.scheme != "https" and not local)
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("Telegram API base requires HTTPS or loopback HTTP")
    return defaults


def inspect(name: str) -> dict[str, Any]:
    result = subprocess.run(
        ["docker", "inspect", name], capture_output=True, timeout=10, check=True
    )
    return json.loads(result.stdout)[0]  # type: ignore[no-any-return]


def discover_chat_id(token: str, api_base: str = "https://api.telegram.org") -> str:
    request = urllib.request.Request(
        f"{api_base.rstrip('/')}/bot{token}/getUpdates",
        headers={"User-Agent": "keyholder-alert-setup/1"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=15) as response:
        payload = json.load(response)
    if not payload.get("ok"):
        raise ValueError("Telegram rejected the bot token")
    chats: dict[str, None] = {}
    for update in payload.get("result", []):
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") == "private" and isinstance(chat.get("id"), int):
            chats[str(chat["id"])] = None
    if len(chats) != 1:
        raise ValueError("Send /start to the new bot from exactly one private account")
    return next(iter(chats))


def configure_alerts(config: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    token = str(args.get("bot_token", ""))
    chat_id = str(args.get("chat_id", ""))
    if not re.fullmatch(r"[0-9]{6,15}:[A-Za-z0-9_-]{30,100}", token):
        raise ValueError("Invalid Telegram bot token")
    if not chat_id:
        chat_id = discover_chat_id(
            token, config.get("telegram_api_base", "https://api.telegram.org")
        )
    if not re.fullmatch(r"-?[0-9]{5,20}", chat_id):
        raise ValueError("Invalid Telegram chat ID")
    write_monitor_env(
        config, {"KEYHOLDER_ALERT_BOT_TOKEN": token, "KEYHOLDER_ALERT_CHAT_ID": chat_id}
    )
    return {"configured": True, "chat_id": chat_id}


def read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


def write_env(destination: Path, values: dict[str, str]) -> None:
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".env-", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "w") as file:
            for key, value in values.items():
                file.write(f"{key}={value}\n")
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def monitor_env_path(config: dict[str, Any]) -> Path:
    settings = json.loads(Path(config["monitor_config"]).read_text())
    return Path(settings["secrets_file"])


def write_monitor_env(config: dict[str, Any], changes: dict[str, str]) -> None:
    destination = monitor_env_path(config)
    current = read_env(destination)
    current.update(changes)
    write_env(
        destination,
        {
            key: current.get(key, "")
            for key in (
                "KEYHOLDER_ALERT_BOT_TOKEN",
                "KEYHOLDER_ALERT_CHAT_ID",
                "KEYHOLDER_HEARTBEAT_URL",
            )
        },
    )


def heartbeat_url(config: dict[str, Any]) -> str:
    return read_env(monitor_env_path(config)).get("KEYHOLDER_HEARTBEAT_URL", "")


def validate_heartbeat_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or len(value) > 2048
    ):
        raise ValueError("Invalid HTTPS heartbeat URL")
    return value


def configure_management_bot(config: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    token = str(args.get("bot_token", ""))
    chat_id = str(args.get("chat_id", ""))
    if not re.fullmatch(r"[0-9]{6,15}:[A-Za-z0-9_-]{30,100}", token):
        raise ValueError("Invalid Telegram bot token")
    if not chat_id:
        chat_id = discover_chat_id(
            token, config.get("telegram_api_base", "https://api.telegram.org")
        )
    if not re.fullmatch(r"[0-9]{5,20}", chat_id):
        raise ValueError("Management bot requires one private Telegram account")
    destination = Path(config["management_bot_env"])
    write_env(
        destination,
        {
            **read_env(destination),
            "KEYHOLDER_MANAGEMENT_BOT_TOKEN": token,
            "KEYHOLDER_MANAGEMENT_ADMIN_ID": chat_id,
        },
    )
    subprocess.run(
        ["systemctl", "enable", "--now", config["management_bot_service"]],
        capture_output=True,
        timeout=20,
        check=True,
    )
    return {"configured": True, "administrator_id": chat_id}


def execute(payload: dict[str, Any]) -> dict[str, Any]:
    config = configuration()
    container = str(config["api_container"])
    operation = payload["operation"]
    if operation in {"tls-configure", "tls-status", "tls-issue"}:
        action = operation.removeprefix("tls-")
        if action == "issue":
            subprocess.run(
                ["systemctl", "start", "--no-block", "keyholder-tls.service"],
                capture_output=True,
                check=True,
                timeout=10,
            )
            return {"ok": True, "result": {"started": True}}
        result = subprocess.run(
            [sys.executable, config["tls_tool"], action],
            input=json.dumps(payload.get("args", {})).encode(),
            capture_output=True,
            check=True,
            timeout=30,
        )
        return {"ok": True, "result": json.loads(result.stdout)}
    if operation == "status":
        states = []
        for name in config["status_containers"]:
            item = inspect(name)
            states.append(
                {
                    "container": name,
                    "running": item["State"]["Running"],
                    "health": item["State"].get("Health", {}).get("Status"),
                    "image": item["Image"],
                }
            )
        return {"ok": True, "result": states}
    if operation == "panel-url":
        state = json.loads(Path(config["panel_access_file"]).read_text())
        return {"ok": True, "result": {"panel_url": state["panel_url"], "active": state["active"]}}
    if operation in {"monitor-status", "monitor-run", "system-metrics"}:
        command = [
            sys.executable,
            str(config["monitor_tool"]),
            "--config",
            str(config["monitor_config"]),
        ]
        if operation == "system-metrics":
            command.append("--metrics")
        elif operation == "monitor-status":
            command.append("--status")
        else:
            command.append("--no-notify")
        result = subprocess.run(command, capture_output=True, timeout=50, check=False)
        try:
            report = json.loads(result.stdout)
        except ValueError:
            raise ValueError("Monitor returned invalid output") from None
        return {"ok": True, "result": report}
    if operation == "monitor-control":
        args = payload.get("args", {})
        command = [
            sys.executable,
            str(config["monitor_tool"]),
            "--config",
            str(config["monitor_config"]),
            "--control",
            str(args.get("control_action", "list")),
            "--target",
            str(args.get("target", "")),
            "--hours",
            str(args.get("hours", 24)),
        ]
        if args.get("confirmed"):
            command.append("--confirmed")
        result = subprocess.run(command, capture_output=True, timeout=50, check=False)
        report = json.loads(result.stdout)
        if result.returncode:
            return {"ok": False, "error": report.get("error", "Alert control failed")}
        return {"ok": True, "result": report}
    if operation == "alerts-configure":
        return {"ok": True, "result": configure_alerts(config, payload.get("args", {}))}
    if operation == "alerts-status":
        settings = json.loads(Path(config["monitor_config"]).read_text())
        alert_env = read_env(Path(settings["secrets_file"]))
        state = {}
        state_file = Path(settings["state_file"])
        if state_file.exists():
            state = json.loads(state_file.read_text())
        timer = subprocess.run(
            ["systemctl", "is-active", "keyholder-monitor.timer"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        return {
            "ok": True,
            "result": {
                "configured": bool(
                    alert_env.get("KEYHOLDER_ALERT_BOT_TOKEN")
                    and alert_env.get("KEYHOLDER_ALERT_CHAT_ID")
                ),
                "timer_active": timer.stdout.decode().strip() == "active",
                "last_check": state.get("checked_at"),
                "active_alerts": len(state.get("alerts", {})),
                "notification_error": state.get("notification_error"),
                "heartbeat_configured": bool(alert_env.get("KEYHOLDER_HEARTBEAT_URL")),
            },
        }
    if operation == "alerts-test":
        result = subprocess.run(
            [
                sys.executable,
                str(config["monitor_tool"]),
                "--config",
                str(config["monitor_config"]),
                "--test-alert",
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if result.returncode:
            raise ValueError("Telegram test delivery failed")
        return {"ok": True, "result": {"delivered": True}}
    if operation == "heartbeat-configure":
        url = validate_heartbeat_url(str(payload.get("args", {}).get("heartbeat_url", "")))
        write_monitor_env(config, {"KEYHOLDER_HEARTBEAT_URL": url})
        return {"ok": True, "result": {"configured": True}}
    if operation == "heartbeat-test":
        url = heartbeat_url(config)
        if not url:
            raise ValueError("Heartbeat is not configured")
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            urllib.request.Request(url, headers={"User-Agent": "keyholder-monitor/1"}), timeout=15
        ):
            pass
        return {"ok": True, "result": {"delivered": True}}
    if operation == "management-bot-configure":
        return {
            "ok": True,
            "result": configure_management_bot(config, payload.get("args", {})),
        }
    if operation == "management-bot-status":
        result = subprocess.run(
            ["systemctl", "is-active", config["management_bot_service"]],
            capture_output=True,
            timeout=10,
            check=False,
        )
        return {
            "ok": True,
            "result": {
                "configured": Path(config["management_bot_env"]).exists(),
                "active": result.stdout.decode().strip() == "active",
            },
        }
    if operation == "management-bot-test":
        env = read_env(Path(config["management_bot_env"]))
        body = urllib.parse.urlencode(
            {
                "chat_id": env["KEYHOLDER_MANAGEMENT_ADMIN_ID"],
                "text": "Keyholder management bot is ready.",
            }
        ).encode()
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            urllib.request.Request(
                config["telegram_api_base"].rstrip("/")
                + "/bot"
                + env["KEYHOLDER_MANAGEMENT_BOT_TOKEN"]
                + "/sendMessage",
                data=body,
                method="POST",
            ),
            timeout=15,
        ):
            pass
        return {"ok": True, "result": {"delivered": True}}
    if operation == "backup":
        import shutil

        item = inspect(container)
        database_url = next(
            (
                entry.partition("=")[2]
                for entry in item.get("Config", {}).get("Env", [])
                if entry.startswith("KEYHOLDER_DATABASE_URL=")
            ),
            "sqlite:",
        )
        driver = database_url.partition(":")[0]
        postgres = driver in {"postgresql", "postgresql+psycopg"}
        if not postgres and driver not in {"sqlite", "sqlite+pysqlite"}:
            raise ValueError("Unsupported Keyholder database engine for backup")
        if postgres and not config["postgres_backup_config"]:
            raise ValueError("PostgreSQL backup settings are required")
        folder = Path(config["backup_dir"])
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.stat().st_uid != 0 or folder.stat().st_mode & 0o077:
            raise ValueError("Backup directory must be root-only")
        recovery = folder / datetime.datetime.now(datetime.timezone.utc).strftime(  # noqa: UP017
            "%Y%m%dT%H%M%S.%fZ"
        )
        sqlite_tool = Path(__file__).resolve().parents[1] / "backup_database.py"
        reserved = {"keyholder.env", "keyholder.sqlite3", "keyholder.pgdump"}
        with tempfile.TemporaryDirectory(dir=folder, prefix=".capture-") as staging:
            bundle = Path(staging)
            if postgres:
                subprocess.run(
                    [
                        sys.executable,
                        "/usr/local/lib/keyholder-recovery/postgres_database.py",
                        "dump",
                        "--config",
                        config["postgres_backup_config"],
                        "--file",
                        str(bundle / "keyholder.pgdump"),
                    ],
                    capture_output=True,
                    timeout=200,
                    check=True,
                )
            else:
                source = next(
                    Path(m["Source"]) / "keyholder.db"
                    for m in item["Mounts"]
                    if m["Destination"] == "/data" and m["Type"] == "volume"
                )
                subprocess.run(
                    [
                        sys.executable,
                        str(sqlite_tool),
                        "--source",
                        str(source),
                        "--destination",
                        str(bundle / "keyholder.sqlite3"),
                    ],
                    capture_output=True,
                    timeout=40,
                    check=True,
                )
            shutil.copy2(config["env_file"], bundle / "keyholder.env")
            (bundle / "keyholder.env").chmod(0o600)
            for name, source in config["extra_backups"].items():
                if Path(name).name != name or name in reserved:
                    raise ValueError("Invalid backup destination")
                shutil.copy2(source, bundle / name)
                (bundle / name).chmod(0o600)
            for name, source in config["sqlite_backups"].items():
                if Path(name).name != name or name in reserved:
                    raise ValueError("Invalid SQLite backup destination")
                subprocess.run(
                    [
                        sys.executable,
                        str(sqlite_tool),
                        "--source",
                        str(source),
                        "--destination",
                        str(bundle / name),
                    ],
                    capture_output=True,
                    timeout=40,
                    check=True,
                )
            from scripts.mysql_database import dump, load_config

            for name, settings in config["mysql_backups"].items():
                if Path(name).name != name or name in reserved:
                    raise ValueError("Invalid database backup destination")
                dump(load_config(Path(settings)), bundle / name)
            bundle.rename(recovery)
        retain = max(2, int(config["backup_retention_count"]))
        complete = sorted(
            [
                entry
                for entry in folder.iterdir()
                if entry.is_dir()
                and not entry.is_symlink()
                and re.fullmatch(r"[0-9]{8}T[0-9]{6}\.[0-9]+Z", entry.name)
                and any(
                    (entry / name).is_file() for name in ("keyholder.sqlite3", "keyholder.pgdump")
                )
                and (entry / "keyholder.env").is_file()
            ],
            reverse=True,
        )
        for entry in complete[retain:]:
            shutil.rmtree(entry)
        return {
            "ok": True,
            "result": {
                "backup": str(recovery),
                "integrity": "ok",
                "includes": [
                    "keyholder",
                    "vault-key-env",
                    *config["extra_backups"],
                    *config["sqlite_backups"],
                    *config["mysql_backups"],
                ],
            },
        }
    if operation == "personal-dnstt":
        path = Path(config["dnstt_client_file"])
        if path.is_symlink() or path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
            raise ValueError("Personal DNSTT settings must be root-owned and private")
        data = json.loads(path.read_text())
        if set(data) != {"profile_uri", "transport"}:
            raise ValueError("Invalid personal DNSTT profile")
        return {"ok": True, "result": data}
    if operation == "user-dnstt":
        raise ValueError("DNSTT is owner-only; use personal dnstt")
    worker_command = (
        ["-c", Path(__file__).with_name("worker.py").read_text()]
        if config["legacy_worker"]
        else ["-m", "keyholder.admin_operations"]
    )
    result = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "-e",
            "KEYHOLDER_OPERATOR_API_URL=" + config["api_url"],
            container,
            config["container_python"],
            *worker_command,
        ],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=60,
    )
    return json.loads(result.stdout)  # type: ignore[no-any-return]


def main() -> None:
    os.umask(0o077)
    try:
        raw = sys.stdin.buffer.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Request too large")
        payload = json.loads(raw)
        if len(raw) > 16384 and payload.get("operation") != "billing-receipt-upload":
            raise ValueError("Request too large")
        print(json.dumps(execute(payload)))
    except subprocess.TimeoutExpired:
        print(
            json.dumps(
                {
                    "ok": False,
                    "code": "operation_timeout",
                    "error": (
                        "Management command timed out. It may have completed; "
                        "check the user before retrying."
                    ),
                }
            )
        )
        raise SystemExit(1) from None
    except Exception:
        print(
            json.dumps(
                {
                    "ok": False,
                    "code": "internal_error",
                    "error": "Server operation failed; private diagnostics withheld.",
                }
            )
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
