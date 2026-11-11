"""Run actual controller-side preflight without contacting a VPS."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]


@pytest.fixture
def controller() -> str:
    executable = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not executable:
        pytest.skip("Install the pinned controller dev dependency for Ansible integration checks")
    return executable


@pytest.mark.parametrize(
    "failure",
    [
        None,
        "vault",
        "short-existing-password",
        "placeholders",
        "rehearsal-placeholder",
        "handover",
        "snapshot",
        "secret-newline",
        "missing-host-key",
    ],
)
def test_preflight_is_noninteractive_and_rejects_bad_configuration(
    tmp_path: Path, controller: str, failure: str | None
) -> None:
    key = tmp_path / "host-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    secret = "fixture-repository-password-never-print-this-value"
    variables = {
        "deployment_empty_hosts_confirmed": True,
        "deployment_console_access_confirmed": True,
        "deployment_policy_reviewed": True,
        "deployment_old_foreign_stopped": True,
        "recovery_snapshot": "a" * 64,
        "deployment_ssh_private_key_file": str(key),
        "deployment_known_hosts_file": str(tmp_path / "private/known_hosts"),
        "bootstrap_ssh_host_key": key.with_suffix(".pub").read_text().strip(),
        "recovery_repository": "s3:https://example.invalid/bucket/keyholder",
        "recovery_repository_password": secret,
        "recovery_repository_environment": {
            "AWS_ACCESS_KEY_ID": "fixture",
            "AWS_SECRET_ACCESS_KEY": "fixture",
        },
    }
    if failure == "short-existing-password":
        variables["recovery_repository_password"] = "old-password"
    if failure == "placeholders":
        variables["recovery_repository"] = "b2:CHANGE_ME_BUCKET:keyholder"
        variables["recovery_repository_environment"] = {"B2_ACCOUNT_KEY": "CHANGE_ME"}
    if failure == "rehearsal-placeholder":
        variables["recovery_environment"] = "rehearsal"
        variables["recovery_snapshot"] = "CHANGE_ME_FULL_64_CHARACTER_SNAPSHOT_ID"
    if failure == "handover":
        variables["deployment_old_foreign_stopped"] = False
    if failure == "snapshot":
        variables["recovery_snapshot"] = "latest"
    if failure == "secret-newline":
        variables["recovery_repository_password"] = secret + "\nINJECTED=bad"
    if failure == "missing-host-key":
        variables["bootstrap_ssh_host_key"] = "ssh-ed25519 CHANGE_ME"
    values = tmp_path / "variables.yml"
    values.write_text(yaml.safe_dump(variables))
    play = [
        {
            "hosts": "fixture",
            "gather_facts": False,
            "vars_files": [str(values)],
            "tasks": [
                {
                    "ansible.builtin.import_role": {
                        "name": str(ROOT / "deploy/ansible/roles/keyholder"),
                        "tasks_from": "preflight",
                        "public": True,
                    }
                }
            ],
        }
    ]
    config = tmp_path / "play.yml"
    config.write_text(yaml.safe_dump(play))
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "hosts": {
                        "fixture": {"ansible_host": "192.0.2.10", "ansible_port": 22},
                        "replacement-foreign": {
                            "ansible_host": "192.0.2.10",
                            "previous_ipv4": "192.0.2.11",
                        },
                        "replacement-domestic": {
                            "ansible_host": "192.0.2.20",
                            "previous_ipv4": "192.0.2.21",
                        },
                    }
                }
            }
        )
    )
    extra_environment = {}
    if failure == "vault":
        vault_password = tmp_path / "vault-password"
        vault_password.write_text("fixture-local-vault-password")
        vault_password.chmod(0o600)
        subprocess.run(
            [
                str(Path(controller).with_name("ansible-vault")),
                "encrypt",
                "--vault-password-file",
                str(vault_password),
                str(values),
            ],
            check=True,
            capture_output=True,
            env={**os.environ, "ANSIBLE_LOCAL_TEMP": str(tmp_path / "vault-tmp")},
        )
        extra_environment["ANSIBLE_VAULT_PASSWORD_FILE"] = str(vault_password)
    result = subprocess.run(
        [controller, "-i", str(inventory), str(config)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        env={
            **os.environ,
            **extra_environment,
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible"),
            "ANSIBLE_REMOTE_TEMP": str(tmp_path / "remote"),
        },
    )
    assert secret not in result.stdout + result.stderr
    assert "old-password" not in result.stdout + result.stderr
    if failure == "placeholders":
        assert "recovery_repository_environment" in result.stdout
        assert "CHANGE_ME_BUCKET" not in result.stdout
    assert (result.returncode == 0) == (failure in (None, "vault", "short-existing-password")), (
        result.stdout + result.stderr
    )
    assert (tmp_path / "private/known_hosts").exists() == (
        failure in (None, "vault", "short-existing-password")
    )


def test_normal_playbooks_have_no_prompt_or_external_bootstrap_command() -> None:
    paths = list((ROOT / "deploy/ansible/playbooks").glob("*.yml"))
    paths += list((ROOT / "deploy/ansible/roles/keyholder/tasks").rglob("*.yml"))
    for path in paths:
        text = path.read_text()
        assert "ansible.builtin.pause:" not in text
        assert "vars_prompt:" not in text
        assert "configure-b2" not in text
    assert not (ROOT / "scripts/deploy_pair.py").exists()
