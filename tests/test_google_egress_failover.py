import pytest

from scripts.google_egress_failover import build
from scripts.google_egress_route import DOMAINS


@pytest.mark.parametrize(("address", "resolver"), [
    ("192.0.2.2/32", "1.1.1.1"),
    ("2001:db8::1/128", "2606:4700:4700::1111"),
])
def test_failover_only_for_protected_domains_with_no_direct_exit(address, resolver):
    config = build({
        "peers": [{"endpoint": "192.0.2.1:2408"}],
        "address": [address],
    })
    assert config["inbounds"][0]["listen"] == "127.0.0.1"
    assert config["inbounds"][0]["settings"]["udp"] is False
    assert [outbound["protocol"] for outbound in config["outbounds"]] == [
        "blackhole", "socks", "wireguard",
    ]
    assert "dns" not in config
    settings = config["outbounds"][-1]["settings"]
    assert settings["noKernelTun"] is True
    assert settings["remoteDNS"][0] == resolver
    block, protected = config["routing"]["rules"]
    assert block["outboundTag"] == "BLOCK"
    assert protected["domain"] == DOMAINS
    assert protected["inboundTag"] == ["GOOGLE_PROXY"]
    balancer, = config["routing"]["balancers"]
    assert balancer["tag"] == protected["balancerTag"]
    assert balancer["selector"] == ["WARP_PRIMARY"]
    assert balancer["fallbackTag"] == "PSIPHON"


def test_operator_can_hold_psiphon_after_application_failure():
    config = build({}, force_psiphon=True)
    assert "burstObservatory" not in config
    assert "balancers" not in config["routing"]
    assert config["routing"]["rules"][-1]["outboundTag"] == "PSIPHON"
    assert [outbound["protocol"] for outbound in config["outbounds"]] == ["blackhole", "socks"]


def test_wireguard_peer_needs_no_bootstrap_dns():
    with pytest.raises(ValueError):
        build({
            "peers": [{"endpoint": "warp.example.com:2408"}],
            "address": ["2001:db8::1/128"],
        })


def test_google_services_helper_fails_closed_for_excluded_destinations():
    config = build({}, force_psiphon=True, google_services=True)
    rules = config["routing"]["rules"]
    assert "geosite:youtube" in rules[1]["domain"]
    assert rules[1]["outboundTag"] == "BLOCK"
    assert "domain:run.app" in rules[3]["domain"]
    assert rules[3]["outboundTag"] == "BLOCK"
    assert rules[-1]["outboundTag"] == "PSIPHON"
