"""Resume only a snapshot-pinned, exclusively owned recovery download."""

import argparse
import fcntl
import json
import os
import re
import subprocess
from pathlib import Path


class DownloadError(ValueError):
    """An operator-safe failure reason without repository output."""


def run(argv: list[str]) -> bytes:
    return subprocess.run(argv, capture_output=True, check=True, timeout=3500).stdout


def download(snapshot: str, destination: Path, bundle: Path) -> None:
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise DownloadError("Download destination must be a real directory")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(
        destination / ".download-lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
        if snapshot == "latest":
            snapshots = json.loads(
                run(
                    restic
                    + ["snapshots", "--tag", "keyholder-recovery-v1", "--latest", "1", "--json"]
                )
            )
            if len(snapshots) != 1:
                raise DownloadError("Select one explicit snapshot")
            snapshot = snapshots[0]["id"]
        if not re.fullmatch(r"[0-9a-f]{64}", snapshot):
            raise DownloadError("Invalid snapshot identity")
        checkpoint = destination / ".snapshot-id"
        if checkpoint.is_symlink():
            raise DownloadError("Snapshot checkpoint must not be a symlink")
        if checkpoint.exists():
            if checkpoint.read_text().strip() != snapshot:
                raise DownloadError("Download belongs to another snapshot; select its pinned ID")
        else:
            if any(p.name != ".download-lock" for p in destination.iterdir()):
                raise DownloadError("Unmanaged partial download; inspect before retrying")
            with checkpoint.open("x") as stream:
                stream.write(snapshot)
                stream.flush()
                os.fsync(stream.fileno())
            checkpoint.chmod(0o600)
        if any(p.is_symlink() for p in destination.rglob("*")):
            raise DownloadError("Symlink in recovery download")
        # Restic reuses matching files and repairs interrupted transfers; verification
        # is repeated even when a manifest already exists after an interrupted run.
        run(
            restic[:-1]
            + [
                "--unit=keyholder-restore-download",
                "--property=RuntimeMaxSec=3500",
                restic[-1],
                "restore",
                snapshot,
                "--tag",
                "keyholder-recovery-v1",
                "--target",
                str(destination),
                "--verify",
            ]
        )
        run(["/usr/local/sbin/keyholder-recovery", "verify", "--bundle", str(bundle)])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot")
    parser.add_argument("destination", type=Path)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    try:
        download(args.snapshot, args.destination, args.bundle)
    except Exception as error:
        print(
            json.dumps(
                {
                    "stage": "snapshot download/verification",
                    "error": type(error).__name__,
                    "reason": str(error)
                    if isinstance(error, DownloadError)
                    else "Transfer or verification failed; raw tool output withheld",
                    "action": "Retry the same pinned snapshot; never delete restored databases.",
                }
            )
        )
        return 1
    print(json.dumps({"verified": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
