import io
import json
import logging
import subprocess
from types import SimpleNamespace

import pytest

from scripts import management_bot
from scripts.admin import host


def test_host_timeout_is_actionable_without_leaking_command(monkeypatch, capsys):
    monkeypatch.setattr(host.os, "umask", lambda value: 0)
    monkeypatch.setattr(
        host.sys,
        "stdin",
        SimpleNamespace(buffer=io.BytesIO(b'{"operation":"user-create","args":{}}')),
    )

    def timeout(payload):
        raise subprocess.TimeoutExpired(["docker", "secret-value"], 60)

    monkeypatch.setattr(host, "execute", timeout)
    with pytest.raises(SystemExit):
        host.main()
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["code"] == "operation_timeout"
    assert "may have completed" in result["error"]
    assert "secret-value" not in output


def test_bot_logs_timeout_reason_without_customer_details(monkeypatch, caplog):
    def response(*args, **kwargs):
        return subprocess.CompletedProcess(
            [],
            1,
            json.dumps({"ok": False, "code": "operation_timeout", "error": "Timed out"}).encode(),
            b"private diagnostic",
        )

    monkeypatch.setattr(management_bot.subprocess, "run", response)
    with caplog.at_level(logging.WARNING), pytest.raises(ValueError, match="Timed out"):
        management_bot.dispatch(
            "user-create", {"username": "private-customer", "phone": "private-phone"}
        )
    assert "operation_timeout" in caplog.text
    assert "user-create" in caplog.text
    assert "private-" not in caplog.text
    assert "private diagnostic" not in caplog.text
