"""Exercise the paired acceptance script with installed-package style probe loading."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml


def test_paired_backup_includes_existing_credentials_and_is_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tasks = yaml.safe_load(
        (
            Path(__file__).parents[1] / "deploy/ansible/roles/keyholder/tasks/paired-jobs.yml"
        ).read_text()
    )
    task = next(
        item
        for item in tasks
        if item["name"] == "Include paired operational configuration in encrypted recovery"
    )
    config = tmp_path / "etc/keyholder/recovery.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"service_id": "existing", "files": {"keep": "/existing"}}))
    credentials = tmp_path / "etc/keyholder/acme"
    credentials.mkdir()
    (credentials / "token").write_text("private-fixture")
    code = task["ansible.builtin.command"]["stdin"]
    code = code.replace("/etc/", str(tmp_path / "etc") + "/")
    exec(compile(code, "<paired-backup>", "exec"), {})
    data = json.loads(config.read_text())
    assert data["service_id"] == "existing"
    assert data["files"]["keep"] == "/existing"
    assert str(credentials) in data["trees"].values()
    assert str(tmp_path / "etc/keyholder/domestic-monitor.key") not in data["files"].values()
    assert capsys.readouterr().out == "changed\n"
    exec(compile(code, "<paired-backup-repeat>", "exec"), {})
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("addresses", [["192.0.2.1"], ["192.0.2.1", "2001:db8::1"]])
@pytest.mark.parametrize("failure", [None, "empty", "export", "unhealthy"])
def test_acceptance_uses_scheduled_probe_and_reports_safe_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    addresses: list[str],
    failure: str | None,
) -> None:
    import argparse
    import subprocess

    from scripts import proxy_probe

    profiles = [
        {"remarks": "IR | fixture", "outbounds": [{"settings": {"vnext": [{"address": "old"}]}}]}
    ]
    calls = []

    def export(*args: Any, **kwargs: Any) -> bytes:
        if failure == "export":
            raise subprocess.CalledProcessError(1, ["fixture"], stderr="PRIVATE_TOKEN")
        return json.dumps(profiles).encode()

    def probe(*args: Any) -> dict:
        calls.append(args)
        return {} if failure == "empty" else {"IR | fixture": {"healthy": failure != "unhealthy"}}

    monkeypatch.setattr(subprocess, "check_output", export)
    monkeypatch.setattr(proxy_probe, "probe", probe)
    report = tmp_path / "report.json"
    args = argparse.Namespace(
        container="fixture",
        username="monitor",
        profile_prefix="IR | ",
        domestic_prefix="IR | ",
        binary=Path("xray"),
        state=report,
        accept_address=addresses,
    )
    assert proxy_probe.accept(args) == (0 if failure is None else 1)
    output = capsys.readouterr()
    assert "PRIVATE_TOKEN" not in output.out + output.err
    if failure != "export":
        assert len(calls) == 3 * len(addresses)
        assert set(json.loads(report.read_text())) == set(addresses)
        assert report.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "published,configured,success",
    [
        (["192.0.2.1"], ["192.0.2.1", "2001:db8::1"], True),
        (["192.0.2.1", "2001:db8::1"], ["192.0.2.1", "2001:db8::1"], True),
        (["192.0.2.1"], ["192.0.2.1"], True),
        (["192.0.2.99"], ["192.0.2.1"], False),
        (["192.0.2.1", "2001:db8::99"], ["192.0.2.1", "2001:db8::1"], False),
        (["192.0.2.1", "2001:db8::1"], ["192.0.2.1"], False),
        (["2001:db8::1"], ["192.0.2.1", "2001:db8::1"], False),
    ],
)
def test_dns_acceptance_requires_correct_ipv4_and_rejects_unconfigured_addresses(
    monkeypatch: pytest.MonkeyPatch, published: list[str], configured: list[str], success: bool
) -> None:
    import ast
    import socket
    import sys

    tasks = yaml.safe_load(
        (
            Path(__file__).parents[1]
            / "deploy/ansible/roles/keyholder/tasks/stages/accept-pair.yml"
        ).read_text()
    )
    task = next(t for t in tasks if t["name"].startswith("Verify public subscription DNS"))
    expression = task["ansible.builtin.command"]["argv"].strip()[2:-2].strip()
    code = ast.parse(expression, mode="eval").body.left.elts[2].value
    monkeypatch.setattr(sys, "argv", ["dns-check", "sub.example.org", *configured])
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a: [(None, None, None, None, (ip, 443)) for ip in published]
    )
    if success:
        exec(code, {})
    else:
        with pytest.raises(AssertionError):
            exec(code, {})
