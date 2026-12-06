"""Render the loopback Xray service for selective WARP and Psiphon egress."""

import argparse
import ipaddress
import json
from pathlib import Path

if __package__:
    from .google_egress_route import google_rules
else:
    from google_egress_route import google_rules


def build(warp, *, port=29943, psiphon_port=29921, force_psiphon=False, google_services=False):
    protected = {"type": "field", "inboundTag": ["GOOGLE_PROXY"]}
    target = {"outboundTag": "PSIPHON"} if force_psiphon else {"balancerTag": "GOOGLE_EGRESS"}
    config = {
        "log": {"loglevel": "warning", "access": "none"},
        "inbounds": [{
            "tag": "GOOGLE_PROXY", "listen": "127.0.0.1", "port": port,
            "protocol": "socks", "settings": {"auth": "noauth", "udp": False},
            "sniffing": {"enabled": True, "destOverride": ["http", "tls"], "routeOnly": False},
        }],
        "outbounds": [
            {"tag": "BLOCK", "protocol": "blackhole"},
            {"tag": "PSIPHON", "protocol": "socks", "settings": {
                "servers": [{"address": "127.0.0.1", "port": psiphon_port}],
            }},
        ],
        "routing": {"rules": [
            {"type": "field", "ip": ["geoip:private"], "outboundTag": "BLOCK"},
            *google_rules(protected, target, bypass="BLOCK", google_services=google_services),
        ]},
    }
    if force_psiphon:
        return config

    peer, = warp["peers"]
    host, _, _ = peer["endpoint"].rpartition(":")
    # A numeric IPv4 endpoint needs no host DNS before the tunnel is up.
    ipaddress.IPv4Address(host)
    families = {ipaddress.ip_interface(addr).version for addr in warp["address"]}
    if len(families) != 1:
        raise ValueError("Choose a single address family for WARP egress")
    resolvers = {
        4: ["1.1.1.1", "1.0.0.1"],
        6: ["2606:4700:4700::1111", "2606:4700:4700::1001"],
    }[families.pop()]
    config["outbounds"].append({
        "tag": "WARP_PRIMARY", "protocol": "wireguard",
        "settings": {**warp, "noKernelTun": True, "remoteDNS": resolvers},
    })
    config["routing"]["balancers"] = [{
        "tag": "GOOGLE_EGRESS", "selector": ["WARP_PRIMARY"],
        "fallbackTag": "PSIPHON", "strategy": {"type": "leastPing"},
    }]
    config["burstObservatory"] = {
        "subjectSelector": ["WARP_PRIMARY"],
        "pingConfig": {
            "destination": "https://gemini.google.com/",
            "interval": "30s", "sampling": 2, "timeout": "8s", "httpMethod": "HEAD",
        },
    }
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wireguard_settings", type=Path)
    parser.add_argument("--force-psiphon", action="store_true")
    parser.add_argument("--google-services", action="store_true")
    args = parser.parse_args()
    try:
        settings = json.loads(args.wireguard_settings.read_text())
        config = build(
            settings, force_psiphon=args.force_psiphon, google_services=args.google_services
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Could not render Google egress helper ({type(error).__name__}).\n")
    print(json.dumps(config, indent=2))


if __name__ == "__main__":
    main()
