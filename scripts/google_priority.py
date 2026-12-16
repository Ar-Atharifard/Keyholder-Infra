"""Maintain domestic route priority and optional HTTP CONNECT over reverse tunnels."""

import argparse
import json
from pathlib import Path

CONNECT_SUFFIX = "-HTTP-CONNECT"
CONNECT_RULE = "backhaul-connect-"
PUBLIC_SERVICES = "public-services-before-iran-block"


def allow_public_services(config: dict, domains: list[str]) -> dict:
    """Keep reviewed public service hostnames reachable via the normal foreign exit."""
    names = list(dict.fromkeys(domains))
    if not names or any(
        name != name.lower()
        or "." not in name
        or not all(
            part and part.replace("-", "").isalnum() and part.isascii() for part in name.split(".")
        )
        for name in names
    ):
        raise ValueError("Expected exact public hostnames")
    rules = config["routing"]["rules"]
    rules[:] = [
        rule
        for rule in rules
        if rule.get("ruleTag") not in {PUBLIC_SERVICES, PUBLIC_SERVICES + "-private"}
    ]
    index = next(
        index
        for index, rule in enumerate(rules)
        if rule.get("outboundTag") == "BLOCK"
        and rule.get("domain") == ["geosite:category-ir", "domain:ir"]
    )
    rules[index:index] = [
        {
            "type": "field",
            "ruleTag": PUBLIC_SERVICES + "-private",
            "inboundTag": ["INFRA_EXIT"],
            "ip": ["geoip:private"],
            "outboundTag": "BLOCK",
        },
        {
            "type": "field",
            "ruleTag": PUBLIC_SERVICES,
            "inboundTag": ["INFRA_EXIT"],
            "domain": ["full:" + name for name in names],
            "outboundTag": "DIRECT",
        },
    ]
    return config


def use_http_connect(config: dict, backhauls: list[str]) -> dict:
    """Keep UDP on SOCKS and send TCP over the same authenticated reverse tunnel."""
    outbounds = config["outbounds"]
    by_tag = {outbound["tag"]: outbound for outbound in outbounds}
    aliases = {}
    for tag in dict.fromkeys(backhauls):
        source = by_tag[tag]
        servers = source.get("settings", {}).get("servers", [])
        if (
            source["protocol"] != "socks"
            or len(servers) != 1
            or servers[0].get("address") != "127.0.0.1"
            or not servers[0].get("users")
        ):
            raise ValueError("HTTP CONNECT requires a verified authenticated loopback backhaul")
        aliases[tag] = tag + CONNECT_SUFFIX
    for tag, alias in aliases.items():
        candidate = {"tag": alias, "protocol": "http", "settings": by_tag[tag]["settings"]}
        if alias in by_tag:
            if by_tag[alias] != candidate:
                raise ValueError("Conflicting HTTP CONNECT outbound")
        else:
            outbounds.append(candidate)

    routing = config["routing"]
    if routing.get("domainStrategy") != "IPOnDemand":
        raise ValueError("HTTP CONNECT requires IP classification before the default route")
    rules = [r for r in routing["rules"] if not r.get("ruleTag", "").startswith(CONNECT_RULE)]
    default = outbounds[0]["tag"]
    updated = []
    for index, rule in enumerate(rules):
        alias = aliases.get(rule.get("outboundTag"))
        network = rule.get("network", "")
        if alias and (not network or "tcp" in network.replace(" ", "").split(",")):
            updated.append(
                {
                    **rule,
                    "ruleTag": CONNECT_RULE + str(index),
                    "network": "tcp",
                    "outboundTag": alias,
                }
            )
        updated.append(rule)
    if default in aliases:
        domestic = next(
            rule["inboundTag"]
            for rule in rules
            if rule.get("ip") == ["geoip:ir"] and rule.get("outboundTag") == "DIRECT"
        )
        updated.append(
            {
                "type": "field",
                "ruleTag": CONNECT_RULE + "default",
                "inboundTag": domestic,
                "network": "tcp",
                "outboundTag": aliases[default],
            }
        )
    routing["rules"] = updated
    return config


def prioritize_google(config: dict, foreign_exit: dict) -> dict:
    rules = config["routing"]["rules"]
    index, local = next(
        (index, rule)
        for index, rule in enumerate(rules)
        if rule.get("outboundTag") == "DIRECT" and rule.get("ip") == ["geoip:ir"]
    )
    names = list(
        dict.fromkeys(
            name
            for rule in foreign_exit["routing"]["rules"]
            if rule.get("outboundTag") == "GOOGLE_EGRESS"
            for name in rule["domain"]
        )
    )
    if not names or not local.get("inboundTag"):
        raise ValueError("Missing Google or domestic routing policy")
    tags = {item["tag"] for item in config["outbounds"] if item["protocol"] == "socks"}
    groups: dict[str, list[str]] = {}
    for inbound in local["inboundTag"]:
        backhaul = next(
            (
                rule["outboundTag"]
                for rule in rules[index + 1 :]
                if inbound in rule.get("inboundTag", []) and rule.get("outboundTag") in tags
            ),
            config["outbounds"][0]["tag"],
        )
        if backhaul not in tags:
            raise ValueError("Domestic backhaul must be a SOCKS outbound")
        groups.setdefault(backhaul, []).append(inbound)
    prefix = "google-before-local-"
    rules[:] = [rule for rule in rules if not rule.get("ruleTag", "").startswith(prefix)]
    index = rules.index(local)
    rules[index:index] = [
        {
            "type": "field",
            "ruleTag": prefix + backhaul,
            "inboundTag": inbounds,
            "domain": names,
            "outboundTag": backhaul,
        }
        for backhaul, inbounds in groups.items()
    ]
    active = [
        item["tag"].removesuffix(CONNECT_SUFFIX)
        for item in config["outbounds"]
        if item["tag"].endswith(CONNECT_SUFFIX)
    ]
    return use_http_connect(config, active) if active else config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domestic", type=Path)
    parser.add_argument("foreign", type=Path)
    parser.add_argument("--http-connect", nargs="+", metavar="OUTBOUND")
    args = parser.parse_args()
    config = prioritize_google(
        json.loads(args.domestic.read_text()), json.loads(args.foreign.read_text())
    )
    if args.http_connect:
        config = use_http_connect(config, args.http_connect)
    print(json.dumps(config, indent=2))
