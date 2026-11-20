import datetime as dt

import pytest
import sqlalchemy as sa

from scripts.migrate_panel_database import copy_database


def test_copy_preserves_private_values_types_and_relationships() -> None:
    metadata = sa.MetaData()
    accounts = sa.Table(
        "accounts",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(64), unique=True),
        sa.Column("quota", sa.BigInteger),
        sa.Column("created", sa.DateTime),
        sa.Column("settings", sa.JSON),
        sa.Column("credential", sa.LargeBinary),
        sa.Column("factor", sa.Float),
    )
    selections = sa.Table(
        "selections",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.ForeignKey("accounts.id")),
    )
    source, target = sa.create_engine("sqlite://"), sa.create_engine("sqlite://")
    metadata.create_all(source)
    metadata.create_all(target)
    values = {
        "id": 42,
        "name": "مالک",
        "quota": None,
        "created": dt.datetime(2026, 11, 13, 1, 2, 3, 456789),
        "settings": {"uuid": "synthetic-secret", "note": "quotes '\n"},
        "credential": b"\x00\xffsecret",
        "factor": 1.234567890123,
    }
    with source.begin() as connection:
        connection.execute(accounts.insert(), values)
        connection.execute(selections.insert(), {"id": 7, "user_id": 42})
    report = copy_database(source, target, metadata)
    assert report["accounts"]["rows"] == 1
    assert "synthetic-secret" not in str(report)
    with target.connect() as connection:
        assert dict(connection.execute(sa.select(accounts)).one()._mapping) == values
        assert connection.execute(sa.select(selections.c.user_id)).scalar() == 42
    with pytest.raises(ValueError, match="no application data"):
        copy_database(source, target, metadata)


def test_unknown_source_tables_are_never_silently_dropped() -> None:
    source, target = sa.create_engine("sqlite://"), sa.create_engine("sqlite://")
    with source.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE unknown (id INTEGER)")
    with pytest.raises(ValueError, match="unrecognized"):
        copy_database(source, target, sa.MetaData())


def test_unkeyed_associations_compare_as_rows_not_storage_order():
    from scripts.migrate_panel_database import fingerprint

    metadata = sa.MetaData()
    table = sa.Table(
        "association", metadata, sa.Column("user_id", sa.Integer), sa.Column("tag", sa.String)
    )
    first, second = sa.create_engine("sqlite://"), sa.create_engine("sqlite://")
    for engine, values in [(first, [(2, "b"), (1, "a")]), (second, [(1, "a"), (2, "b")])]:
        metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(
                table.insert(), [{"user_id": user, "tag": tag} for user, tag in values]
            )
    with first.connect() as left, second.connect() as right:
        assert fingerprint(left, table) == fingerprint(right, table)
