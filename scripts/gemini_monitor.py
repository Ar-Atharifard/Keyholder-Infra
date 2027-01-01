"""Check production Psiphon HTTPS and request a Gemini reply through the customer profile."""

import argparse
import datetime as dt
import json
import os
import re
import secrets
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

from scripts.proxy_probe import EXPORT, client_config

STATUS = Path("/var/lib/keyholder-monitor/gemini.json")
PROMPT_STATUS = STATUS.with_name("gemini-prompt.json")
PROFILE = "IR | REALITY TCP | T1"
GOOGLE = "https://gemini.google.com"
TIMERS = ["keyholder-google-psiphon-probe.timer", "keyholder-google-gemini-probe.timer"]
UNIT = "keyholder-google-canary@.service"
OUTCOMES = {
    "reply",
    "region error",
    "challenge",
    "application error",
    "reply timed out",
    "submission unconfirmed",
    "Gemini error 1007",
    "probe unavailable",
}
DELIVERY_FAILURES = {"region error", "challenge", "application error", "reply timed out"}


def relay_config() -> tuple[dict, int]:
    if source := os.getenv("KEYHOLDER_PROFILES"):
        data = Path(source).read_text()
    else:
        result = subprocess.run(
            [
                "docker",
                "exec",
                "keyholder-api-1",
                "/app/.venv/bin/python",
                "-c",
                EXPORT,
                "kh_monitor",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        data = result.stdout
    if len(data) > 1024 * 1024:
        raise ValueError("Oversized monitoring subscription")
    profiles = [p for p in json.loads(data) if p.get("remarks") == PROFILE]
    if len(profiles) != 1:
        raise ValueError("Gemini monitoring profile is missing or ambiguous")
    config, (port,) = client_config(profiles)
    config["inbounds"][0].update(protocol="socks", settings={"udp": False})
    return config, port


def relay(check: bool = False) -> int | str:
    config, port = relay_config()
    if not check:
        config["inbounds"][0]["port"] = 29985
    with tempfile.TemporaryDirectory(prefix="keyholder-gemini-") as directory:
        path = Path(directory) / "probe.json"
        path.write_text(json.dumps(config))
        path.chmod(0o600)
        command = [
            os.getenv("KEYHOLDER_PROBE_BINARY", "/var/lib/marzban/xray-core/xray-kh-sockslock2"),
            "run",
            "-config",
            str(path),
        ]
        if not check:
            return subprocess.run(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=115
            ).returncode
        with subprocess.Popen(
            command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ) as process:
            try:
                for _ in range(25):
                    if process.poll() is not None:
                        break
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                            pass
                        return prompt(port, Path(directory))
                    except ConnectionRefusedError:
                        time.sleep(0.1)
                return "probe unavailable"
            finally:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()


def curl(port: int, *args: str, data: str | None = None, limit: int = 8):
    return subprocess.run(
        [
            "curl",
            "-q",
            "--silent",
            "--noproxy",
            "",
            "--proxy",
            f"socks5h://127.0.0.1:{port}",
            "--connect-timeout",
            "5",
            "--max-time",
            str(limit),
            "--max-filesize",
            "5000000",
            "--write-out",
            "%{http_code}",
            *args,
        ],
        input=data,
        capture_output=True,
        text=True,
        timeout=limit + 2,
    )


def response_outcome(body: str, marker: str) -> str:
    if re.search(r'BardErrorInfo",\[1060\b', body):
        return "region error"
    if re.search(r'BardErrorInfo",\[1007\b', body):
        return "Gemini error 1007"
    # shortcut: Gemini web frames are private. Treat format changes as probe failures.
    for line in body.splitlines():
        if not line.startswith("[["):
            continue
        for frame in json.loads(line):
            if not isinstance(frame, list) or len(frame) < 3 or frame[0] != "wrb.fr":
                continue
            payload = json.loads(frame[2]) if isinstance(frame[2], str) else None
            if (
                not isinstance(payload, list)
                or len(payload) < 5
                or not isinstance(payload[4], list)
            ):
                continue
            for candidate in payload[4]:
                if (
                    isinstance(candidate, list)
                    and len(candidate) > 1
                    and isinstance(candidate[1], list)
                    and any(
                        isinstance(text, str) and text.strip() == marker for text in candidate[1]
                    )
                ):
                    return "reply"
    return "submission unconfirmed"


def prompt(port: int, directory: Path) -> str:
    cookie = str(directory / "cookies")
    page, reply = directory / "page", directory / "reply"
    jar = ("--cookie", cookie, "--cookie-jar", cookie)
    start = curl(port, *jar, "--output", str(page), GOOGLE + "/app", limit=20)
    if start.returncode or start.stdout != "200":
        return "challenge" if start.stdout in {"302", "403", "429"} else "probe unavailable"
    source = page.read_text(errors="replace")
    build = re.search(r'"cfb2h":"([^"]+)"', source)
    session = re.search(r'"FdrFJe":"([^"]+)"', source)
    if not build or not session:
        return "submission unconfirmed"
    marker = "CANARY-" + secrets.token_hex(5).upper()
    query = urlencode(
        {"bl": build[1], "f.sid": session[1], "hl": "en", "_reqid": 100018, "rt": "c"}
    )
    message = json.dumps(
        [
            None,
            json.dumps([["Reply with exactly this text and nothing else: " + marker], None, None]),
        ]
    )
    response = curl(
        port,
        *jar,
        "--output",
        str(reply),
        "--header",
        "Origin: " + GOOGLE,
        "--header",
        "Referer: " + GOOGLE + "/",
        "--header",
        "X-Same-Domain: 1",
        "--data-urlencode",
        "f.req@-",
        GOOGLE + "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?" + query,
        data=message,
        limit=55,
    )
    if response.stdout in {"302", "403", "429"}:
        return "challenge"
    if response.returncode:
        return "reply timed out" if response.returncode == 28 else "probe unavailable"
    if response.stdout != "200":
        return "application error"
    return response_outcome(reply.read_text(errors="replace"), marker)


def google_https_ok() -> bool:
    for _ in range(2):
        response = curl(29943, "--output", "/dev/null", "https://www.google.com/generate_204")
        if response.returncode == 0 and response.stdout == "204":
            return True
    return False


def record(outcome: str, path: Path = STATUS, *, samples: int = 1) -> None:
    if outcome not in OUTCOMES:
        raise ValueError("Unknown Gemini canary outcome")
    try:
        previous = json.loads(path.read_text())
    except (OSError, ValueError):
        previous = {}
    kind = status_kind(outcome)
    streak = int(previous["streak"]) if previous.get("kind") == kind else 0
    report = {
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "kind": kind,
        "outcome": outcome,
        "streak": streak + samples,
    }
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        json.dump(report, output)
    os.replace(output.name, path)


def status_kind(outcome: str) -> str:
    if outcome == "reply":
        return "healthy"
    return "delivery" if outcome in DELIVERY_FAILURES else "monitor"


def configure() -> None:
    config = Path("/etc/keyholder/monitor.json")
    current = json.loads(config.read_text())
    failover_timer = "keyholder-psiphon-failover.timer"
    failover_service = "keyholder-psiphon-failover.service"
    failover = Path("/etc/systemd/system", failover_timer).is_file()
    timers = [*TIMERS, failover_timer] if failover else TIMERS
    jobs = ["keyholder-google-canary@psiphon.service"]
    if failover:
        jobs.append(failover_service)
    settings = {
        **current,
        "gemini_status_file": str(PROMPT_STATUS),
        "gemini_status_max_age_seconds": 900,
        "systemd_units": list(dict.fromkeys([*current.get("systemd_units", []), *timers])),
        "systemd_failed_units": list(
            dict.fromkeys(
                [
                    *current.get("systemd_failed_units", []),
                    *jobs,
                ]
            )
        ),
    }
    inventory = {
        "rootfs" + path: path
        for path in [
            "/usr/local/libexec/keyholder/gemini_monitor.py",
            *("/etc/systemd/system/" + name for name in [UNIT, *TIMERS]),
        ]
    }
    if failover:
        for path in [
            "/usr/local/libexec/keyholder/psiphon_failover.py",
            "/etc/systemd/system/" + failover_timer,
            "/etc/systemd/system/" + failover_service,
        ]:
            inventory["rootfs" + path] = path
    plans = [(config, current, settings)]
    for path in [Path("/etc/keyholder/recovery.json"), Path("/etc/keyholder/recovery-seed.json")]:
        if path.exists():
            saved = json.loads(path.read_text())
            plans.append((path, saved, {**saved, "files": {**saved.get("files", {}), **inventory}}))
    for path, before, after in plans:
        if before == after:
            continue
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
            json.dump(after, output, indent=2)
            output.write("\n")
        os.replace(output.name, path)
        print("changed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["relay", "record", "check", "psiphon", "configure"])
    parser.add_argument("outcome", nargs="?")
    args = parser.parse_args()
    try:
        if args.action == "relay" and args.outcome is None:
            return int(relay())
        if args.action == "check" and args.outcome is None:
            samples = 1
            try:
                outcome = str(relay(check=True))
                if outcome in DELIVERY_FAILURES or outcome == "Gemini error 1007":
                    first = outcome
                    time.sleep(3)
                    outcome = str(relay(check=True))
                    if first in DELIVERY_FAILURES and outcome in DELIVERY_FAILURES:
                        samples = 2
            except (OSError, ValueError, subprocess.SubprocessError):
                outcome = "probe unavailable"
            record(outcome, PROMPT_STATUS, samples=samples)
            print("Gemini canary: " + outcome)
            if (
                samples == 2
                and Path("/etc/systemd/system/keyholder-psiphon-failover.service").is_file()
            ):
                subprocess.run(
                    ["systemctl", "start", "--no-block", "keyholder-psiphon-failover.service"],
                    check=True,
                    timeout=5,
                )
            return 0
        if args.action == "psiphon" and args.outcome is None:
            if google_https_ok():
                print("Psiphon Google HTTPS: passed")
                return 0
            print("Psiphon Google HTTPS: failed twice")
            return 1
        if args.action == "configure" and args.outcome is None:
            configure()
            return 0
        if args.action == "record" and args.outcome in OUTCOMES:
            record(args.outcome)
            return 0
        parser.error("Provide one known outcome for record")
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Gemini canary failed; private diagnostics withheld.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
