from scripts.google_warp import render


def test_google_helper_cannot_fall_back_to_direct():
    config = render({}, "helper", 29970)
    assert [item["tag"] for item in config["outbounds"]] == ["BLOCK", "WARP", "WARP_DNS"]
    assert config["outbounds"][1]["targetStrategy"] == "ForceIPv6v4"
    assert config["routing"]["rules"][0]["outboundTag"] == "WARP_DNS"


def test_shared_rules_preserve_existing_denials_and_other_inbounds():
    deny = {"type": "field", "ip": ["geoip:private"], "outboundTag": "BLOCK"}
    fallback = {"type": "field", "inboundTag": ["INFRA_EXIT"], "outboundTag": "DIRECT"}
    config = render({"outbounds": [], "routing": {"rules": [deny, fallback]}}, "shared", 29943)
    rules = config["routing"]["rules"]
    assert rules[0] == deny and rules[-1] == fallback
    assert {rule["network"] for rule in rules if rule["outboundTag"] == "GOOGLE_EGRESS"} == {"tcp"}
    assert all(rule["inboundTag"] == ["INFRA_EXIT"] for rule in rules[1:-1])
