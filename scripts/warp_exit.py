"""Render a candidate Xray exit with WARP for Gemini and NotebookLM."""

import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .google_egress_route import configure
else:
    from google_egress_route import configure

WARP_TAG = "GOOGLE_WARP"


def add_warp_route(config, wireguard):
    return configure(config, outbound={
        "tag": WARP_TAG,
        "protocol": "wireguard",
        "settings": {**wireguard, "noKernelTun": True},
        "streamSettings": {"sockopt": {"domainStrategy": "UseIPv4"}},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exit_config", type=Path)
    parser.add_argument("wireguard_settings", type=Path)
    args = parser.parse_args()
    try:
        config = json.loads(args.exit_config.read_text())
        settings = json.loads(args.wireguard_settings.read_text())
        config = add_warp_route(config, settings)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Could not render the exit candidate ({type(error).__name__}).\n")
    json.dump(config, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
