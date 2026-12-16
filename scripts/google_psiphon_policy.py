"""Expand the installed selective Google policy to include shared hosting."""

import argparse
import json
from pathlib import Path


def expand(config: dict) -> dict:
    rules = config["routing"]["rules"]
    (exception,) = [rule for rule in rules if "domain:appspot.com" in rule.get("domain", [])]
    first = rules.index(exception)
    google = [rule for rule in rules[first + 1 :] if "geosite:google" in rule.get("domain", [])]
    if {rule["outboundTag"] for rule in google} not in (
        {"PSIPHON"},
        {"BLOCK", "GOOGLE_EGRESS"},
    ):
        raise ValueError("Unexpected Google routing policy")
    for rule in google:
        rule["domain"] = list(dict.fromkeys([*rule["domain"], *exception["domain"]]))
    rules.remove(exception)
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    print(json.dumps(expand(json.loads(args.config.read_text())), indent=2))
