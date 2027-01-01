"""Export only the loopback monitoring profiles to the trusted deployment controller."""

import json
import subprocess
import sys

from scripts.proxy_probe import EXPORT


def local_profiles(profiles: list[dict]) -> list[dict]:
    selected = []
    for profile in profiles:
        name = profile["remarks"]
        if not name.startswith("IR | "):
            continue
        outbound = profile["outbounds"][0]
        if outbound["protocol"] != "vless" or outbound["streamSettings"]["security"] != "reality":
            raise ValueError("Unexpected Gate profile")
        (server,) = outbound["settings"]["vnext"]
        if server["port"] != 443:
            raise ValueError("Unexpected Gate port")
        server["address"] = "127.0.0.1"
        selected.append({"remarks": name, "outbounds": [outbound]})
    if not selected:
        raise ValueError("No Gate profiles")
    return selected


if __name__ == "__main__":
    if sys.stdout.isatty():
        raise SystemExit("Use the private deployment task")
    data = subprocess.check_output(
        ["docker", "exec", "keyholder-api-1", "/app/.venv/bin/python", "-c", EXPORT, "kh_monitor"],
        stderr=subprocess.DEVNULL,
        timeout=20,
    )
    print(json.dumps(local_profiles(json.loads(data))))
