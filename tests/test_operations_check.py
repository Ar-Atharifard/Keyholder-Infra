import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from scripts import operations_check as checks


def test_missing_and_public_credentials_are_reported_without_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = tmp_path / "etc/keyholder/monitor.env"
    secret.parent.mkdir(parents=True)
    secret.write_text("PRIVATE_TOKEN=must-not-appear")
    secret.chmod(0o644)
    monkeypatch.setattr(checks, "Path", lambda value: tmp_path / value.lstrip("/"))
    errors = checks.prerequisites()
    assert any("private file: /etc/keyholder/monitor.env" in error for error in errors)
    assert "Missing: /etc/keyholder/management-bot.env" in errors
    assert "must-not-appear" not in str(errors)
    secret.chmod(0o600)
    assert not any("monitor.env" in error for error in checks.prerequisites())
    inventory = secret.parent / "recovery.json"
    inventory.write_text(json.dumps({"files": {"old-release": "/missing-release"}}))
    inventory.chmod(0o600)
    assert "Invalid recovery source: /missing-release" in checks.prerequisites()


@pytest.mark.parametrize("failure", [None, "unit", "stale", "infrastructure", "execution"])
def test_health_rejects_operational_failures_but_preserves_customer_warnings(
    monkeypatch: pytest.MonkeyPatch, failure: str | None
) -> None:
    def run(argv: list[str]) -> subprocess.CompletedProcess:
        if argv[0] == "systemctl":
            return subprocess.CompletedProcess(argv, int(failure == "unit"), "active", "")
        checked = dt.datetime.now(dt.timezone.utc)
        if failure == "stale":
            checked -= dt.timedelta(minutes=1)
        report = {
            "checked_at": checked.isoformat(),
            "healthy": False,
            "alerts": {"user:12:expiry": "Customer expiry warning"},
        }
        if failure == "infrastructure":
            report["alerts"]["backup:offsite"] = "Backup failed"
        return subprocess.CompletedProcess(
            argv, 2 if failure == "execution" else 1, json.dumps(report), "PRIVATE_TOKEN"
        )

    monkeypatch.setattr(checks, "run", run)
    errors = checks.health()
    assert bool(errors) == (failure is not None)
    assert "PRIVATE_TOKEN" not in str(errors)
