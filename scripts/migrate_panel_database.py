"""Copy a frozen Marzban SQLite snapshot into an empty, initialized MySQL database."""

from __future__ import annotations

import argparse
import datetime as dt
import enum
import hashlib
import json
import os
import traceback
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateColumn


def encoded(value: Any) -> Any:
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, bytes):
        return {"bytes": value.hex()}
    raise TypeError("Unsupported database value")


def fingerprint(connection: Any, table: Any) -> dict[str, Any]:
    digest = hashlib.sha256()
    count = 0
    statement = sa.select(table).order_by(*table.primary_key.columns)
    rows = (
        json.dumps(list(row), default=encoded, sort_keys=True).encode() + b"\n"
        for row in connection.execute(statement)
    )
    # Association tables without a primary key have no guaranteed row order.
    # A covering index may change the scan order without changing any data.
    if not len(table.primary_key.columns):
        rows = sorted(rows)
    for row in rows:
        digest.update(row)
        count += 1
    return {"rows": count, "sha256": digest.hexdigest()}


def copy_database(
    source: Any, target: Any, metadata: Any, *, replace_bootstrap: bool = False
) -> dict[str, Any]:
    tables = metadata.sorted_tables
    known = set(metadata.tables) | {"alembic_version", "sqlite_sequence"}
    if set(sa.inspect(source).get_table_names()) - known:
        raise ValueError("Source contains unrecognized tables; refusing an incomplete migration")
    with source.connect() as original, target.begin() as destination:
        counts = {
            t.name: destination.scalar(sa.select(sa.func.count()).select_from(t)) for t in tables
        }
        bootstrap = {"jwt", "tls", "system"}
        if any(
            count and (not replace_bootstrap or name not in bootstrap or count != 1)
            for name, count in counts.items()
        ):
            raise ValueError("Destination must contain no application data")
        if target.dialect.name == "mysql":
            destination.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
        try:
            for table in reversed(tables):
                if counts[table.name]:
                    destination.execute(table.delete())
            expected = {}
            for table in tables:
                statement = sa.select(table).order_by(*table.primary_key.columns)
                result = original.execute(statement)
                while rows := result.fetchmany(500):
                    destination.execute(table.insert(), [dict(row._mapping) for row in rows])
                expected[table.name] = fingerprint(original, table)
            actual = {t.name: fingerprint(destination, t) for t in tables}
            if expected != actual:
                raise ValueError("Transferred rows differ from the source snapshot")
            for table in tables:
                for constraint in table.foreign_key_constraints:
                    child, parent = (
                        table.alias(),
                        next(iter(constraint.elements)).column.table.alias(),
                    )
                    terms = [
                        child.c[e.parent.name] == parent.c[e.column.name]
                        for e in constraint.elements
                    ]
                    present = [child.c[e.parent.name].is_not(None) for e in constraint.elements]
                    missing = parent.c[next(iter(constraint.elements)).column.name].is_(None)
                    query = sa.select(sa.func.count()).select_from(
                        child.outerjoin(parent, sa.and_(*terms))
                    )
                    if destination.scalar(query.where(sa.and_(*present, missing))):
                        raise ValueError("Transferred foreign keys are invalid")
        finally:
            if target.dialect.name == "mysql":
                destination.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")
    # Deleted high IDs must not be reused after changing database engines.
    if target.dialect.name == "mysql" and "sqlite_sequence" in sa.inspect(source).get_table_names():
        with source.connect() as original, target.begin() as destination:
            for name, sequence in original.exec_driver_sql("SELECT name,seq FROM sqlite_sequence"):
                if name in metadata.tables:
                    quoted = target.dialect.identifier_preparer.quote(name)
                    destination.exec_driver_sql(
                        f"ALTER TABLE {quoted} AUTO_INCREMENT={int(sequence) + 1}"
                    )
    return expected


def preserve_precision(engine: Any) -> None:
    """SQLite REAL/datetime retain more precision than MySQL's default FLOAT/DATETIME."""
    metadata = sa.MetaData()
    metadata.reflect(engine)
    with engine.begin() as connection:
        for table in metadata.tables.values():
            for column in table.columns:
                if isinstance(column.type, mysql.DATETIME) and column.type.fsp != 6:
                    column.type = mysql.DATETIME(fsp=6)
                elif isinstance(column.type, mysql.FLOAT):
                    column.type = mysql.DOUBLE()
                else:
                    continue
                definition = str(CreateColumn(column).compile(dialect=engine.dialect))
                name = engine.dialect.identifier_preparer.quote(table.name)
                connection.exec_driver_sql(f"ALTER TABLE {name} MODIFY COLUMN {definition}")
        # Marzban deletes association rows by both fields. Separate FK indexes
        # otherwise scan and lock unrelated users' selections during concurrent deletes.
        association = metadata.tables.get("exclude_inbounds_association")
        if association is not None:
            if not any(
                tuple(column.name for column in index.columns) == ("proxy_id", "inbound_tag")
                for index in association.indexes
            ):
                sa.Index(
                    "ix_kh_proxy_inbound", association.c.proxy_id, association.c.inbound_tag
                ).create(connection)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--replace-bootstrap", action="store_true")
    args = parser.parse_args()
    try:
        import app.db.models  # noqa: F401
        from app.db.base import Base

        url = os.environ["SQLALCHEMY_DATABASE_URL"]
        if not url.startswith("mysql+pymysql:") or not args.source.is_file():
            raise ValueError("Existing SQLite source and MySQL target required")
        target = sa.create_engine(url, hide_parameters=True)
        source = sa.create_engine(
            "sqlite:///file:" + str(args.source.resolve()) + "?mode=ro&uri=true"
        )
        with source.connect() as connection:
            if connection.exec_driver_sql("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Source integrity check failed")
            if connection.exec_driver_sql("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Source contains invalid foreign keys")
            source_version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar()
        with target.connect() as connection:
            if (
                connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
                != source_version
            ):
                raise ValueError("Source and destination schema versions differ")
        preserve_precision(target)
        report = copy_database(
            source, target, Base.metadata, replace_bootstrap=args.replace_bootstrap
        )
        with args.report.open("x") as stream:
            json.dump({"schema_version": source_version, "tables": report}, stream, indent=2)
        args.report.chmod(0o600)
    except Exception:
        diagnostic = args.report.with_suffix(".error.txt")
        descriptor = os.open(diagnostic, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            traceback.print_exc(file=stream)
        parser.exit(
            1, "Migration failed; private diagnostics withheld. Source remains unchanged.\n"
        )
    print("Migration and complete row/foreign-key verification passed.")


if __name__ == "__main__":
    main()
