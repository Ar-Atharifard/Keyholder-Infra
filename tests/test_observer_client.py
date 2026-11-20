"""Exercise real observer setup with private files under a temporary directory."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]


def test_missing_observer_is_created_and_authorized_without_rotating_existing_key(
    tmp_path: Path,
) -> None:
    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not controller:
        pytest.skip("Pinned controller required")
    directory = tmp_path / "keyholder"
    tasks = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/observer-client.yml")
        .read_text()
        .replace("/etc/keyholder", str(directory))
    )
    plays = yaml.safe_load((ROOT / "deploy/ansible/playbooks/foreign-cutover.yml").read_text())[1:]
    authorize = next(
        t for t in plays[1]["tasks"] if t["name"].startswith("Authorize only the actual")
    )
    authorized = tmp_path / "authorized_keys"
    authorize["ansible.builtin.copy"]["dest"] = str(authorized)
    tasks.append(authorize)
    for task in tasks:
        for module in ["ansible.builtin.file", "ansible.builtin.copy"]:
            arguments = task.get(module, {})
            arguments.pop("owner", None)
            arguments.pop("group", None)
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "hosts": {
                        "replacement-foreign": {
                            "ansible_connection": "local",
                            "ansible_host": "192.0.2.10",
                        },
                        "replacement-domestic": {
                            "bootstrap_ssh_host_key": "ssh-ed25519 AAAAsynthetic"
                        },
                    }
                }
            }
        )
    )
    playbook = tmp_path / "observer.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "replacement-foreign",
                    "gather_facts": False,
                    "vars": {"replacement_domestic_ipv4": "192.0.2.20"},
                    "tasks": tasks,
                }
            ]
        )
    )
    private = directory / "domestic-monitor.key"
    original = None
    for attempt in range(2):
        result = subprocess.run(
            [controller, "-i", str(inventory), str(playbook)], capture_output=True, text=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
        if attempt:
            assert private.read_bytes() == original
            assert "changed=0" in result.stdout
        original = private.read_bytes()
    public = subprocess.check_output(["ssh-keygen", "-y", "-f", str(private)], text=True).strip()
    assert (directory / "domestic-monitor.key.pub").read_text().strip() == public
    assert public in authorized.read_text()
    assert (
        'restrict,from="192.0.2.10",command="/usr/local/libexec/keyholder-gate-readonly"'
        in authorized.read_text()
    )
    assert private.stat().st_mode & 0o777 == 0o600
    assert (directory / "domestic-monitor.ssh").stat().st_mode & 0o777 == 0o600
    assert (
        "[192.0.2.20]:2222 ssh-ed25519 AAAAsynthetic"
        in (directory / "domestic-monitor.known_hosts").read_text()
    )
    output = subprocess.check_output(
        ["ssh", "-G", "-F", str(directory / "domestic-monitor.ssh"), "domestic"], text=True
    )
    assert "hostname 192.0.2.20" in output
    assert "stricthostkeychecking true" in output
    assert "user kh-observer" in output


@pytest.mark.parametrize("restricted", [True, False])
def test_observer_allowusers_preserves_admin_and_does_not_introduce_global_restrictions(
    tmp_path: Path, restricted: bool
) -> None:
    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    sshd = shutil.which("sshd")
    if not controller or not sshd:
        pytest.skip("Pinned controller and OpenSSH daemon required")
    host_key = tmp_path / "host-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(host_key)], check=True)
    config = tmp_path / "sshd_config"
    original = f"HostKey {host_key}\nUsePAM no\n" + ("AllowUsers khadmin\n" if restricted else "")
    config.write_text(original)
    code = (ROOT / "deploy/ansible/roles/keyholder/tasks/observer-access.yml").read_text()
    tasks = yaml.safe_load(
        code.replace("/usr/sbin/sshd", sshd).replace("/etc/ssh/sshd_config", str(config))
    )
    for task in tasks:
        if arguments := task.get("ansible.builtin.command"):
            arguments["argv"][1:1] = ["-f", str(config)]
    reload = tasks[-1]
    reload.pop("ansible.builtin.systemd_service")
    reload["ansible.builtin.debug"] = {"msg": "fixture: no daemon reload"}
    playbook = tmp_path / "access.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {"domestic_foreign_ipv4": "192.0.2.10"},
                    "tasks": tasks,
                }
            ]
        )
    )
    for attempt in range(2):
        result = subprocess.run(
            [controller, "-i", "localhost,", str(playbook)], capture_output=True, text=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
        if attempt:
            assert "changed=0" in result.stdout
    if restricted:
        policy = subprocess.check_output([sshd, "-T", "-f", str(config)], text=True)
        assert "khadmin" in policy.split()
        assert "kh-observer@192.0.2.10" in policy.split()
        assert "AllowUsers khadmin\n" in config.read_text()
    else:
        assert config.read_text() == original
