"""Validate operational prerequisites and health without printing runtime secrets."""

import argparse
import datetime as dt
import json
import os
import subprocess
from pathlib import Path

UNITS = (
    "keyholder-management-bot.service",
    "keyholder-monitor.timer",
    "keyholder-proxy-probe.timer",
    "keyholder-recovery.timer",
    "keyholder-recovery-maintenance.timer",
)


def prerequisites() -> list[str]:
    errors = []
    files = [
        "/etc/keyholder/monitor.json",
        "/etc/keyholder/monitor.env",
        "/etc/keyholder/management-bot.env",
        "/etc/keyholder/recovery.json",
        "/etc/keyholder/recovery.env",
        "/etc/keyholder/recovery-password",
        "/etc/keyholder/domestic-monitor.ssh",
        "/etc/keyholder/domestic-monitor.key",
        "/etc/keyholder/domestic-monitor.known_hosts",
        "/opt/keyholder-admin/bin/python",
    ]
    files += ["/etc/systemd/system/" + unit for unit in UNITS]
    if Path("/etc/systemd/system/keyholder-tls.timer").exists():
        files += [
            "/etc/keyholder/acme/settings.json",
            "/etc/keyholder/acme/token",
            "/usr/local/bin/lego",
        ]
    for filename in files:
        path = Path(filename)
        if not path.is_file():
            errors.append("Missing: " + filename)
        elif filename.startswith("/etc/keyholder/"):
            info = path.stat()
            if path.is_symlink() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                errors.append("Require owner-controlled private file: " + filename)
    for filename in ("/var/backups/keyholder", "/var/lib/keyholder-monitor"):
        path = Path(filename)
        if not path.is_dir() or path.is_symlink():
            errors.append("Missing private service directory: " + filename)
    inventory = Path("/etc/keyholder/recovery.json")
    if inventory.is_file():
        config = json.loads(inventory.read_text())
        for kind in ("files", "sqlite", "trees"):
            for filename in config.get(kind, {}).values():
                path = Path(filename)
                exists = path.is_dir() if kind == "trees" else path.is_file()
                if not exists or path.is_symlink():
                    errors.append("Invalid recovery source: " + filename)
    return errors


def run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=100)


def health() -> list[str]:
    errors = []
    units = list(UNITS)
    if Path("/etc/systemd/system/keyholder-tls.timer").exists():
        units.append("keyholder-tls.timer")
    for unit in units:
        result = run(["systemctl", "is-active", unit])
        if result.returncode or result.stdout.strip() != "active":
            errors.append("Inactive: " + unit)
    started = dt.datetime.now(dt.timezone.utc)
    result = run(["/opt/keyholder-admin/bin/python", "-m", "scripts.monitor", "--no-notify"])
    if result.returncode not in (0, 1):
        return errors + ["Monitor execution failed; raw diagnostics withheld"]
    report = json.loads(result.stdout)
    if not isinstance(report.get("alerts"), dict) or (
        not report.get("healthy") and not report["alerts"]
    ):
        return errors + ["Monitor returned an incomplete health report"]
    checked = dt.datetime.fromisoformat(report["checked_at"])
    if checked < started:
        errors.append("Monitor report is stale")
    if any(not key.startswith("user:") for key in report.get("alerts", {})):
        errors.append("Infrastructure alerts remain; inspect the private monitor report")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prerequisites", "health"])
    args = parser.parse_args()
    try:
        errors = prerequisites() if args.phase == "prerequisites" else health()
        print(json.dumps({"ready": not errors, "errors": errors}))
        return int(bool(errors))
    except Exception as error:
        print(json.dumps({"ready": False, "phase": args.phase, "error": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
