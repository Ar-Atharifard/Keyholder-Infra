"""Capture and recover Keyholder using PostgreSQL's native container tools."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, BinaryIO

DEFAULT_CONFIG = Path("/etc/keyholder/postgres-database.json")
PORT = "15432"


def identifier(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", value):
        raise ValueError("Invalid PostgreSQL identifier")
    return value


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, str]:
    info = path.lstat()
    if path.is_symlink() or info.st_mode & 0o077 or (os.geteuid() == 0 and info.st_uid != 0):
        raise ValueError("PostgreSQL settings must be private and owner-controlled")
    data = json.loads(path.read_text())
    if set(data) != {"container", "database", "role"}:
        raise ValueError("Unexpected PostgreSQL setting")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", data["container"]):
        raise ValueError("Invalid container name")
    if any(identifier(data[key]) == "postgres" for key in ("database", "role")):
        raise ValueError("Use a dedicated database and application role")
    return data


def run(
    config: dict[str, str],
    command: list[str],
    *,
    source: BinaryIO | None = None,
    target: BinaryIO | None = None,
) -> bytes:
    result = subprocess.run(
        ["docker", "exec", "-i", "--user", "postgres", config["container"], *command],
        stdin=source,
        stdout=target if target is not None else subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
        check=False,
    )
    if result.returncode:
        raise ValueError("PostgreSQL command failed; private output withheld")
    return result.stdout or b""


def query(
    config: dict[str, str],
    sql: str,
    database: str | None = None,
    *,
    target: BinaryIO | None = None,
) -> bytes:
    return run(
        config,
        [
            "psql",
            "-XqAtw",
            "-v",
            "ON_ERROR_STOP=1",
            "-p",
            PORT,
            "-U",
            "postgres",
            "-d",
            database or config["database"],
            "-c",
            sql,
        ],
        target=target,
    )


def dump(config: dict[str, str], destination: Path) -> None:
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as output:
            run(
                config,
                [
                    "pg_dump",
                    "--no-password",
                    "--format=custom",
                    "--lock-wait-timeout=5s",
                    "-p",
                    PORT,
                    "-U",
                    "postgres",
                    "-d",
                    config["database"],
                ],
                target=output,
            )
            output.flush()
            os.fsync(output.fileno())
        if not destination.stat().st_size:
            raise ValueError("PostgreSQL snapshot is empty")
        with destination.open("rb") as source:
            run(config, ["pg_restore", "--list"], source=source)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def restore(config: dict[str, str], source: Path, database: str | None = None) -> None:
    target_db = identifier(database or config["database"])
    if query(
        config,
        "SELECT nspname FROM pg_namespace WHERE nspname NOT IN ('public','information_schema') "
        "AND nspname NOT LIKE 'pg_%' "
        "UNION ALL SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace",
        target_db,
    ):
        raise ValueError("Refusing restoration over an initialized PostgreSQL database")
    with source.open("rb") as stream:
        run(
            config,
            [
                "pg_restore",
                "--no-password",
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                "--no-privileges",
                "--role=" + config["role"],
                "-p",
                PORT,
                "-U",
                "postgres",
                "-d",
                target_db,
            ],
            source=stream,
        )


def fingerprint(config: dict[str, str], database: str) -> str:
    import tempfile

    tables = (
        query(
            config,
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename",
            database,
        )
        .decode()
        .splitlines()
    )
    if not {"alembic_version", "customers", "payments"} <= set(tables):
        raise ValueError("Incomplete Keyholder PostgreSQL schema")
    digest = hashlib.sha256()
    for table in tables:
        with tempfile.TemporaryFile(mode="w+b") as data:
            query(
                config,
                f"COPY (SELECT row_to_json(t)::text FROM public.{identifier(table)} t "
                'ORDER BY row_to_json(t)::text COLLATE "C") TO STDOUT',
                database,
                target=data,
            )
            data.seek(0)
            digest.update(table.encode() + b"\0")
            for block in iter(lambda: data.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def verify_snapshot(config: dict[str, str], snapshot: Path) -> int:
    reference = "kh_verify_" + uuid.uuid4().hex
    query(config, f"CREATE DATABASE {reference} OWNER {config['role']}", "postgres")
    try:
        restore(config, snapshot, reference)
        if fingerprint(config, reference) != fingerprint(config, config["database"]):
            raise ValueError("Keyholder PostgreSQL rows differ from the recovery snapshot")
        return int(query(config, "SELECT count(*) FROM customers", reference))
    finally:
        query(config, f"DROP DATABASE {reference}", "postgres")


def restore_bundle(bundle: Path) -> None:
    manifest: dict[str, Any] = json.loads((bundle / "manifest.json").read_text())
    entries = manifest["postgres_databases"]
    if len(entries) != 1:
        raise ValueError("Expected exactly one Keyholder PostgreSQL snapshot")
    entry = entries[0]
    restore(load_config(bundle / entry["config"]), bundle / entry["dump"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    for name in ("dump", "restore", "verify"):
        command = subcommands.add_parser(name)
        command.add_argument("--file", required=True, type=Path)
        command.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    command = subcommands.add_parser("restore-bundle")
    command.add_argument("--file", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "restore-bundle":
            restore_bundle(args.file)
        else:
            config = load_config(args.config)
            if args.command == "dump":
                dump(config, args.file)
            elif args.command == "restore":
                restore(config, args.file)
            else:
                print(verify_snapshot(config, args.file))
    except (OSError, ValueError, subprocess.SubprocessError, KeyError):
        parser.exit(1, "PostgreSQL recovery operation failed; private output withheld.\n")


if __name__ == "__main__":
    main()
