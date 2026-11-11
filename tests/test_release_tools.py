import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from keyholder_infra import cli


def test_config_initializer_creates_keys_without_printing_or_overwriting(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / ".env"
    assert cli.main(["init-config", "--output", str(path)]) == 0
    content = path.read_text()
    values = dict(line.split("=", 1) for line in content.splitlines())
    assert len(values["KEYHOLDER_ADMIN_KEY"]) >= 32
    Fernet(values["KEYHOLDER_TOKEN_ENCRYPTION_KEY"].encode())
    assert values["KEYHOLDER_ADMIN_KEY"] not in capsys.readouterr().out
    assert path.stat().st_mode & 0o777 == 0o600
    assert cli.main(["init-config", "--output", str(path)]) == 1
    assert path.read_text() == content


def test_client_configuration_is_generic_and_backend_selection_is_explicit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "admin.json"
    config.write_text(
        json.dumps({"host": "another-server", "remote_path": "/opt/operator/host.py"})
    )
    monkeypatch.setenv("KEYHOLDER_ADMIN_CONFIG", str(config))
    args = cli.parser().parse_args(["--backend", "west", "customer", "list"])
    assert args.host == "another-server" and args.backend_id == "west"
    assert cli.remote_path() == "/opt/operator/host.py"


def test_operator_username_lookup_is_scoped_to_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    from keyholder import admin_operations as worker

    rows = [
        {
            "id": "east-customer",
            "mapping": {"backend_id": "east", "upstream_username": "alice"},
            "status": "active",
        },
        {
            "id": "west-customer",
            "mapping": {"backend_id": "west", "upstream_username": "alice"},
            "status": "active",
        },
    ]
    monkeypatch.setattr(worker, "customers", lambda: rows)
    assert (
        worker.execute("show", {"customer": "alice", "backend_id": "east"})["id"] == "east-customer"
    )
    assert (
        worker.execute("show", {"customer": "alice", "backend_id": "west"})["id"] == "west-customer"
    )
    assert worker.backend_id() == "marzban-default"
