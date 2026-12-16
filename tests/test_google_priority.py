from copy import deepcopy

from scripts.google_priority import allow_public_services, prioritize_google, use_http_connect


def test_public_service_exception_is_exact_and_keeps_private_guard_first():
    iran = {"domain": ["geosite:category-ir", "domain:ir"], "outboundTag": "BLOCK"}
    config = {"routing": {"rules": [iran]}}
    domains = ["portal.example.ir"]
    updated = allow_public_services(config, domains)
    private, exception, blocked = updated["routing"]["rules"]
    assert private["ip"] == ["geoip:private"]
    assert exception["domain"] == ["full:portal.example.ir"]
    assert exception["inboundTag"] == ["INFRA_EXIT"]
    assert exception["outboundTag"] == "DIRECT"
    assert blocked == iran
    assert allow_public_services(deepcopy(updated), domains) == updated


def test_google_precedes_geoip_and_preserves_each_backhaul():
    guard = {"ip": ["geoip:private"], "outboundTag": "BLOCK"}
    geo = {"ip": ["geoip:ir"], "inboundTag": ["T1", "T2", "T3"], "outboundTag": "DIRECT"}
    config = {
        "outbounds": [{"tag": tag, "protocol": "socks"} for tag in ["DEFAULT", "FRP", "FORWARD"]],
        "routing": {
            "rules": [
                guard,
                geo,
                {"inboundTag": ["T2"], "outboundTag": "FRP"},
                {"inboundTag": ["T3"], "outboundTag": "FORWARD"},
            ]
        },
    }
    foreign = {
        "routing": {
            "rules": [{"outboundTag": "GOOGLE_EGRESS", "domain": ["domain:gemini.google.com"]}]
        }
    }
    output = prioritize_google(config, foreign)
    rules = output["routing"]["rules"]
    assert rules[0] == guard
    assert rules[4] == geo
    assert [(r["inboundTag"], r["outboundTag"]) for r in rules[1:4]] == [
        (["T1"], "DEFAULT"),
        (["T2"], "FRP"),
        (["T3"], "FORWARD"),
    ]
    assert prioritize_google(deepcopy(output), foreign) == output


def test_http_connect_changes_only_tcp_on_selected_backhauls():
    geo = {"ip": ["geoip:ir"], "inboundTag": ["T1", "T2", "T3"], "outboundTag": "DIRECT"}
    pinned = {"inboundTag": ["T2"], "outboundTag": "FRP"}
    forward = {"inboundTag": ["T3"], "outboundTag": "FORWARD"}
    dns = {"inboundTag": ["TRUSTED_DNS"], "outboundTag": "DNS"}
    config = {
        "outbounds": [
            {
                "tag": tag,
                "protocol": "socks",
                "settings": {
                    "servers": [
                        {
                            "address": "127.0.0.1",
                            "port": port,
                            "users": [{"user": "test", "pass": "test"}],
                        }
                    ]
                },
            }
            for tag, port in zip(["DEFAULT", "FRP", "FORWARD", "DNS"], [1, 2, 3, 4], strict=True)
        ],
        "routing": {"domainStrategy": "IPOnDemand", "rules": [dns, geo, forward, pinned]},
    }
    foreign = {
        "routing": {
            "rules": [{"outboundTag": "GOOGLE_EGRESS", "domain": ["domain:gemini.google.com"]}]
        }
    }
    prioritize_google(config, foreign)
    original = deepcopy(config)
    output = use_http_connect(config, ["DEFAULT", "FRP"])
    rules = output["routing"]["rules"]
    assert [r for r in rules if not r.get("ruleTag", "").startswith("backhaul-connect-")] == (
        original["routing"]["rules"]
    )
    assert output["outbounds"][:4] == original["outbounds"]
    assert [o["protocol"] for o in output["outbounds"][4:]] == ["http", "http"]
    assert [r["outboundTag"] for r in rules if r.get("network") == "tcp"] == [
        "DEFAULT-HTTP-CONNECT",
        "FRP-HTTP-CONNECT",
        "FRP-HTTP-CONNECT",
        "DEFAULT-HTTP-CONNECT",
    ]
    assert rules[-1]["inboundTag"] == geo["inboundTag"]
    assert prioritize_google(deepcopy(output), foreign) == output
