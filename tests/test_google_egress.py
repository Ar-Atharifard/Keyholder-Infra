import re
from unittest.mock import Mock

import pytest

from scripts import google_egress_check as check
from scripts.google_egress_route import DOMAINS, configure


@pytest.mark.parametrize(("host", "expected"), [
    ("gemini.google.com", True),
    ("assets.gemini.google.com", True),
    ("geminiweb-pa.clients6.google.com", True),
    ("geminiweb-pa.clients.google.com", True),
    ("gemini-new-api.clients8.google.com", True),
    ("gemini.gstatic.com", True),
    ("notebook.google", True),
    ("notebooklm-pa.googleapis.com", True),
    ("labstailwind.pa.googleapis.com", True),
    ("geminiweb-pa.clients6.google.com.example.com", False),
    ("notgemini.google.com", False),
    ("www.google.com", False),
    ("accounts.google.com", False),
    ("drive.googleapis.com", False),
    ("www.youtube.com", False),
])
def test_google_egress_hostname_scope(host, expected):
    def matches(rule):
        kind, pattern = rule.split(":", 1)
        if kind == "regexp":
            return bool(re.search(pattern, host))
        return host == pattern or kind == "domain" and host.endswith("." + pattern)

    assert any(matches(rule) for rule in DOMAINS) == expected


def test_pauses_after_three_restarts_and_resumes_when_healthy(tmp_path, monkeypatch):
    monkeypatch.setattr(check.time, "sleep", lambda _: None)
    probe = Mock(return_value=None)
    restart = Mock(return_value=True)
    monkeypatch.setattr(check, "probe", probe)
    monkeypatch.setattr(check, "restart", restart)
    monkeypatch.setattr(check, "wait_for_exit", lambda: None)

    assert not check.recover(tmp_path)
    assert probe.call_count == 3
    assert restart.call_count == 3
    assert (tmp_path / "paused").exists()
    assert not check.recover(tmp_path)
    assert restart.call_count == 3

    probe.return_value = "192.0.2.1"
    assert check.recover(tmp_path)
    assert not (tmp_path / "paused").exists()


def test_manual_reconnect_recovers_paused_exit(tmp_path, monkeypatch, capsys):
    (tmp_path / "paused").touch()
    (tmp_path / "exit-ip").write_text("192.0.2.1")
    monkeypatch.setattr(check, "probe", lambda: None)
    monkeypatch.setattr(check, "restart", lambda: True)
    monkeypatch.setattr(check, "wait_for_exit", lambda: "192.0.2.2")

    assert check.recover(tmp_path, manual=True)
    assert not (tmp_path / "paused").exists()
    assert "IP changed" in capsys.readouterr().out


def test_selective_rules_follow_existing_deny_and_keep_default_direct():
    deny = {"type": "field", "ip": ["geoip:private"], "outboundTag": "BLOCK"}
    config = {
        "inbounds": [{"tag": "INFRA_EXIT"}, {"tag": "SHARED_DNS_EXIT"}],
        "outbounds": [{"tag": "DIRECT"}, {"tag": "BLOCK"}],
        "routing": {"rules": [deny]},
    }

    configure(config)

    assert config["outbounds"][0]["tag"] == "DIRECT"
    assert config["routing"]["rules"][0] == deny
    udp, tcp = config["routing"]["rules"][1:]
    assert udp["network"] == "udp" and udp["outboundTag"] == "BLOCK"
    assert "port" not in udp
    assert tcp["network"] == "tcp" and tcp["outboundTag"] == "GOOGLE_EGRESS"
    assert tcp["inboundTag"] == udp["inboundTag"] == ["INFRA_EXIT"]
    assert tcp["domain"] == udp["domain"] == DOMAINS


def test_tls_sniffing_is_opt_in_and_keeps_original_destination():
    customer = {"tag": "INFRA_EXIT", "protocol": "socks"}
    shared_dns = {"tag": "SHARED_DNS_EXIT", "protocol": "socks"}
    config = {
        "inbounds": [customer, shared_dns],
        "outbounds": [{"tag": "DIRECT"}, {"tag": "BLOCK"}],
        "routing": {"rules": []},
    }

    configure(config, sniff_ip_targets=True)

    assert customer["sniffing"] == {"enabled": True, "destOverride": ["tls"], "routeOnly": True}
    assert "sniffing" not in shared_dns


def test_google_services_keep_youtube_and_customer_hosting_on_the_normal_route():
    deny = {"type": "field", "ip": ["geoip:private"], "outboundTag": "BLOCK"}
    config = {
        "inbounds": [{"tag": "INFRA_EXIT"}],
        "outbounds": [{"tag": "DIRECT", "protocol": "freedom"}, {"tag": "BLOCK"}],
        "routing": {"rules": [deny]},
    }

    configure(config, google_services=True)

    rules = config["routing"]["rules"]
    assert rules[0] == deny
    assert "geosite:youtube" in rules[1]["domain"]
    assert rules[1]["outboundTag"] == "DIRECT"
    assert rules[3]["outboundTag"] == "GOOGLE_EGRESS"
    assert "domain:appspot.com" in rules[4]["domain"]
    assert rules[4]["outboundTag"] == "DIRECT"
    assert "geosite:google" in rules[-1]["domain"]
    assert all(rule["inboundTag"] == ["INFRA_EXIT"] for rule in rules[1:])
