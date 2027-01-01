import datetime as dt
import json
import subprocess

import pytest

from scripts import gate_probe, proxy_probe
from scripts.monitor import gemini_alerts, proxy_alerts


def test_local_source_does_not_need_docker(tmp_path, monkeypatch):
    source = tmp_path / "profiles"
    source.write_text('[{"remarks":"test"}]')
    monkeypatch.setenv("KEYHOLDER_PROFILES", str(source))
    assert proxy_probe.load_profiles("unused", "unused") == [{"remarks": "test"}]


def test_gate_checks_preserve_sample_age_and_alert_on_loss(tmp_path, monkeypatch):
    now = dt.datetime.now(dt.UTC)
    checks = {
        "proxy": {"profiles": {"T1": {"healthy": False, "failures": 2}}},
        "gemini": {"kind": "healthy", "outcome": "reply", "streak": 1},
    }

    def run(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, json.dumps({"checks": checks}))

    monkeypatch.setattr(subprocess, "run", run)
    for mode, report in checks.items():
        report["checked_at"] = now.isoformat()
        gate_probe.collect(mode, tmp_path)
        report["checked_at"] = (now - dt.timedelta(hours=1)).isoformat()
        with pytest.raises(ValueError, match="Stale"):
            gate_probe.collect(mode, tmp_path)
    config = {
        "proxy_status_file": str(tmp_path / "proxy.json"),
        "gemini_status_file": str(tmp_path / "gemini-prompt.json"),
    }
    assert "proxy:delivery" in proxy_alerts(config, now.timestamp())
    assert not gemini_alerts(config, now.timestamp())
    assert "proxy:monitor" in proxy_alerts(config, now.timestamp() + 500)


def test_export_scopes_credentials_to_gate():
    from scripts.export_gate_profiles import local_profiles

    outbound = {
        "protocol": "vless",
        "streamSettings": {"security": "reality"},
        "settings": {"vnext": [{"address": "example.org", "port": 443}]},
    }
    result = local_profiles(
        [{"remarks": "other"}, {"remarks": "IR | test", "outbounds": [outbound]}]
    )
    assert len(result) == 1
    assert result[0]["outbounds"][0]["settings"]["vnext"][0]["address"] == "127.0.0.1"
