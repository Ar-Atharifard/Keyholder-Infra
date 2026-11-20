"""Private MariaDB/MySQL snapshots through the existing database container's native tools."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = Path("/etc/keyholder/panel-database.json")


def identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", value):
        raise ValueError("Invalid database identifier")
    return "`" + value + "`"


def literal(value: str) -> str:
    return "CONVERT(0x" + value.encode().hex() + " USING utf8mb4)"


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, str]:
    info = path.lstat()
    if path.is_symlink() or info.st_mode & 0o077 or (os.geteuid() == 0 and info.st_uid != 0):
        raise ValueError("Database settings must be private and owner-controlled")
    data = json.loads(path.read_text())
    if set(data) != {"container", "database", "defaults_file"}:
        raise ValueError("Unexpected database setting")
    identifier(data["database"])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", data["container"]):
        raise ValueError("Invalid container name")
    if (
        not re.fullmatch(r"/[A-Za-z0-9_./-]+", data["defaults_file"])
        or ".." in Path(data["defaults_file"]).parts
    ):
        raise ValueError("Invalid client settings path")
    return data


def command(config: dict[str, str], tool: str, database: str | None = None) -> list[str]:
    name = database or config["database"]
    identifier(name)
    return [
        "docker",
        "exec",
        "-i",
        config["container"],
        tool,
        "--defaults-extra-file=" + config["defaults_file"],
        "--default-character-set=utf8mb4",
        name,
    ]


def query(
    config: dict[str, str], sql: str, database: str | None = None
) -> list[dict[str, str | None]]:
    result = subprocess.run(
        command(config, "mariadb", database) + ["--xml", "-e", sql],
        capture_output=True,
        check=False,
        timeout=30,
    )
    if result.returncode or len(result.stdout) > 16 * 1024 * 1024:
        raise ValueError("Database query failed; private output withheld")
    if not result.stdout.strip():
        return []
    document = ET.fromstring(result.stdout)
    return [
        {
            field.attrib["name"]: (
                None
                if field.attrib.get("{http://www.w3.org/2001/XMLSchema-instance}nil") == "true"
                else field.text or ""
            )
            for field in row.findall("field")
        }
        for row in document.findall("row")
    ]


def dump(config: dict[str, str], destination: Path) -> None:
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as output:
            args = command(config, "mariadb-dump") + [
                "--single-transaction",
                "--quick",
                "--skip-lock-tables",
                "--hex-blob",
                "--routines",
                "--events",
                "--triggers",
                "--no-tablespaces",
                "--skip-comments",
            ]
            result = subprocess.run(args, stdout=output, stderr=subprocess.PIPE, timeout=180)
            output.flush()
            os.fsync(output.fileno())
        if result.returncode or not destination.stat().st_size:
            raise ValueError("Database snapshot failed; private output withheld")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def restore(config: dict[str, str], source: Path, database: str | None = None) -> None:
    if query(config, "SHOW TABLES", database):
        raise ValueError("Refusing restoration over an initialized database")
    with source.open("rb") as stream:
        result = subprocess.run(
            command(config, "mariadb", database), stdin=stream, capture_output=True, timeout=180
        )
    if result.returncode:
        raise ValueError("Database restore failed; private output withheld")


def table_rows(
    config: dict[str, str], table: str, database: str | None = None
) -> list[dict[str, Any]]:
    return sorted(
        query(config, "SELECT * FROM " + identifier(table), database),
        key=lambda row: json.dumps(row, sort_keys=True),
    )


def verify_snapshot(config: dict[str, str], snapshot: Path, *, exact: bool = False) -> int:
    """Restore into a disposable schema and compare data without changing the live schema."""
    reference = "kh_verify_" + uuid.uuid4().hex
    query(
        config,
        "CREATE DATABASE " + identifier(reference) + " CHARACTER SET utf8mb4 COLLATE utf8mb4_bin",
    )
    try:
        restore(config, snapshot, reference)
        names = [next(iter(row.values())) for row in query(config, "SHOW TABLES", reference)]
        if exact:
            for name in names:
                if table_rows(config, name, reference) != table_rows(config, name):
                    raise ValueError("Restored snapshot differs from its source database")
        else:
            for name in (
                "proxies",
                "exclude_inbounds_association",
                "inbounds",
                "hosts",
                "jwt",
                "tls",
            ):
                if table_rows(config, name, reference) != table_rows(config, name):
                    raise ValueError("Panel credentials or selections differ from snapshot")
            sql = "SELECT id,username,data_limit,expire FROM users ORDER BY id"
            if query(config, sql, reference) != query(config, sql):
                raise ValueError("Panel identity or plans differ from snapshot")
            old, new = table_rows(config, "admins", reference), table_rows(config, "admins")
            old_usage = {row["id"]: int(row.get("users_usage") or 0) for row in old}
            new_usage = {row["id"]: int(row.get("users_usage") or 0) for row in new}
            if any(new_usage.get(key, -1) < used for key, used in old_usage.items()):
                raise ValueError("Administrator usage counter decreased")
            for rows in (old, new):
                for row in rows:
                    row.pop("users_usage", None)
            if old != new:
                raise ValueError("Panel administrator credentials differ from snapshot")
        return int(query(config, "SELECT COUNT(*) AS count FROM users", reference)[0]["count"])
    finally:
        query(config, "DROP DATABASE " + identifier(reference))


def restore_bundle(bundle: Path) -> bool:
    if __package__:
        from scripts.recovery import verify
    else:
        from recovery import verify

    manifest = verify(bundle)
    for entry in manifest.get("mysql_databases", []):
        config = load_config(Path("/" + entry["config"].removeprefix("rootfs/")))
        restore(config, bundle / entry["dump"])
    return bool(manifest.get("mysql_databases"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["dump", "restore", "restore-bundle", "disable-nodes", "map-hosts"]
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--file", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "restore-bundle":
            if args.file is None:
                raise ValueError("Bundle path required")
            restore_bundle(args.file)
        else:
            config = load_config(args.config)
            if args.action in {"dump", "restore"}:
                if args.file is None:
                    raise ValueError("Snapshot path required")
                (dump if args.action == "dump" else restore)(config, args.file)
            elif args.action == "disable-nodes":
                query(config, "UPDATE nodes SET status='disabled'")
            elif args.action == "map-hosts":
                if args.file is None:
                    raise ValueError("Address map required")
                mapping = json.loads(args.file.read_text())
                import ipaddress

                for old, new in mapping.items():
                    ipaddress.ip_address(old)
                    ipaddress.ip_address(new)
                    query(
                        config,
                        "UPDATE hosts SET address="
                        + literal(new)
                        + " WHERE address="
                        + literal(old),
                    )
    except Exception:
        parser.exit(
            1, "Database operation failed; inspect private configuration and tool status.\n"
        )
    print("Database operation completed.")


if __name__ == "__main__":
    main()
