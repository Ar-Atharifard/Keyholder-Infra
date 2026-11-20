"""Real SQLite/WAL and restic round trip using only disposable synthetic data."""

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


def run(root: Path, offhost: bool = False) -> dict:
    # Import the bootstrap-installed helpers, not a workstation checkout.
    sys.path.insert(0, "/usr/local/lib/keyholder-recovery")
    import recovery

    def restic(*args: str) -> bytes:
        return subprocess.run(
            ["restic", *args], capture_output=True, check=True, timeout=120
        ).stdout

    password = root / "password"
    password.write_text(secrets.token_urlsafe(32))
    password.chmod(0o600)
    for name in list(os.environ):
        if name.startswith(("RESTIC_", "B2_", "AWS_")):
            del os.environ[name]
    repository_path = "/var/lib/keyholder-lab-backup/repos/" + root.name
    repository = (
        "sftp:keyholder-lab-backup:" + repository_path if offhost else str(root / "repository")
    )
    os.environ.update(RESTIC_REPOSITORY=repository, RESTIC_PASSWORD_FILE=str(password))
    # Repository initialization exists only in this disposable test, never recovery.upload.
    restic("init")
    if offhost:
        attempted = subprocess.run(
            ["ssh", "-T", "keyholder-lab-backup", "printf KEYHOLDER_LAB_SHELL_ALLOWED"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        if b"KEYHOLDER_LAB_SHELL_ALLOWED" in attempted.stdout:
            raise ValueError("Backup account permits shell execution")
        forwarding = subprocess.run(
            ["ssh", "-T", "-W", "127.0.0.1:22", "keyholder-lab-backup"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        if forwarding.returncode == 0 or b"SSH-2.0" in forwarding.stdout:
            raise ValueError("Backup account permits TCP forwarding")
    source, work = root / "source", root / "work"
    source.mkdir(mode=0o700)
    work.mkdir(mode=0o700)
    token = secrets.token_urlsafe(32)
    expected = (
        "lab-customer",
        hashlib.sha256(token.encode()).hexdigest(),
        1073741824,
        12345,
        "active",
    )
    identity = source / "identity.json"
    identity.write_text(json.dumps({"url": "https://subscription.example.test/s/" + token}))
    identity.chmod(0o600)
    receipts = source / "receipts"
    receipts.mkdir(mode=0o700)
    (receipts / "fixture.txt").write_text("Synthetic receipt; no customer information.\n")
    database = source / "application.sqlite3"
    config = {
        "service_id": "keyholder-lab-synthetic",
        "files": {"rootfs/etc/lab/identity.json": str(identity)},
        "sqlite": {"volumes/lab/application.sqlite3": str(database)},
        "trees": {"receipts": str(receipts)},
    }
    with sqlite3.connect(database) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute(
            "CREATE TABLE customers (id TEXT PRIMARY KEY, token_hash TEXT UNIQUE, "
            "quota INTEGER, used INTEGER, status TEXT)"
        )
        writer.execute("INSERT INTO customers VALUES (?,?,?,?,?)", expected)
        writer.commit()
        if not Path(str(database) + "-wal").is_file():
            raise ValueError("WAL fixture was not created")
        # Keep the connection open so capture must read committed WAL data correctly.
        recovery.upload(config, work, root / "status.json")
    snapshot = json.loads(restic("snapshots", "--tag", "keyholder-recovery-v1", "--json"))[0]["id"]
    target = root / "downloaded"
    restic("restore", snapshot, "--target", str(target), "--verify")
    bundle = target / str(work / "bundle").lstrip("/")
    manifest = recovery.verify(bundle)
    restored = root / "restored"
    recovery.stage(bundle, restored)
    with sqlite3.connect(restored / "volumes/lab/application.sqlite3") as reader:
        if reader.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Restored database failed integrity checks")
        if reader.execute("SELECT * FROM customers").fetchall() != [expected]:
            raise ValueError("Restored identity/quota differs")
    restored_identity = restored / "rootfs/etc/lab/identity.json"
    if (
        restored_identity.read_bytes() != identity.read_bytes()
        or restored_identity.stat().st_mode & 0o077
    ):
        raise ValueError("Restored subscription identity or permissions differ")
    try:
        recovery.stage(bundle, restored)
    except FileExistsError:
        pass
    else:
        raise ValueError("Restore overwrote an existing destination")
    (bundle / "rootfs/etc/lab/identity.json").write_text("tampered")
    try:
        recovery.stage(bundle, root / "corrupt-restore")
    except ValueError:
        pass
    else:
        raise ValueError("Corrupt backup was accepted")
    if (root / "corrupt-restore").exists():
        raise ValueError("Corrupt backup wrote destination files")
    restic("check", "--read-data")
    return {
        "passed": True,
        "transport": "sftp" if offhost else "local",
        "repository_path": repository_path if offhost else "temporary-local-repository",
        "snapshot": snapshot,
        "files": len(manifest["files"]),
        "checks": (["shell_refusal", "forwarding_refusal"] if offhost else [])
        + [
            "wal",
            "identity",
            "quota",
            "subscription_url",
            "private_permissions",
            "overwrite_refusal",
            "corruption_refusal",
            "repository_read_data",
        ],
        "scope": "Synthetic recovery subsystem; application containers and tunnels not tested",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offhost", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="keyholder-lab-recovery-") as temporary:
            result = run(Path(temporary), offhost=args.offhost)
        print(json.dumps(result))
    except Exception as error:
        print(
            json.dumps(
                {
                    "passed": False,
                    "error": type(error).__name__,
                    "detail": "Raw diagnostics withheld; no production repository was used",
                }
            )
        )
        raise SystemExit(1) from None
