"""Render Google-only WARP routing for the shared domestic tunnel exit."""

import argparse
import json
from pathlib import Path

DOMAINS = [
    "geosite:google",
    "geosite:youtube",
    "domain:google.com",
    "domain:google",
    "domain:goog",
    "domain:googleapis.com",
    "domain:gstatic.com",
    "domain:googleusercontent.com",
    "domain:ggpht.com",
    "domain:gvt1.com",
    "domain:gvt2.com",
    "domain:googlevideo.com",
    "domain:ytimg.com",
    "domain:youtube.com",
    "domain:youtu.be",
    "domain:youtube-nocookie.com",
    "domain:doubleclick.net",
    "domain:googlesyndication.com",
]
IPS = ["geoip:google", "8.8.8.8", "8.8.4.4", "2001:4860:4860::8888", "2001:4860:4860::8844"]


def socks(tag: str, port: int) -> dict:
    return {
        "tag": tag,
        "protocol": "socks",
        "settings": {
            "servers": [{"address": "127.0.0.1", "port": port}],
        },
    }


def rules(inbounds: list[str], egress: str) -> list[dict]:
    return [
        {
            "type": "field",
            "inboundTag": inbounds,
            key: values,
            "network": network,
            "outboundTag": target,
        }
        for network, target in [("udp", "BLOCK"), ("tcp", egress)]
        for key, values in [("domain", DOMAINS), ("ip", IPS)]
    ]


def render(config: dict, mode: str, port: int) -> dict:
    if mode == "helper":
        warp = socks("WARP", port)
        warp["targetStrategy"] = "ForceIPv6v4"
        config["dns"] = {
            "queryStrategy": "UseIP",
            "disableFallback": True,
            "servers": [{"address": "https://1.1.1.1/dns-query", "tag": "WARP_DNS_QUERY"}],
        }
        config["outbounds"] = [
            {"tag": "BLOCK", "protocol": "blackhole"},
            warp,
            socks("WARP_DNS", port),
        ]
        config["routing"] = {
            "domainStrategy": "AsIs",
            "rules": [
                {"type": "field", "inboundTag": ["WARP_DNS_QUERY"], "outboundTag": "WARP_DNS"},
                {"type": "field", "ip": ["geoip:private"], "outboundTag": "BLOCK"},
                *rules(["GOOGLE_PROXY"], "WARP"),
            ],
        }
        return config

    current = config["routing"]["rules"]
    first = next(i for i, rule in enumerate(current) if rule.get("inboundTag") == ["INFRA_EXIT"])
    config["routing"]["rules"] = (
        current[:first]
        + rules(["INFRA_EXIT"], "GOOGLE_EGRESS")
        + [rule for rule in current[first:] if rule.get("outboundTag") != "GOOGLE_EGRESS"]
    )
    for inbound in config.get("inbounds", []):
        if inbound["tag"] == "INFRA_EXIT":
            overrides = inbound["sniffing"]["destOverride"]
            if "quic" not in overrides:
                overrides.append("quic")
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["shared", "helper"])
    parser.add_argument("config", type=Path)
    parser.add_argument("--port", type=int, default=29943)
    args = parser.parse_args()
    print(json.dumps(render(json.loads(args.config.read_text()), args.mode, args.port), indent=2))
