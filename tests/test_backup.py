import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.backup_database import backup_database


def test_restored_panel_allows_writes_during_reads(tmp_path: Path) -> None:
    database = tmp_path / "restored.db"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE accounts (name TEXT)")
        db.execute("INSERT INTO accounts VALUES ('test1')")
    tasks = yaml.safe_load(
        (
            Path(__file__).parents[1] / "deploy/ansible/roles/keyholder/tasks/stages/restore.yml"
        ).read_text()
    )
    task = next(
        t for t in tasks if t["name"] == "Enable concurrent reads on the restored Marzban database"
    )
    script = task["ansible.builtin.command"]["argv"][-1]
    script = script.replace(
        "file:/var/lib/marzban/db.sqlite3?mode=rw", database.as_uri() + "?mode=rw"
    )
    subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, timeout=5)
    with sqlite3.connect(database) as reader, sqlite3.connect(database, timeout=0.1) as writer:
        assert reader.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        reader.execute("BEGIN")
        assert reader.execute("SELECT name FROM accounts").fetchall() == [("test1",)]
        writer.execute("INSERT INTO accounts VALUES ('test2')")
        writer.commit()
        reader.rollback()
        assert reader.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 2


def test_backup_includes_committed_wal_and_preserves_identity(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    target = tmp_path / "backup.db"
    with sqlite3.connect(source) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE customers (id TEXT PRIMARY KEY, token_hash TEXT)")
        db.execute("INSERT INTO customers VALUES ('fixture-id', 'fixture-hash')")
        db.commit()
        assert Path(str(source) + "-wal").stat().st_size > 0
        backup_database(source, target)
        # Source connection remains open: backup must include the committed WAL transaction.
        with sqlite3.connect(target) as restored:
            assert restored.execute("SELECT * FROM customers").fetchall() == [
                ("fixture-id", "fixture-hash")
            ]
    assert target.stat().st_mode & 0o777 == 0o600


def test_backup_refuses_overwrite_and_missing_source(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE fixture (id INTEGER)")
    target = tmp_path / "existing.db"
    target.write_bytes(b"preserve-existing-file")
    with pytest.raises(FileExistsError):
        backup_database(source, target)
    assert target.read_bytes() == b"preserve-existing-file"
    with pytest.raises(FileNotFoundError):
        backup_database(tmp_path / "missing.db", tmp_path / "new.db")
    assert not (tmp_path / "new.db").exists()


def test_failed_backup_removes_only_its_new_file(tmp_path: Path) -> None:
    source = tmp_path / "broken.db"
    source.write_bytes(b"not a SQLite database")
    target = tmp_path / "backup.db"
    with pytest.raises(sqlite3.DatabaseError):
        backup_database(source, target)
    assert not target.exists()
    assert source.read_bytes() == b"not a SQLite database"


def test_backup_refuses_same_source_and_symlink(tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE fixture (id INTEGER)")
    with pytest.raises(ValueError):
        backup_database(source, source)
    link = tmp_path / "symlink.db"
    link.symlink_to(source)
    with pytest.raises(ValueError):
        backup_database(source, link)
