import base64
import datetime as dt
import json
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from path_recovery import combine, select, stalled

STATE = Path("/var/lib/keyholder-subscription-failover")
CONFIG = json.loads((STATE / "routes.json").read_text())
GATE, BACKUP, HOST = CONFIG["gate"], CONFIG["origin"], CONFIG["host"]


def healthy(url, ip):
    try:
        body = subprocess.check_output(
            [
                "curl",
                "-q",
                "--noproxy",
                "*",
                "-fsS",
                "--max-time",
                "8",
                "--max-filesize",
                "1048576",
                "-A",
                "v2rayN",
                "--connect-to",
                f"{HOST}:443:{ip}:443",
                "--config",
                "-",
            ],
            input=f"url = {json.dumps(url)}\n".encode(),
            stderr=subprocess.DEVNULL,
        ).strip()
        if b"://" not in body:
            body = base64.b64decode(body + b"===")
        return any(
            line.startswith((b"vless://", b"vmess://", b"trojan://", b"ss://"))
            and b"127.0.0.1" not in line
            for line in body.splitlines()
        )
    except (ValueError, subprocess.SubprocessError):
        return False


def main():
    data = json.loads((STATE / "probe.json").read_text())
    url = next(
        value for value in data.values() if isinstance(value, str) and value.startswith("https://")
    )
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != HOST or not parsed.path.startswith("/s/"):
        raise ValueError("Invalid probe URL")
    dry = "--test" in sys.argv
    path = STATE / "recovery.json"
    state = json.loads(path.read_text()) if path.exists() else {}

    def save():
        if not dry:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state))
            tmp.replace(path)

    try:
        raw = subprocess.check_output(
            [
                "ssh",
                "-n",
                "-F",
                "/etc/keyholder/domestic-monitor.ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=4",
                "domestic",
                "status",
            ],
            timeout=10,
        )
        report = json.loads(raw)
    except (subprocess.SubprocessError, ValueError):
        report = {}
    now = time.time()
    checks = report.get("checks", {})
    proxy = checks.get("proxy")
    if (
        proxy
        and report["guard"]["entry_permitted"]
        and 0 <= now - dt.datetime.fromisoformat(proxy["checked_at"]).timestamp() < 240
    ):
        name = stalled(report["backhauls"], proxy["profiles"], state, now)
        if name:
            unit = {"frp": "kh-t2-link", "forward": "kh-t3-link"}[name]
            print("Stalled", unit)
            if not dry:
                state[name] = state["restart"] = now
                save()
                subprocess.run(["systemctl", "try-restart", unit], timeout=18, check=True)
    token = Path("/etc/keyholder/acme/token").read_text().strip()

    def api(path, body=None):
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        request = urllib.request.Request(
            "https://api.cloudflare.com/client/v4/" + path,
            data=json.dumps(body).encode() if body else None,
            headers=headers,
            method="PATCH" if body else "GET",
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.load(response)
        if not result["success"]:
            raise RuntimeError("DNS API error")
        return result["result"]

    zones = api("zones?name=" + CONFIG["zone"])
    if len(zones) != 1:
        raise ValueError("Unexpected zone")
    records_path = f"zones/{zones[0]['id']}/dns_records"
    records = [r for r in api(f"{records_path}?name={HOST}") if r["type"] in ("A", "AAAA")]
    if len(records) != 1:
        raise ValueError("Unexpected DNS records")
    record = records[0]
    current = record["content"]
    routes = [(BACKUP, True), (GATE, False), (BACKUP, False)]
    if record["type"] != "A":
        raise ValueError("Unexpected record")
    index = routes.index((current, record["proxied"]))
    probe = checks.get("paths")
    missing = not probe or not 0 <= now - probe["at"] < 125
    if missing:
        if index != 1:
            print("Gate telemetry missing, holding DNS")
            return
        # A lost Gate must not prevent restoration of the primary path.
        probe = {"at": now, "paths": [True, False, False]}
    if probe["at"] <= state.get("sample", 0):
        return
    with ThreadPoolExecutor(3) as pool:
        checks = list(pool.map(lambda dst: healthy(url, dst), [CONFIG["edge"], GATE, BACKUP]))
    if missing and checks[1]:
        return
    ok = combine(probe["paths"], checks)
    print("Current", index, "downloads", checks, "combined", ok)
    state["sample"] = probe["at"]
    target = select(index, ok, state, now)
    if target is not None and not dry:
        addr, proxied = routes[target]
        endpoint = records_path + "/" + record["id"]
        if api(endpoint)["modified_on"] != record["modified_on"]:
            raise RuntimeError("DNS changed")
        updated = api(endpoint, {"content": addr, "proxied": proxied, "ttl": 1 if proxied else 120})
        if (updated["content"], updated["proxied"]) != routes[target]:
            raise RuntimeError("DNS mismatch")
        state.update(switched=now, candidate=None)
        print("Subscription switched to", target)
    save()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("Recovery failed: " + type(exc).__name__) from None
