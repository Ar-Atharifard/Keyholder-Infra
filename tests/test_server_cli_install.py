import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.admin.install_cli import install, write_launchers
from scripts.verify_release import verify


def release(tmp_path: Path) -> Path:
    artifacts = {}
    for package in ("admin", "infra"):
        name = f"keyholder_{package}-0.2.0-py3-none-any.whl"
        contents = package.encode()
        (tmp_path / name).write_bytes(contents)
        artifacts[name] = hashlib.sha256(contents).hexdigest()
    data = {"schema": 1, "artifacts": artifacts}
    data.update(
        {name: {"version": "0.2.0", "commit": "a" * 40} for name in ("core", "admin", "infra")}
    )
    data["core"]["image"] = "ghcr.io/example/keyholder@sha256:" + "b" * 64
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(data))
    return manifest


def test_installer_uses_complete_verified_wheels_and_offline_dependencies(tmp_path: Path) -> None:
    manifest = release(tmp_path)
    environment = tmp_path / "venv"
    prefix = tmp_path / "prefix"
    with patch("subprocess.run") as run:
        install(manifest, tmp_path, environment, prefix)
    assert run.call_count == 4
    command = run.call_args_list[1].args[0]
    assert "--no-index" in command
    assert "--require-hashes" in command
    assert "--no-deps" in command
    write_launchers(environment, prefix)
    assert command[0] == str(environment / "bin/python")
    wrapper = (prefix / "bin/keyholder").read_text()
    assert "keyholder_infra.cli" in wrapper and "--local" in wrapper
    assert (prefix / "lib/keyholder-admin/host.py").is_file()


@pytest.mark.parametrize("failure", ["checksum", "mutable-image", "traversal", "missing-wheel"])
def test_bad_release_cannot_install_or_mutate_environment(tmp_path: Path, failure: str) -> None:
    manifest = release(tmp_path)
    data = json.loads(manifest.read_text())
    if failure == "checksum":
        data["artifacts"][next(iter(data["artifacts"]))] = "0" * 64
    elif failure == "mutable-image":
        data["core"]["image"] = "ghcr.io/example/keyholder:latest"
    elif failure == "traversal":
        data["artifacts"]["../escape.whl"] = "0" * 64
    else:
        data["artifacts"].pop(next(iter(data["artifacts"])))
    manifest.write_text(json.dumps(data))
    with patch("subprocess.run") as run, pytest.raises(ValueError):
        install(manifest, tmp_path, tmp_path / "venv", tmp_path / "prefix")
    run.assert_not_called()
    assert not (tmp_path / "prefix").exists()


def test_release_lock_returns_verified_immutable_image(tmp_path: Path) -> None:
    manifest = release(tmp_path)
    assert "@sha256:" in verify(manifest, tmp_path)["core"]["image"]


def test_artifacts_survive_capture_and_bootstrap_verifies_before_execution(tmp_path: Path) -> None:
    from scripts import recovery
    from scripts.verify_release import restore_packages

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    manifest = release(artifacts)
    config = {
        "service_id": "fixture",
        "files": {"rootfs/etc/keyholder/release-lock.json": str(manifest)},
        "trees": {"rootfs/opt/keyholder/releases": str(artifacts)},
    }
    bundle, staged = tmp_path / "bundle", tmp_path / "staged"
    recovery.capture(config, bundle)
    recovery.stage(bundle, staged)
    restored_lock = staged / "rootfs/etc/keyholder/release-lock.json"
    restored_artifacts = staged / "rootfs/opt/keyholder/releases"
    with patch("subprocess.run") as run:
        restore_packages(restored_lock, restored_artifacts, tmp_path / "env", tmp_path / "prefix")
    assert run.call_count == 4
    assert "--require-hashes" in run.call_args_list[1].args[0]
    assert "--no-index" in run.call_args_list[1].args[0]
    assert run.call_args_list[2].args[0][-1] == "check"
    assert "write_launchers" in run.call_args_list[3].args[0][2]
    next(restored_artifacts.glob("*.whl")).write_bytes(b"tampered")
    with patch("subprocess.run") as run, pytest.raises(ValueError, match="checksum"):
        restore_packages(restored_lock, restored_artifacts, tmp_path / "env", tmp_path / "prefix")
    run.assert_not_called()


def test_default_capture_inventory_excludes_installed_environments() -> None:
    config = json.loads(
        (Path(__file__).parents[1] / "deploy/recovery/capture.example.json").read_text()
    )
    assert "/opt/keyholder-admin" not in config["trees"].values()
    assert "/opt/keyholder/releases" in config["trees"].values()
    assert "/etc/keyholder/release-lock.json" in config["files"].values()
