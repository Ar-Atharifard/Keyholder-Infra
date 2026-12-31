import io
import tarfile
from pathlib import Path

import pytest

from scripts.gate_backup import FILES, safe_member
from scripts.gate_snapshot import validate_archive
from scripts.restore_domestic import prepare_link_keys, stage


def test_only_restored_links_get_fresh_keys(tmp_path):
    prepare_link_keys(tmp_path)
    assert not list(tmp_path.iterdir())
    units = tmp_path / "etc/systemd/system"
    units.mkdir(parents=True)
    for name in ("node-link", "backhaul@", "t3"):
        (units / f"kh-{name}.service").touch()
    prepare_link_keys(tmp_path)
    keys = list(tmp_path.glob("etc/kh-*/id"))
    assert len(keys) == len({key.read_bytes() for key in keys}) == 4
    assert all(key.stat().st_mode & 0o077 == 0 for key in keys)


def test_link_backup_excludes_private_keys():
    assert "etc/kh-node-link/known_hosts" in FILES
    for link in ("node-link", "t1", "t2", "t3"):
        key = Path(f"etc/kh-{link}/id")
        assert not any(key.is_relative_to(name) for name in FILES)


@pytest.mark.parametrize("name", ["/etc/shadow", "etc/../shadow"])
def test_reject_traversal(tmp_path: Path, name: str) -> None:
    path = tmp_path / "gate.tar"
    with tarfile.open(path, "w") as archive:
        archive.addfile(tarfile.TarInfo(name))
    with pytest.raises(ValueError):
        validate_archive(path)


@pytest.mark.parametrize(
    "kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.FIFOTYPE]
)
def test_reject_links_and_special_files(tmp_path: Path, kind: bytes) -> None:
    path = tmp_path / "gate.tar"
    with tarfile.open(path, "w") as archive:
        member = tarfile.TarInfo("etc/keyholder-rathole/config")
        member.type = kind
        member.linkname = "/etc/shadow"
        archive.addfile(member)
    with pytest.raises(ValueError):
        validate_archive(path)


def test_accept_regular_private_archive(tmp_path: Path) -> None:
    path = tmp_path / "gate.tar"
    with tarfile.open(path, "w") as archive:
        member = tarfile.TarInfo("etc/keyholder-rathole/server.toml")
        member.size = 4
        archive.addfile(member, io.BytesIO(b"test"))
    validate_archive(path)


@pytest.mark.parametrize(
    "name", ["opt/marzban-node/.venv/bin/python", "a/__pycache__/b", "a/.git/b"]
)
def test_capture_excludes_environment_and_caches(name: str) -> None:
    assert safe_member(tarfile.TarInfo(name)) is None


def test_incomplete_restore_never_publishes_staging_directory(tmp_path: Path) -> None:
    archive_path = tmp_path / "gate.tar"
    with tarfile.open(archive_path, "w") as archive:
        archive.addfile(tarfile.TarInfo("etc/keyholder-domestic/armed"))
    target = tmp_path / "staged"
    with pytest.raises(ValueError, match="incomplete"):
        stage(archive_path, target)
    assert not target.exists()


def test_unexpected_member_is_rejected_even_without_traversal(tmp_path: Path) -> None:
    archive_path = tmp_path / "gate.tar"
    with tarfile.open(archive_path, "w") as archive:
        archive.addfile(tarfile.TarInfo("etc/shadow"))
    with pytest.raises(ValueError, match="Unexpected"):
        stage(archive_path, tmp_path / "staged")


def test_restore_refuses_existing_destination(tmp_path: Path) -> None:
    archive_path = tmp_path / "gate.tar"
    with tarfile.open(archive_path, "w") as archive:
        archive.addfile(tarfile.TarInfo("etc/keyholder-domestic/armed"))
    target = tmp_path / "staged"
    target.mkdir()
    (target / "existing").write_text("keep")
    with pytest.raises(ValueError, match="already exists"):
        stage(archive_path, target)
    assert (target / "existing").read_text() == "keep"
