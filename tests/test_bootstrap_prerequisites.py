"""Fresh-host bootstrap must work before fact gathering or target Python."""

import shlex
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).parents[1]


def test_raw_bootstrap_renders_valid_shell_with_quoted_environment_pins() -> None:
    tasks = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/bootstrap-python.yml").read_text()
    )
    code = next(task["ansible.builtin.raw"] for task in tasks if "register" in task)
    environment = jinja2.Environment()
    environment.filters["quote"] = lambda value: shlex.quote(str(value))
    for pins in (
        {},
        {"keyholder_expected_distribution": "Debian", "keyholder_expected_version": "13"},
        {"keyholder_expected_distribution": "bad'; exit 0; #"},
    ):
        rendered = environment.from_string(code).render(**pins)
        subprocess.run(["sh", "-n"], input=rendered, text=True, check=True)


def test_rehearsal_launcher_uses_native_inventory_without_prompts(tmp_path: Path) -> None:
    import shutil

    root = tmp_path / "workspace"
    deploy = root / "deploy"
    (deploy / "ansible").mkdir(parents=True)
    private = root / ".private"
    runner = private / "ansible-venv/bin/ansible-playbook"
    runner.parent.mkdir(parents=True)
    runner.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    runner.chmod(0o755)
    for name in ("vm", "deployment", "secrets"):
        (private / (name + ".yml")).write_text("fixture: true\n")
    shutil.copy2(ROOT / "deploy/rehearse", deploy / "rehearse")
    shutil.copy2(ROOT / "deploy/ansible/run", deploy / "ansible/run")
    for arguments in ([], ["--check"], ["--finish"]):
        result = subprocess.run(
            [str(deploy / "rehearse"), *arguments], check=True, capture_output=True, text=True
        )
        args = result.stdout.splitlines()
        assert str(private / "vm.yml") in args
        assert str(deploy / "ansible/playbooks/rehearsal.yml") in args
        assert not any(arg.startswith("--ask") for arg in args)
        if arguments:
            assert "recovery_finish_only=true" in args
        if arguments == ["--check"]:
            assert "recovery_check_only=true" in args


def test_local_setup_is_private_and_preserves_existing_configuration(tmp_path: Path) -> None:
    import shutil

    root = tmp_path / "workspace"
    examples = root / "deploy/ansible/config"
    examples.mkdir(parents=True)
    (examples / "vm.example.yml").write_text("recovery_environment: rehearsal\n")
    for name in ("inventory", "deployment", "secrets"):
        (examples / (name + ".example.yml")).write_text("fixture: true\n")
    script = root / "deploy/setup"
    shutil.copy2(ROOT / "deploy/setup", script)
    subprocess.run([str(script)], check=True, capture_output=True)
    private = root / ".private"
    assert private.stat().st_mode & 0o777 == 0o700
    assert (private / "vm.yml").stat().st_mode & 0o777 == 0o600
    (private / "vm.yml").write_text("owner configuration\n")
    subprocess.run([str(script)], check=True, capture_output=True)
    assert (private / "vm.yml").read_text() == "owner configuration\n"


@pytest.mark.parametrize(
    "release,expected,success",
    [
        ("24.04", "24.04", True),
        ("24.04", "22.04", False),
        ("26.04", "26.04", False),
    ],
)
def test_raw_bootstrap_checks_ubuntu_release_before_package_changes(
    tmp_path: Path, release: str, expected: str, success: bool
) -> None:
    tasks = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/bootstrap-python.yml").read_text()
    )
    code = next(task["ansible.builtin.raw"] for task in tasks if "register" in task)
    # Execute only OS/pin validation; never invoke apt or touch the host.
    code = code.split("if [ ! -x /usr/bin/python3 ]", 1)[0]
    os_release = tmp_path / "os-release"
    os_release.write_text(f"ID=ubuntu\nVERSION_ID={release}\n")
    code = code.replace(". /etc/os-release", ". " + shlex.quote(str(os_release)))
    environment = jinja2.Environment()
    environment.filters["quote"] = lambda value: shlex.quote(str(value))
    rendered = environment.from_string(code).render(
        keyholder_expected_distribution="Ubuntu", keyholder_expected_version=expected
    )
    result = subprocess.run(
        ["sh"],
        input="uname() { echo x86_64; }\n" + rendered,
        text=True,
        capture_output=True,
    )
    assert (result.returncode == 0) == success


