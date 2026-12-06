import pytest

from scripts.google_egress_route import DOMAINS
from scripts.warp_exit import add_warp_route


def test_warp_route_keeps_security_rules_and_default_exit():
    deny = {"type": "field", "ip": ["geoip:private"], "outboundTag": "BLOCK"}
    config = {
        "inbounds": [{"tag": "INFRA_EXIT"}, {"tag": "SHARED_DNS_EXIT"}],
        "outbounds": [{"tag": "DIRECT"}, {"tag": "BLOCK"}],
        "routing": {"rules": [deny]},
    }

    add_warp_route(config, {"noKernelTun": False})

    assert config["outbounds"][0]["tag"] == "DIRECT"
    assert config["outbounds"][-1]["settings"]["noKernelTun"] is True
    scope = {"type": "field", "inboundTag": ["INFRA_EXIT"], "domain": DOMAINS}
    assert config["routing"]["rules"] == [
        deny,
        {**scope, "network": "udp", "outboundTag": "BLOCK"},
        {**scope, "network": "tcp", "outboundTag": "GOOGLE_WARP"},
    ]
    with pytest.raises(ValueError, match="already exists"):
        add_warp_route(config, {})
