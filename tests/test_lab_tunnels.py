"""Lab artifact verification must precede extraction or executable replacement."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from tests import lab_tunnels


def lock(monkeypatch, root, data, archive="fixture.zip"):
    source = root / "source"
    (source / "deploy/fixtures").mkdir(parents=True)
    (source / "deploy/fixtures/tunnel-artifacts.json").write_text(
        json.dumps(
            [
                {
                    "archive": archive,
                    "url": "https://example.invalid/fixture",
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "members": {"tool": "tool"},
                }
            ]
        )
    )
    monkeypatch.setattr(lab_tunnels, "__file__", str(source / "tests/lab_tunnels.py"))


def package():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("tool", b"verified payload")
        archive.writestr("../../outside", b"must not be extracted")
    return buffer.getvalue()


def test_verified_artifacts_extract_only_selected_members_and_work_offline(monkeypatch, tmp_path):
    data = package()
    lock(monkeypatch, tmp_path, data)
    monkeypatch.setattr(lab_tunnels.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data))
    target = tmp_path / "cache"
    lab_tunnels.artifacts(target)
    assert (target / "tool").read_bytes() == b"verified payload"
    assert not (tmp_path.parent / "outside").exists()
    assert sorted(p.name for p in target.iterdir()) == ["fixture.zip", "tool"]

    def offline(*args, **kwargs):
        raise AssertionError("Verified cache must not require the network")

    monkeypatch.setattr(lab_tunnels.urllib.request, "urlopen", offline)
    lab_tunnels.artifacts(target)


@pytest.mark.parametrize("cached", [False, True])
def test_corruption_never_replaces_the_previous_executable(monkeypatch, tmp_path, cached):
    lock(monkeypatch, tmp_path, package())
    target = tmp_path / "cache"
    target.mkdir()
    (target / "tool").write_bytes(b"previous executable")
    if cached:
        (target / "fixture.zip").write_bytes(b"corrupt")
    monkeypatch.setattr(
        lab_tunnels.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"corrupt")
    )
    with pytest.raises(ValueError, match="checksum mismatch"):
        lab_tunnels.artifacts(target)
    assert (target / "tool").read_bytes() == b"previous executable"
    assert not list(target.glob("tmp*"))
    if not cached:
        assert not (target / "fixture.zip").exists()


def test_tar_symlink_payload_is_rejected(monkeypatch, tmp_path):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo("tool")
        member.type = tarfile.SYMTYPE
        member.linkname = "/etc/passwd"
        archive.addfile(member)
    data = buffer.getvalue()
    lock(monkeypatch, tmp_path, data, "fixture.tar.gz")
    monkeypatch.setattr(lab_tunnels.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data))
    with pytest.raises(ValueError, match="regular file"):
        lab_tunnels.artifacts(tmp_path / "cache")
    assert not (tmp_path / "cache/tool").exists()


def test_corrupt_artifact_clears_old_report_before_host_changes(tmp_path):
    controller = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")
    if not controller:
        pytest.skip("Pinned controller required")
    (tmp_path / "inventory.yml").write_text(
        "lab_targets:\n  vars:\n    ansible_connection: local\n"
        "    ansible_become_method: su\n  hosts:\n    lab-foreign: {}\n    lab-domestic: {}\n"
    )
    (tmp_path / "settings.yml").write_text("lab_hosts_disposable: true\n")
    (tmp_path / "secrets.yml").write_text(
        "lab_root_passwords: {lab-foreign: unused, lab-domestic: unused}\n"
    )
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/frp_0.61.2_linux_amd64.tar.gz").write_bytes(b"corrupt")
    report = tmp_path / "tunnels-report.json"
    report.write_text('{"passed": true}')
    result = subprocess.run(
        [
            controller,
            "-i",
            str(tmp_path / "inventory.yml"),
            str(Path(__file__).parents[1] / "deploy/ansible/playbooks/lab-tunnels.yml"),
        ],
        env={**os.environ, "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible")},
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode != 0
    assert "checksum mismatch" in result.stdout
    assert not report.exists()
    assert "TASK [Install the traffic probe" not in result.stdout
