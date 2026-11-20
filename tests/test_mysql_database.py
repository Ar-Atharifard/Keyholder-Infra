import json
import subprocess

import pytest

from scripts import mysql_database as mysql
from scripts import recovery


def settings():
    return {"container": "test-db", "database": "test", "defaults_file": "/run/secrets/client.cnf"}


def test_failed_dump_removes_only_its_new_file(tmp_path, monkeypatch):
    destination = tmp_path / "snapshot.sql"
    monkeypatch.setattr(
        mysql.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stderr=b"private"),
    )
    with pytest.raises(ValueError, match="private output withheld"):
        mysql.dump(settings(), destination)
    assert not destination.exists()
    destination.write_text("keep")
    with pytest.raises(FileExistsError):
        mysql.dump(settings(), destination)
    assert destination.read_text() == "keep"


def test_restore_refuses_populated_destination(monkeypatch, tmp_path):
    monkeypatch.setattr(mysql, "query", lambda *a: [{"Tables_in_test": "users"}])
    with pytest.raises(ValueError, match="initialized"):
        mysql.restore(settings(), tmp_path / "not-opened.sql")


def test_native_query_preserves_null_unicode_and_private_errors(monkeypatch):
    xml = (
        '<resultset xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<row><field name="name">مالک</field><field name="phone" xsi:nil="true"/>'
        '<field name="empty"/></row></resultset>'
    ).encode()
    monkeypatch.setattr(
        mysql.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, xml)
    )
    assert mysql.query(settings(), "SELECT synthetic") == [
        {"name": "مالک", "phone": None, "empty": ""}
    ]
    assert mysql.literal("quote'\\") == "CONVERT(0x71756f7465275c USING utf8mb4)"


def test_schema_two_bundle_contains_verified_native_snapshot(tmp_path, monkeypatch):
    config = tmp_path / "database.json"
    config.write_text(json.dumps(settings()))
    config.chmod(0o600)
    monkeypatch.setattr(recovery, "dump_mysql", lambda cfg, out: out.write_text("synthetic SQL"))
    monkeypatch.setattr(recovery, "mysql_config", lambda path: settings())
    bundle = tmp_path / "bundle"
    recovery.capture(
        {
            "service_id": "test",
            "files": {"rootfs/etc/keyholder/panel-database.json": str(config)},
            "mysql": {"databases/panel.sql": "/etc/keyholder/panel-database.json"},
        },
        bundle,
    )
    manifest = recovery.verify(bundle)
    assert manifest["schema"] == 2
    assert manifest["mysql_databases"] == [
        {"dump": "databases/panel.sql", "config": "rootfs/etc/keyholder/panel-database.json"}
    ]
    (bundle / "databases/panel.sql").write_text("corrupt")
    with pytest.raises(ValueError, match="integrity"):
        recovery.verify(bundle)
