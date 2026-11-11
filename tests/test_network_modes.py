"""Render real network defaults and staged mapper arguments without connecting to a VPS."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(
    "foreign_ipv6,domestic_ipv6", [(False, False), (False, True), (True, False), (True, True)]
)
def test_network_modes_use_only_available_families(
    tmp_path: Path, foreign_ipv6: bool, domestic_ipv6: bool
) -> None:
    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not controller:
        pytest.skip("Pinned controller required")
    foreign = {
        "ansible_connection": "local",
        "ansible_host": "192.0.2.10",
        "previous_ipv4": "192.0.2.11",
        "previous_ipv6": "2001:db8:1::11",
    }
    domestic = {
        "ansible_host": "192.0.2.20",
        "previous_ipv4": "192.0.2.21",
        "previous_ipv6": "2001:db8:2::21",
    }
    if foreign_ipv6:
        foreign["public_ipv6"] = "2001:db8:1::10"
    if domestic_ipv6:
        domestic["public_ipv6"] = "2001:db8:2::20"
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "hosts": {
                        "localhost": {"ansible_connection": "local"},
                        "replacement-foreign": foreign,
                        "replacement-domestic": domestic,
                    }
                }
            }
        )
    )
    stages = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/stages/domestic.yml").read_text()
    )
    argv = next(
        t["ansible.builtin.command"]["argv"]
        for t in stages
        if t["name"] == "Adapt staged peer endpoints before installing them"
    )
    expected_foreign = {
        "192.0.2.11": "192.0.2.10",
        "2001:db8:1::11": foreign.get("public_ipv6", "192.0.2.10"),
    }
    expected_domestic = {
        "192.0.2.21": "192.0.2.20",
        "2001:db8:2::21": domestic.get("public_ipv6", "192.0.2.20"),
    }
    security = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/stages/host-security.yml").read_text()
    )
    rules = [
        t
        for t in security
        if t["name"]
        in [
            "Start with the reviewed service rules",
            "Resolve the backhaul source using a family available on both hosts",
        ]
    ]
    acceptance = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/stages/accept-pair.yml").read_text()
    )
    dns_argv = next(
        t["ansible.builtin.command"]["argv"]
        for t in acceptance
        if t["name"].startswith("Verify public subscription DNS")
    )
    checks = [
        "recovery_address_map == expected_foreign",
        "recovery_peer_address_map == expected_domestic",
        "replacement_domestic_addresses == expected_addresses",
        "replacement_backhaul_source == expected_source",
        "replacement_probe_addresses == expected_probe_addresses",
        "host_resolved_rules[0].source == expected_source",
        "host_resolved_rules[1].source == 'any'",
        "dns_argv[4:] == expected_addresses",
        "('--ipv4-only' in mapper_argv) == ipv4_only",
        "mapper_argv[3] == domestic_stage",
    ]
    play = [
        {
            "hosts": "replacement-foreign",
            "gather_facts": False,
            "vars": {
                "expected_foreign": expected_foreign,
                "expected_domestic": expected_domestic,
                "expected_addresses": ["192.0.2.20"]
                + ([domestic["public_ipv6"]] if domestic_ipv6 else []),
                "expected_source": domestic["public_ipv6"]
                if foreign_ipv6 and domestic_ipv6
                else "192.0.2.20",
                "ipv4_only": not domestic_ipv6,
                "mapper_argv": argv,
                "dns_argv": dns_argv,
                "replacement_subscription_host": "sub.example.org",
                "expected_probe_addresses": ["192.0.2.20"]
                + ([domestic["public_ipv6"]] if domestic_ipv6 and foreign_ipv6 else []),
                "host_tcp_rules": [
                    {"port": 24432, "source": "{{ replacement_domestic_ipv6 }}"},
                    {"port": 443, "source": "any"},
                ],
            },
            "tasks": [
                {
                    "ansible.builtin.import_role": {
                        "name": str(ROOT / "deploy/ansible/roles/keyholder"),
                        "tasks_from": "network",
                        "public": True,
                    }
                },
                *rules,
                {"ansible.builtin.assert": {"that": checks}},
            ],
        }
    ]
    path = tmp_path / "check.yml"
    path.write_text(yaml.safe_dump(play))
    result = subprocess.run(
        [controller, "-i", str(inventory), str(path)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