def test_foreign_launcher_exposes_safe_preparation_and_resume(tmp_path: Path) -> None:
    import shutil

    root = tmp_path / "workspace"
    deploy = root / "deploy"
    (deploy / "ansible").mkdir(parents=True)
    private = root / ".private"
    runner = private / "ansible-venv/bin/ansible-playbook"
    runner.parent.mkdir(parents=True)
    runner.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    runner.chmod(0o755)
    for name in ("inventory", "deployment", "secrets"):
        (private / (name + ".yml")).write_text("fixture: true\n")
    for name in ("restore-foreign", "restore-domestic"):
        shutil.copy2(ROOT / "deploy" / name, deploy / name)
    shutil.copy2(ROOT / "deploy/ansible/run", deploy / "ansible/run")
    for option, expected in [
        ("--prepare", ["foreign_prepare_only=true"]),
        ("--resume", ["foreign_resume=true", "ansible_user=khadmin", "ansible_port=2222"]),
        ("--cutover", ["ansible_user=khadmin", "ansible_port=2222"]),
    ]:
        result = subprocess.run(
            [str(deploy / "restore-foreign"), option], capture_output=True, text=True, check=True
        )
        args = result.stdout.splitlines()
        playbook = "foreign-cutover.yml" if option == "--cutover" else "foreign.yml"
        assert str(deploy / "ansible/playbooks" / playbook) in args
        assert all(value in args for value in expected)
        assert not any("old_foreign_stopped" in value for value in args)
        rejected = subprocess.run(
            [str(deploy / "restore-domestic"), option], capture_output=True, text=True
        )
        assert rejected.returncode != 0


def test_foreign_cutover_rejects_unapproved_handover_before_touching_domestic(
    tmp_path: Path,
) -> None:
    import os
    import shutil

    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not controller:
        pytest.skip("Pinned controller required")
    plays = yaml.safe_load((ROOT / "deploy/ansible/playbooks/foreign-cutover.yml").read_text())
    config = tmp_path / "config.yml"
    config.write_text(
        yaml.safe_dump(
            {
                "deployment_old_foreign_stopped": True,
                "deployment_cutover_approved": False,
                "deployment_old_domestic_stopped": False,
            }
        )
    )
    for play in plays:
        play["vars_files"] = [str(config)]
        play["vars"]["ansible_connection"] = "local"
    # Any task after the handover guard is forbidden in this local fixture.
    plays[0]["tasks"][1:] = [{"ansible.builtin.fail": {"msg": "UNSAFE_FOREIGN"}}]
    plays[1]["tasks"] = [{"ansible.builtin.fail": {"msg": "UNSAFE_DOMESTIC"}}]
    plays[2]["tasks"] = [{"ansible.builtin.fail": {"msg": "UNSAFE_ACTIVATION"}}]
    playbook = tmp_path / "cutover.yml"
    playbook.write_text(yaml.safe_dump(plays))
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "children": {
                        "recovery_targets": {"hosts": {"replacement-foreign": {}}},
                        "domestic_targets": {"hosts": {"replacement-domestic": {}}},
                    }
                }
            }
        )
    )
    result = subprocess.run(
        [controller, "-i", str(inventory), str(playbook)], text=True, capture_output=True
    )
    assert result.returncode != 0
    assert "Require approved foreign-only handover" in result.stdout
    assert "UNSAFE_" not in result.stdout + result.stderr


def test_cutover_loads_ssh_defaults_in_every_play_with_real_inventory_options(
    tmp_path: Path,
) -> None:
    import os
    import shutil

    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not controller:
        pytest.skip("Pinned controller required")
    plays = yaml.safe_load((ROOT / "deploy/ansible/playbooks/foreign-cutover.yml").read_text())
    config = tmp_path / "config.yml"
    config.write_text(
        yaml.safe_dump(
            {
                "deployment_ssh_private_key_file": str(tmp_path / "login-key"),
                "deployment_old_foreign_stopped": True,
                "deployment_cutover_approved": True,
                "deployment_old_domestic_stopped": False,
            }
        )
    )
    for play in plays:
        play["vars_files"] = [str(config)]
        play["vars"]["ansible_connection"] = "local"
        # Keep real static imports/default scoping. Network validation runs only
        # on localhost; replace server operations with assertions on SSH options.
        imports = [t for t in play["tasks"] if "ansible.builtin.import_role" in t]
        assert imports
        for task in imports:
            task["ansible.builtin.import_role"].update(
                name=str(ROOT / "deploy/ansible/roles/keyholder"), tasks_from="network"
            )
        play["tasks"] = [
            {
                "ansible.builtin.assert": {
                    "that": [
                        "deployment_known_hosts_file | length > 0",
                        "deployment_known_hosts_file in ansible_ssh_common_args",
                        "'StrictHostKeyChecking=yes' in ansible_ssh_common_args",
                        "ansible_ssh_private_key_file == deployment_ssh_private_key_file",
                    ]
                }
            },
            *imports,
        ]
    inventory = yaml.safe_load((ROOT / "deploy/ansible/config/inventory.example.yml").read_text())
    inventory_file = tmp_path / "inventory.yml"
    inventory_file.write_text(yaml.safe_dump(inventory))
    playbook = tmp_path / "cutover.yml"
    playbook.write_text(yaml.safe_dump(plays))
    result = subprocess.run(
        [controller, "-i", str(inventory_file), str(playbook)], text=True, capture_output=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
