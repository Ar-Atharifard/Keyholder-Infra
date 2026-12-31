"""Promote a verified Psiphon standby and repair the spare independently."""

import datetime as dt
import fcntl
import ipaddress
import json
import os
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from scripts.gemini_monitor import PROMPT_STATUS, curl, google_https_ok, prompt, record, relay
else:
    from gemini_monitor import PROMPT_STATUS, curl, google_https_ok, prompt, record, relay

CONFIG = Path("/etc/keyholder-foreign-exit/google-hostname.json")
UNIT = Path("/etc/systemd/system/keyholder-google-hostname.service")
STATE = PROMPT_STATUS.with_name("psiphon-repair")
PORTS = {29930, 29931}
HELPER = UNIT.name
REJECTED_TTL = 1800
INCONCLUSIVE = {"Gemini error 1007", "submission unconfirmed", "probe unavailable"}


def systemctl(*args: str) -> None:
    subprocess.run(["systemctl", *args], check=True, timeout=55)


def atomic_write(path: Path, content: str) -> None:
    metadata = path.stat()
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            os.fchown(output.fileno(), metadata.st_uid, metadata.st_gid)
            os.fchmod(output.fileno(), metadata.st_mode & 0o777)
            output.write(content)
            output.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def probe(port: int) -> str:
    with tempfile.TemporaryDirectory(prefix="kh-psiphon-") as directory:
        try:
            return prompt(port, Path(directory))
        except (OSError, ValueError, subprocess.SubprocessError):
            return "probe unavailable"


def exit_ip(port: int) -> str:
    response = curl(port, "https://www.cloudflare.com/cdn-cgi/trace")
    fields = dict(line.split("=", 1) for line in response.stdout.splitlines() if "=" in line)
    if response.returncode or fields.get("loc") != "US":
        return ""
    try:
        address = ipaddress.ip_address(fields.get("ip", ""))
    except ValueError:
        return ""
    return str(address) if address.is_global else ""


def verify_standby(port: int, active: int, rejected: dict[str, float]) -> str:
    candidate = exit_ip(port)
    if not candidate:
        return "US exit unverified"
    if candidate == exit_ip(active):
        return "same exit as primary"
    if candidate in rejected:
        return "recently rejected exit"
    result = probe(port)
    if result == "Gemini error 1007":
        time.sleep(3)
        result = probe(port)
    if result in {"reply", "region error"} and exit_ip(port) != candidate:
        return "exit changed during verification"
    if result == "region error":
        rejected[candidate] = time.time()
        with tempfile.NamedTemporaryFile(mode="w", dir=STATE.parent, delete=False) as report:
            json.dump(rejected, report)
        Path(report.name).replace(STATE.with_suffix(".json"))
    return result


def wait_for_standby(port: int) -> bool:
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            time.sleep(2)
    else:
        return False
    return True


def promote(config: dict, server: dict, standby: int) -> None:
    original = CONFIG.read_text()
    unit = UNIT.read_text()
    updated, count = re.subn(
        r"^(Wants|After)=keyholder-google-psiphon@(?:29930|29931)\.service$",
        rf"\1=keyholder-google-psiphon@{standby}.service",
        unit,
        flags=re.M,
    )
    if count != 2:
        raise ValueError("Unexpected Google helper dependencies")
    server["port"] = standby
    candidate = json.dumps(config, indent=2) + "\n"
    subprocess.run(
        [
            "runuser",
            "-u",
            "keyholder-exit",
            "--",
            "env",
            "XRAY_LOCATION_ASSET=/var/lib/marzban/xray-core",
            "/var/lib/marzban/xray-core/xray-kh-sockslock2",
            "run",
            "-test",
            "-config",
            "stdin:",
        ],
        input=candidate,
        text=True,
        capture_output=True,
        check=True,
        timeout=12,
    )
    try:
        atomic_write(CONFIG, candidate)
        atomic_write(UNIT, updated)
        systemctl("daemon-reload")
        systemctl("restart", HELPER)
        result = relay(check=True)
        if result == "probe unavailable" and probe(29943) == "reply":
            record(result, PROMPT_STATUS)
            print("Google helper verified. Customer probe unavailable.", flush=True)
            return
        if result != "reply":
            raise ValueError("Customer profile did not receive a Gemini reply")
        record("reply", PROMPT_STATUS)
    except Exception:
        atomic_write(CONFIG, original)
        atomic_write(UNIT, unit)
        systemctl("daemon-reload")
        systemctl("restart", HELPER)
        raise
    print(f"Promoted Psiphon {standby}. Gemini replied through the customer profile.", flush=True)


def active_failed(report: dict, now: float) -> bool:
    checked = dt.datetime.fromisoformat(report["checked_at"]).timestamp()
    return 0 <= now - checked <= 900 and report["kind"] == "delivery" and report["streak"] >= 2


def main() -> None:
    with STATE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = json.loads(CONFIG.read_text())
        (outbound,) = [item for item in config["outbounds"] if item["tag"] == "PSIPHON"]
        (server,) = outbound["settings"]["servers"]
        active = server["port"]
        if active not in PORTS or server["address"] != "127.0.0.1":
            raise ValueError("Unexpected Psiphon primary")
        (standby,) = PORTS - {active}
        cache = STATE.with_suffix(".json")
        previous = json.loads(cache.read_text()) if cache.exists() else {}
        now = time.time()
        rejected = {
            ip: rejected_at
            for ip, rejected_at in previous.items()
            if 0 <= now - rejected_at < REJECTED_TTL
        }
        result = verify_standby(standby, active, rejected)
        print(f"Standby Psiphon {standby}: {result}", flush=True)
        now = time.time()
        report = json.loads(PROMPT_STATUS.read_text()) if PROMPT_STATUS.exists() else {}
        failed = bool(report and active_failed(report, now)) or not google_https_ok()
        promoted = failed and result == "reply"
        if promoted:
            promote(config, server, standby)
            standby, active = active, standby
            result = verify_standby(standby, active, rejected)
        if result == "reply":
            return
        if result in INCONCLUSIVE:
            raise SystemExit("Standby check inconclusive. Keeping the current connection.")
        if STATE.exists() and now - STATE.stat().st_mtime < 1800:
            raise SystemExit("Psiphon standby unavailable. Reconnect cooldown is active.")
        STATE.touch()
        service = f"keyholder-google-psiphon@{standby}.service"
        for _ in range(2):
            systemctl("restart", service)
            result = (
                verify_standby(standby, active, rejected)
                if wait_for_standby(standby)
                else "probe unavailable"
            )
            print(f"Reconnected standby {standby}: {result}", flush=True)
            if result == "reply" or result in INCONCLUSIVE:
                break
        if result != "reply":
            raise SystemExit("Psiphon standby unavailable.")
        if failed and not promoted:
            promote(config, server, standby)
            raise SystemExit("Psiphon promoted. Former primary awaits standby verification.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        print("Psiphon failover could not complete. Check the Google canaries.", flush=True)
        raise SystemExit(1) from None
