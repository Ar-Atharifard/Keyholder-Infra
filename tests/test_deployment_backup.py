import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from scripts import deployment_backup as backup


@pytest.mark.parametrize("missing", ["database", "account", "identity"])
def test_offsite_inventory_rejects_incomplete_recovery(missing: str) -> None:
    config = {"service_id": "vpn", "sqlite": {"database": "db"}, "trees": {"account": "acme"}}
    manifest = {"service_id": "vpn", "files": [{"path": "database"}, {"path": "account/token"}]}
    backup.verify_inventory(config, manifest)
    if missing == "identity":
        manifest["service_id"] = "another-vpn"
    else:
        manifest["files"] = [p for p in manifest["files"] if not p["path"].startswith(missing)]
    with pytest.raises(ValueError):
        backup.verify_inventory(config, manifest)


@pytest.mark.parametrize("failure", [None, "stale", "credentials"])
def test_backup_requires_fresh_snapshot_and_never_prints_tool_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], failure: str | None
) -> None:
    config = {"service_id": "vpn", "files": {"config": "private-config"}}
    manifest = {"service_id": "vpn", "files": [{"path": "config"}]}

    def read(path: Path) -> str:
        if path.name == "recovery.json":
            return json.dumps(config)
        now = dt.datetime.now(dt.timezone.utc)
        if failure == "stale":
            now -= dt.timedelta(days=1)
        return json.dumps({"capture_started_at": now.isoformat()})

    def run(argv: list[str], timeout: int = 90) -> bytes:
        if failure == "credentials":
            raise subprocess.CalledProcessError(1, argv, stderr=b"PRIVATE_REPOSITORY_TOKEN")
        if "snapshots" in argv:
            return json.dumps(
                [{"id": "a" * 64, "time": dt.datetime.now(dt.timezone.utc).isoformat()}]
            ).encode()
        return json.dumps(manifest).encode()

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(backup, "run", run)
    assert backup.main() == (0 if failure is None else 1)
    output = capsys.readouterr().out
    assert "PRIVATE_REPOSITORY_TOKEN" not in output
    assert ("snapshot_id" in output) == (failure is None)


def test_native_database_snapshot_is_required_for_completion():
    config = {
        "service_id": "vpn",
        "mysql": {"databases/panel.sql": "/etc/keyholder/panel-database.json"},
    }
    manifest = {"service_id": "vpn", "files": []}
    with pytest.raises(ValueError, match="missing"):
        backup.verify_inventory(config, manifest)
    manifest["files"].append({"path": "databases/panel.sql"})
    backup.verify_inventory(config, manifest)
