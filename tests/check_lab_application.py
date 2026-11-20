"""Exercise the real application image and database without production inputs."""

import base64
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def proxy_uris(response) -> list[str]:
    """Compare actual credentials/profiles, excluding the changing account-info label."""
    if response[0] != 200:
        return []
    result = []
    for line in base64.b64decode(response[1], validate=True).decode().splitlines():
        parsed = urlsplit(line)
        informational = (
            parsed.scheme == "vless"
            and parsed.hostname == "127.0.0.1"
            and parsed.port == 1
            and parsed.username == "00000000-0000-4000-8000-000000000000"
        )
        if not informational:
            result.append(line)
    return result


class LabError(ValueError):
    """A fixed, credential-free fixture failure reason."""


def check(root: Path) -> dict:
    if str(root) not in ("/var/lib/keyholder-lab/application", "/var/lib/keyholder-lab/marzban"):
        raise LabError("Use only the disposable application fixture directory")
    sys.path.insert(0, "/usr/local/lib/keyholder-recovery")
    import recovery

    def run(*argv: str) -> bytes:
        return subprocess.run(argv, cwd=root, capture_output=True, check=True, timeout=300).stdout

    panel = root.name == "marzban"
    project = "keyholder-lab-marzban" if panel else "keyholder-lab"
    username = "lab_vless" if panel else "lab_account"

    def compose(*argv: str) -> bytes:
        files = ["-f", str(root / "compose.yml")]
        if panel:
            files += ["-f", str(root / "marzban.compose.yml")]
        return run("docker", "compose", "-p", project, *files, *argv)

    env = root / ".env"
    if not env.exists():
        key = secrets.token_urlsafe(40)
        backend = {
            "id": "lab",
            "provider": "http_subscription",
            "config_ref": "lab",
            "url": "http://upstream:8080/{username}",
            "token": key,
        }
        if panel:
            backend = {
                "id": "lab",
                "provider": "marzban",
                "config_ref": "lab",
                "url": "http://127.0.0.1:8000",
                "username": "labadmin",
                "password": secrets.token_urlsafe(32),
            }
        env.write_text(
            "KEYHOLDER_ADMIN_KEY="
            + key
            + "\nKEYHOLDER_TOKEN_ENCRYPTION_KEY="
            + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
            + "\nKEYHOLDER_DATABASE_URL=sqlite:////data/keyholder.db"
            + "\nKEYHOLDER_PUBLIC_BASE_URL=http://127.0.0.1:18001"
            + "\nKEYHOLDER_PROFILE_SOURCE=upstream\nKEYHOLDER_BACKENDS="
            + json.dumps([backend])
            + "\n"
        )
        env.chmod(0o600)
    key = dict(line.split("=", 1) for line in env.read_text().splitlines())["KEYHOLDER_ADMIN_KEY"]
    if panel:
        backend = json.loads(
            dict(line.split("=", 1) for line in env.read_text().splitlines())["KEYHOLDER_BACKENDS"]
        )[0]
        (root / "panel.env").write_text(
            "UVICORN_HOST=0.0.0.0\nUVICORN_PORT=8000\n"
            "SQLALCHEMY_DATABASE_URL=sqlite:////var/lib/marzban/db.sqlite3\n"
            "XRAY_JSON=/var/lib/marzban/xray_config.json\n"
            "MARZBAN_ADMIN_PASSWORD=" + backend["password"] + "\n"
        )
        config_path = root / "xray.json"
        current_config = json.loads(config_path.read_text()) if config_path.exists() else {}
        if not any(i.get("tag") == "LAB_VLESS" for i in current_config.get("inbounds", [])):
            generated = run(
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "/usr/local/bin/xray",
                "gozargah/marzban@sha256:953700b0b91b35dcd5165072fc7029fc3c5bd6ed10d644f80d7cb9a84a9a27f1",
                "x25519",
            ).decode()
            keys = {
                line.split(":", 1)[0].strip().lower(): line.split(":", 1)[1].strip()
                for line in generated.splitlines()
                if ":" in line
            }
            config_path.write_text(
                json.dumps(
                    {
                        "log": {"loglevel": "warning"},
                        "inbounds": [
                            {
                                "tag": "LAB_VLESS",
                                "listen": "127.0.0.1",
                                "port": 12090,
                                "protocol": "vless",
                                "settings": {"clients": [], "decryption": "none"},
                                "streamSettings": {
                                    "network": "tcp",
                                    "security": "reality",
                                    "realitySettings": {
                                        "dest": "127.0.0.1:24433",
                                        "serverNames": ["lab.example.test"],
                                        "privateKey": keys["private key"],
                                        "publicKey": keys["public key"],
                                        "shortIds": ["01234567"],
                                    },
                                },
                            }
                        ],
                        "outbounds": [{"tag": "DIRECT", "protocol": "freedom"}],
                    }
                )
            )
    active_container = ""

    def request(
        path: str,
        method: str = "GET",
        body: dict | None = None,
        admin: bool = False,
        base: str = "http://127.0.0.1:18000",
        authorization: str = "",
        form: bool = False,
    ):
        # HTTP stays inside the isolated container network; credentials travel over
        # stdin, never command arguments or published host ports.
        code = """
import base64, json, sys
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError
from urllib.parse import urlencode
p=json.load(sys.stdin)
data=None
if p['body'] is not None:
    data=(urlencode(p['body']) if p['form'] else json.dumps(p['body'])).encode()
r=Request(p['base']+p['path'], method=p['method'], data=data,
          headers=p['headers'])
try:
    response=build_opener(ProxyHandler({})).open(r,timeout=3)
except HTTPError as error:
    response=error
with response:
    print(json.dumps([response.status,base64.b64encode(response.read()).decode(),dict(response.headers)]))
"""
        headers = {"Content-Type": "application/json"}
        if admin or authorization:
            headers["Authorization"] = "Bearer " + (authorization or key)
        if form:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        result = subprocess.run(
            ["docker", "exec", "-i", active_container, "/app/.venv/bin/python", "-c", code],
            input=json.dumps(
                {
                    "path": path,
                    "method": method,
                    "body": body,
                    "headers": headers,
                    "base": base,
                    "form": form,
                }
            ),
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        status, data, response_headers = json.loads(result.stdout)
        return status, base64.b64decode(data), response_headers

    def ready() -> None:
        for _ in range(40):
            try:
                if request("/health")[0] == 200:
                    return
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                pass
            time.sleep(0.5)
        raise LabError("Lab application did not become healthy")

    restored_name = project + "-restored"
    try:
        compose("run", "--rm", "api", "/app/.venv/bin/alembic", "upgrade", "head")
        compose("up", "--detach", "--pull", "never", "api", "marzban" if panel else "upstream")
        active_container = compose("ps", "--quiet", "api").decode().strip()
        ready()
        if panel:

            def authenticate():
                return request(
                    "/api/admin/token",
                    "POST",
                    {"username": "labadmin", "password": backend["password"]},
                    base="http://127.0.0.1:8000",
                    form=True,
                )

            for attempt in range(40):
                try:
                    status, body, _ = authenticate()
                    break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    if attempt == 39:
                        raise LabError("Actual panel API did not become ready") from None
                    time.sleep(0.5)
            if status != 200:
                compose(
                    "exec",
                    "-T",
                    "marzban",
                    "marzban-cli",
                    "admin",
                    "create",
                    "--username",
                    "labadmin",
                    "--sudo",
                    "--telegram-id",
                    "0",
                    "--discord-webhook",
                    "",
                )
                status, body, _ = authenticate()
            if status != 200:
                raise LabError("Actual panel authentication failed")

            def panel_request(path: str, method: str = "GET", body: dict | None = None):
                return request(
                    path, method, body, base="http://127.0.0.1:8000", authorization=panel_token
                )

            panel_token = json.loads(body)["access_token"]
            status, body, _ = panel_request("/api/hosts")
            if status != 200 or "LAB_VLESS" not in json.loads(body):
                raise LabError("Actual panel inbound was not initialized")
            if (
                panel_request(
                    "/api/hosts",
                    "PUT",
                    {
                        "LAB_VLESS": [
                            {"remark": "Lab account", "address": "192.0.2.1", "port": 9443}
                        ]
                    },
                )[0]
                != 200
            ):
                raise LabError("Actual panel host configuration failed")
            status, body, _ = panel_request(
                "/api/user",
                "POST",
                {
                    "username": username,
                    "proxies": {"vless": {"flow": "xtls-rprx-vision"}},
                    "inbounds": {"vless": ["LAB_VLESS"]},
                    "data_limit": 1073741824,
                    "expire": 1893456000,
                },
            )
            if status not in (200, 409):
                raise LabError("Actual panel account creation failed")
        if request("/admin/customers")[0] != 401:
            raise LabError("Administrative authentication is not enforced")
        if request("/admin/backends/register", "POST", {}, True)[0] != 200:
            raise LabError("Synthetic backend registration failed")
        status, body, _ = request(
            "/admin/customers",
            "POST",
            {"name": "Lab fixture", "backend_id": "lab", "upstream_username": username},
            True,
        )
        if status not in (200, 201):
            raise LabError("Synthetic account registration failed")
        account = json.loads(body)
        path = "/s/" + account["token"]
        # Marzban 0.8.4 copies its inbound before selecting the short ID on
        # its first export. Wait for a valid configured profile, not just HTTP 200.
        for _ in range(20):
            original = request(path + "?format=uri")
            profiles = proxy_uris(original)
            if profiles and (
                not panel
                or all(parse_qs(urlsplit(p).query).get("sid") == ["01234567"] for p in profiles)
            ):
                break
            time.sleep(0.5)
        else:
            raise LabError("Real subscription delivery failed")
        if panel:
            if panel_request("/api/user/" + username, "PUT", {"data_limit": 2147483648})[0] != 200:
                raise LabError("Actual panel quota update failed")
            changed = request(path + "?format=uri")
            usage = {k.lower(): v for k, v in changed[2].items()}.get("subscription-userinfo", "")
            if "total=2147483648" not in usage:
                raise LabError("Core did not reflect the actual panel quota")
            if panel_request("/api/user/" + username, "PUT", {"status": "disabled"})[0] != 200:
                raise LabError("Actual panel disable failed")
            if request(path + "?format=uri")[0] != 404:
                raise LabError("Disabled panel account still exports a subscription")
            if (
                panel_request(
                    "/api/user/" + username, "PUT", {"status": "active", "data_limit": 1073741824}
                )[0]
                != 200
            ):
                raise LabError("Actual panel reactivation failed")
            for _ in range(20):
                reactivated = request(path + "?format=uri")
                if proxy_uris(reactivated) == proxy_uris(original):
                    break
                time.sleep(0.5)
            else:
                raise LabError("Reactivation changed the original subscription")
        container = compose("ps", "--quiet", "api").decode().strip()
        info = json.loads(run("docker", "inspect", container))[0]
        data = Path(next(m["Source"] for m in info["Mounts"] if m["Destination"] == "/data"))
        with tempfile.TemporaryDirectory(prefix="keyholder-lab-app-") as temporary:
            work = Path(temporary)
            bundle, restored = work / "bundle", work / "restored"
            capture = {
                "service_id": "keyholder-lab-application",
                "containers": [container],
                "files": {"rootfs/fixture.env": str(env)},
                "sqlite": {"volumes/lab/keyholder.db": str(data / "keyholder.db")},
            }
            if panel:
                panel_container = compose("ps", "--quiet", "marzban").decode().strip()
                panel_info = json.loads(run("docker", "inspect", panel_container))[0]
                panel_data = Path(
                    next(
                        m["Source"]
                        for m in panel_info["Mounts"]
                        if m["Destination"] == "/var/lib/marzban"
                    )
                )
                capture["containers"].append(panel_container)
                capture["sqlite"]["volumes/panel/db.sqlite3"] = str(panel_data / "db.sqlite3")
                capture["files"].update(
                    {
                        "rootfs/panel.env": str(root / "panel.env"),
                        "rootfs/xray.json": str(root / "xray.json"),
                    }
                )
            recovery.capture(capture, bundle)
            manifest = recovery.verify(bundle)
            recovery.stage(bundle, restored)
            # Restore saved immutable images, without a registry lookup.
            image = manifest["images"][0]
            for saved in manifest["images"]:
                run("docker", "image", "load", "--input", str(bundle / saved["archive"]))
            compose("stop", "api", *(["marzban"] if panel else []))
            if panel:
                panel_image = next(
                    i for i in manifest["images"] if i["container"] == panel_container
                )
                run(
                    "docker",
                    "run",
                    "--detach",
                    "--name",
                    project + "-restored-panel",
                    "--network",
                    project + "_lab",
                    "--env-file",
                    str(restored / "rootfs/panel.env"),
                    "--volume",
                    str(restored / "volumes/panel") + ":/var/lib/marzban",
                    "--volume",
                    str(restored / "rootfs/xray.json") + ":/var/lib/marzban/xray_config.json:ro",
                    "--cap-drop",
                    "ALL",
                    "--security-opt",
                    "no-new-privileges:true",
                    panel_image["id"],
                )
            run(
                "docker",
                "run",
                "--detach",
                "--name",
                restored_name,
                "--network",
                ("container:" + project + "-restored-panel") if panel else project + "_lab",
                "--env-file",
                str(restored / "rootfs/fixture.env"),
                "--volume",
                str(restored / "volumes/lab") + ":/data",
                "--read-only",
                "--tmpfs",
                "/tmp",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                image["id"],
            )
            active_container = restored_name
            ready()
            # A restored panel has its own startup/migration boundary.
            for _ in range(40):
                try:
                    current = request(path + "?format=uri")
                    if proxy_uris(current) == proxy_uris(original):
                        break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    pass
                time.sleep(0.5)
            else:
                raise LabError("Restored subscription did not become ready")
            if proxy_uris(current) != proxy_uris(original):
                raise LabError("Restored subscription differs")
            for header in ("subscription-userinfo",):
                old = {k.lower(): v for k, v in original[2].items()}
                new = {k.lower(): v for k, v in current[2].items()}
                if not old.get(header) or new.get(header) != old[header]:
                    raise LabError("Restored quota/usage header differs")
            retrieved = request(
                "/admin/customers/" + account["customer"]["id"] + "/subscription", admin=True
            )
            if (
                retrieved[0] != 200
                or json.loads(retrieved[1])["subscription_url"] != account["subscription_url"]
            ):
                raise LabError("Restored permanent subscription URL differs")
            with sqlite3.connect(restored / "volumes/lab/keyholder.db") as db:
                if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise LabError("Restored real application database is corrupt")
        return {
            "passed": True,
            "checks": (
                [
                    "panel_login",
                    "panel_quota_update",
                    "disabled_account_refusal",
                    "reactivation",
                    "panel_database_and_image_restore",
                ]
                if panel
                else []
            )
            + [
                "real_image",
                "migrations",
                "admin_auth",
                "backend_registration",
                "subscription",
                "sqlite_capture",
                "saved_image_restore",
                "same_token_and_url",
                "same_quota_usage",
            ],
            "scope": "Actual core and panel SQLite recovery; node/tunnels/MySQL not tested"
            if panel
            else "Actual core with synthetic HTTP provider; Marzban/tunnels/offsite not tested",
            "provider": "marzban" if panel else "http_subscription",
        }
    finally:
        subprocess.run(["docker", "rm", "--force", restored_name], capture_output=True)
        subprocess.run(
            ["docker", "rm", "--force", project + "-restored-panel"], capture_output=True
        )
        compose("down")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(check(Path(sys.argv[1]))))
    except Exception as error:
        detail = "Application fixture failed; raw diagnostics withheld"
        if isinstance(error, LabError):
            detail = str(error)
        elif isinstance(error, subprocess.TimeoutExpired):
            operation = error.cmd[:2] if isinstance(error.cmd, (tuple, list)) else []
            if operation in (["docker", "exec"], ["docker", "image"], ["docker", "compose"]):
                detail = "Timed out during " + " ".join(operation)
        print(
            json.dumps(
                {
                    "passed": False,
                    "error": type(error).__name__,
                    "detail": detail,
                }
            )
        )
        raise SystemExit(1) from None
