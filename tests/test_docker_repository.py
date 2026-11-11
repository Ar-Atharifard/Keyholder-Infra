"""Apply the real repository tasks locally without apt-key/gpg or target package changes."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(
    "distribution,codename", [("debian", "trixie"), ("ubuntu", "jammy"), ("ubuntu", "noble")]
)
def test_deb822_repository_is_idempotent_and_preserves_unrelated_sources(
    tmp_path: Path, distribution: str, codename: str
) -> None:
    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not controller:
        pytest.skip("Pinned controller required for module integration test")
    tasks = yaml.safe_load(
        (ROOT / "deploy/ansible/roles/keyholder/tasks/stages/bootstrap.yml").read_text()
    )
    configure = next(
        task
        for task in tasks
        if task["name"] == "Configure Docker upstream repository in deb822 format"
    )
    migrate = next(
        task
        for task in tasks
        if task["name"] == "Remove only the obsolete managed Docker list entry"
    )
    destination = tmp_path / "docker.sources"
    legacy = tmp_path / "docker.list"
    unrelated = "deb https://example.invalid/apt stable main\n"
    legacy.write_text(
        "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/"
        + distribution
        + " "
        + codename
        + " stable\n"
        + unrelated
    )
    arguments = configure["ansible.builtin.template"]
    arguments.update(
        src=str(ROOT / "deploy/ansible/templates/docker.sources.j2"), dest=str(destination)
    )
    arguments.pop("owner")
    arguments.pop("group")
    migrate["ansible.builtin.lineinfile"]["path"] = str(legacy)
    play = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "keyholder_platform": {
                    "docker_distribution": distribution,
                    "docker_codename": codename,
                },
                "keyholder_docker_arch": "amd64",
            },
            "tasks": [configure, migrate],
        }
    ]
    path = tmp_path / "repository.yml"
    path.write_text(yaml.safe_dump(play))
    for run in range(2):
        result = subprocess.run(
            [controller, "-i", "localhost,", str(path)],
            check=True,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "ANSIBLE_LOCAL_TEMP": str(tmp_path / "local"),
                "ANSIBLE_REMOTE_TEMP": str(tmp_path / "remote"),
            },
        )
        if run:
            assert "changed=0" in result.stdout
    fields = dict(line.split(": ", 1) for line in destination.read_text().splitlines())
    assert fields == {
        "Types": "deb",
        "URIs": "https://download.docker.com/linux/" + distribution,
        "Suites": codename,
        "Components": "stable",
        "Architectures": "amd64",
        "Signed-By": "/etc/apt/keyrings/docker.asc",
    }
    assert legacy.read_text() == unrelated
