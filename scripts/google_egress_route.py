"""Add selective Google egress to a copy of the shared Xray config."""

import argparse
import json
import sys

DOMAINS = [
    "domain:gemini.google",
    "domain:gemini.google.com",
    "domain:gemini.gstatic.com",
    "domain:notebook.google",
    "domain:notebook.google.com",
    "domain:notebooklm.google",
    "domain:notebooklm.google.com",
    "full:labstailwind.pa.googleapis.com",
    r"regexp:^(gemini|notebook)[a-z0-9-]*\.(clients[0-9]*\.google\.com|googleapis\.com)$",
]
TAG = "GOOGLE_EGRESS"
GOOGLE_SERVICES = [*DOMAINS, "geosite:google", "domain:google.com",
                   "domain:googleapis.com", "domain:gstatic.com", "domain:pki.goog"]
YOUTUBE_DOMAINS = [
    "geosite:youtube", "domain:googlevideo.com", "domain:ytimg.com",
    "domain:youtubei.googleapis.com", "domain:youtube.googleapis.com",
]
GOOGLE_CONTENT = [
    "full:drive.googleusercontent.com", "full:docs.googleusercontent.com",
    "full:photos.googleusercontent.com", r"regexp:^lh[0-9]+\.googleusercontent\.com$",
]
GOOGLE_HOSTING = [
    "domain:appspot.com", "domain:run.app", "domain:cloudfunctions.net",
    "domain:firebaseapp.com", "domain:web.app", "domain:blogspot.com",
    "domain:storage.googleapis.com", "domain:storage.cloud.google.com",
    "domain:usercontent.goog", "domain:cloud.goog",
    "domain:googleusercontent.com",
]


def google_rules(scope, target, *, bypass, google_services, block_udp=False):
    def selected(domains):
        matching = {**scope, "domain": domains}
        tcp = {**matching, "network": "tcp", **target}
        if block_udp:
            return [{**matching, "network": "udp", "outboundTag": "BLOCK"}, tcp]
        return [tcp]

    if not google_services:
        return selected(DOMAINS)
    return [
        {**scope, "domain": YOUTUBE_DOMAINS, "outboundTag": bypass},
        *selected(GOOGLE_CONTENT),
        {**scope, "domain": GOOGLE_HOSTING, "outboundTag": bypass},
        *selected(GOOGLE_SERVICES),
    ]


def configure(config, *, outbound=None, sniff_ip_targets=False, google_services=False):
    if outbound is None:
        outbound = {
            "tag": TAG,
            "protocol": "socks",
            "settings": {"servers": [{"address": "127.0.0.1", "port": 29921}]},
        }
    tag = outbound["tag"]
    customer_inbound = next(
        (inbound for inbound in config["inbounds"] if inbound.get("tag") == "INFRA_EXIT"), None
    )
    if customer_inbound is None:
        raise ValueError("Expected the customer exit inbound INFRA_EXIT")
    if any(item.get("tag") in (TAG, tag) for item in config["outbounds"]):
        raise ValueError("Google egress outbound already exists")
    rules = config["routing"]["rules"]
    if any(rule.get("outboundTag") != "BLOCK" for rule in rules):
        raise ValueError("Review rule order before adding selective egress")
    if sniff_ip_targets:
        if "sniffing" in customer_inbound:
            raise ValueError("Review existing customer sniffing before changing it")
        customer_inbound["sniffing"] = {
            "enabled": True, "destOverride": ["tls"], "routeOnly": True,
        }

    config["outbounds"].append(outbound)
    scope = {"type": "field", "inboundTag": ["INFRA_EXIT"]}
    bypass = config["outbounds"][0].get("tag")
    if google_services:
        direct = config["outbounds"][0]
        if direct.get("protocol") != "freedom" or not bypass:
            raise ValueError("Expected the existing normal exit as first outbound")
    rules.extend(google_rules(scope, {"outboundTag": tag},
                             bypass=bypass, google_services=google_services, block_udp=True))
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sniff-ip-targets", action="store_true")
    parser.add_argument("--google-services", action="store_true")
    args = parser.parse_args()
    config = configure(json.load(sys.stdin), sniff_ip_targets=args.sniff_ip_targets,
                       google_services=args.google_services)
    json.dump(config, sys.stdout, indent=2)
    print()
