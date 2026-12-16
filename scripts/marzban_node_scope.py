"""Scope Marzban's node config and user RPCs before they leave the panel."""

import argparse
import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

POLICY = Path("/var/lib/marzban/node-scopes.json")


@lru_cache(maxsize=1)
def load_policy() -> dict[str, frozenset[str]]:
    data = json.loads(POLICY.read_text())
    if not isinstance(data, dict) or not data:
        raise ValueError("A node scope is required")
    for node_id, tags in data.items():
        if (
            not node_id.isdecimal()
            or not isinstance(tags, list)
            or not tags
            or any(not isinstance(tag, str) or not tag for tag in tags)
            or len(tags) != len(set(tags))
        ):
            raise ValueError("Invalid node scope")
    return {node_id: frozenset(tags) for node_id, tags in data.items()}


def allows(node_id: int, tag: str) -> bool:
    return tag in load_policy().get(str(node_id), ())


def for_node(config, node_id: int):
    allowed = load_policy().get(str(node_id))
    if not allowed or not allowed <= {item["tag"] for item in config["inbounds"]}:
        raise ValueError("Node is missing its configured inbound scope")
    scoped = deepcopy(config)
    scoped["inbounds"] = [item for item in scoped["inbounds"] if item["tag"] in allowed]
    internal = {scoped.get("dns", {}).get("tag"), "API_INBOUND"}
    rules = scoped["routing"]["rules"]
    for rule in rules[:]:
        if "inboundTag" not in rule:
            continue
        rule["inboundTag"] = [tag for tag in rule["inboundTag"] if tag in allowed | internal]
        if not rule["inboundTag"]:
            rules.remove(rule)
    return scoped


def patch_operations(source: str) -> str:
    changes = [
        (
            "from app.xray.node import XRayNode",
            "from app.xray.node import XRayNode\nfrom app.xray import node_scope",
            1,
        ),
        ("node.start(config)", "node.start(node_scope.for_node(config, node_id))", 1),
        ("node.restart(config)", "node.restart(node_scope.for_node(config, node_id))", 1),
        (
            "for node in list(xray.nodes.values()):",
            "for node_id, node in list(xray.nodes.items()):",
            4,
        ),
        (
            "if node.connected and node.started:",
            "if node_scope.allows(node_id, inbound_tag) and node.connected and node.started:",
            4,
        ),
    ]
    for original, replacement, count in changes:
        if source.count(original) != count:
            raise ValueError("Unsupported Marzban operations source")
        source = source.replace(original, replacement)
    return source


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    rendered = patch_operations(args.source.read_text())
    compile(rendered, str(args.destination), "exec")
    args.destination.write_text(rendered)
