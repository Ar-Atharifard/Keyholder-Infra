"""Run customer checks on Gate or collect their timestamped reports on the panel host."""

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FILES = {"proxy": "proxy.json", "gemini": "gemini-prompt.json"}
ROOT = Path("/var/lib/keyholder-monitor")


def collect(mode: str, root: Path = ROOT) -> None:
    result = subprocess.run(
        [
            "ssh",
            "-F",
            "/etc/keyholder/domestic-monitor.ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=4",
            "domestic",
            "status",
        ],
        capture_output=True,
        timeout=12,
        check=True,
    )
    if len(result.stdout) > 65536:
        raise ValueError("Oversized telemetry")
    report = json.loads(result.stdout)["checks"][mode]
    age = (
        dt.datetime.now(dt.timezone.utc).timestamp()
        - dt.datetime.fromisoformat(report["checked_at"]).timestamp()
    )
    if not 0 <= age < (420 if mode == "proxy" else 900):
        raise ValueError("Stale Gate check")
    if mode == "proxy":
        profiles = report["profiles"]
        if not isinstance(profiles, dict) or (not profiles and not report.get("error")):
            raise ValueError("Missing profile checks")
        for item in profiles.values():
            if type(item["healthy"]) is not bool or type(item["failures"]) is not int:
                raise ValueError("Invalid profile check")
    elif (
        report["kind"] not in {"healthy", "delivery", "monitor"}
        or type(report["streak"]) is not int
        or (report["kind"] == "healthy") != (report["outcome"] == "reply")
    ):
        raise ValueError("Invalid Gemini check")
    target = root / FILES[mode]
    if target.exists() and json.loads(target.read_text())["checked_at"] >= report["checked_at"]:
        return
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False) as output:
        json.dump(report, output)
    os.replace(output.name, target)


if __name__ == "__main__":
    if sys.argv[1] != "collect":
        os.environ["KEYHOLDER_PROFILES"] = str(
            Path(os.environ["CREDENTIALS_DIRECTORY"]) / "profiles"
        )
    if sys.argv[1] == "collect":
        try:
            collect(sys.argv[2])
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            raise SystemExit("Gate report unavailable. Previous timestamp retained.") from None
    elif sys.argv[1] == "proxy":
        from scripts import proxy_probe

        sys.argv[1:] = [
            "--binary",
            os.environ["KEYHOLDER_PROBE_BINARY"],
            "--domestic-prefix",
            "IR | ",
        ]
        raise SystemExit(proxy_probe.main())
    elif sys.argv[1] == "gemini":
        from scripts import gemini_monitor

        sys.argv[1:] = ["check"]
        raise SystemExit(gemini_monitor.main())
