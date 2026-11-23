"""Complete a deployment only after a fresh, complete offsite backup succeeds."""

import datetime as dt
import json
import re
import subprocess
from pathlib import Path


def run(argv: list[str], timeout: int = 90) -> bytes:
    return subprocess.run(argv, capture_output=True, check=True, timeout=timeout).stdout


def verify_inventory(config: dict, manifest: dict) -> None:
    captured = {item["path"] for item in manifest["files"]}
    required = (
        set(config.get("files", {}))
        | set(config.get("sqlite", {}))
        | set(config.get("mysql", {}))
        | set(config.get("postgres", {}))
    )
    if not required <= captured:
        raise ValueError("Required recovery files missing")
    for prefix in config.get("trees", {}):
        if not any(name.startswith(prefix + "/") for name in captured):
            raise ValueError("Required recovery tree missing or empty")
    if manifest["service_id"] != config["service_id"]:
        raise ValueError("Recovery service identity mismatch")


def main() -> int:
    stage = "backup service"
    try:
        started = dt.datetime.now(dt.timezone.utc)
        run(["systemctl", "start", "keyholder-recovery.service"], timeout=2800)
        stage = "fresh backup status"
        status = json.loads(Path("/var/lib/keyholder-recovery/status.json").read_text())
        if dt.datetime.fromisoformat(status["capture_started_at"]) < started:
            raise ValueError("Backup status predates deployment verification")
        config = json.loads(Path("/etc/keyholder/recovery.json").read_text())
        restic = [
            "systemd-run",
            "--quiet",
            "--wait",
            "--pipe",
            "--collect",
            "-p",
            "EnvironmentFile=/etc/keyholder/recovery.env",
            "/usr/bin/restic",
        ]
        stage = "offsite snapshot"
        snapshots = json.loads(
            run(
                restic
                + [
                    "snapshots",
                    "--host",
                    config["service_id"],
                    "--tag",
                    "keyholder-recovery-v1",
                    "--latest",
                    "1",
                    "--json",
                ]
            )
        )
        snapshot = snapshots[0]
        identity = snapshot["id"]
        if not re.fullmatch(r"[0-9a-f]{64}", identity):
            raise ValueError("Invalid snapshot identity")
        if dt.datetime.fromisoformat(snapshot["time"].replace("Z", "+00:00")) < started:
            raise ValueError("Offsite snapshot predates deployment verification")
        stage = "offsite inventory"
        manifest = json.loads(
            run(
                restic
                + [
                    "dump",
                    identity,
                    "/var/lib/keyholder-recovery/bundle/manifest.json",
                ]
            )
        )
        verify_inventory(config, manifest)
        print(json.dumps({"snapshot_id": identity, "verified": True}))
        return 0
    except Exception as error:
        # Tool output and exception messages can contain repository credentials.
        print(json.dumps({"stage": stage, "error": type(error).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
