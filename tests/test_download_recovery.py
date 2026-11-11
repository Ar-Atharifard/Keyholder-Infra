import json
import subprocess
from pathlib import Path

import pytest

from scripts import download_recovery as recovery


def test_latest_is_pinned_before_transfer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    identity = "a" * 64

    def run(argv: list[str]) -> bytes:
        if "snapshots" in argv:
            return json.dumps([{"id": identity}]).encode()
        raise subprocess.CalledProcessError(1, argv)

    monkeypatch.setattr(recovery, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        recovery.download("latest", tmp_path, tmp_path / "bundle")
    assert (tmp_path / ".snapshot-id").read_text() == identity
    identity = "b" * 64
    with pytest.raises(ValueError, match="another snapshot"):
        recovery.download("latest", tmp_path, tmp_path / "bundle")


def test_overlapping_downloads_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import fcntl

    def unexpected(argv: list[str]) -> bytes:
        pytest.fail("A competing downloader must not invoke restic")

    monkeypatch.setattr(recovery, "run", unexpected)
    with (tmp_path / ".download-lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            recovery.download("a" * 64, tmp_path, tmp_path / "bundle")


def test_interrupted_transfer_resumes_only_the_same_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "download"
    calls = []

    def interrupted(argv: list[str]) -> bytes:
        calls.append(argv)
        (target / "partial").write_text("partial-transfer")
        raise subprocess.CalledProcessError(1, argv, stderr="SECRET")

    monkeypatch.setattr(recovery, "run", interrupted)
    with pytest.raises(subprocess.CalledProcessError):
        recovery.download("a" * 64, target, target / "bundle")
    assert (target / ".snapshot-id").read_text() == "a" * 64
    with pytest.raises(ValueError, match="another snapshot"):
        recovery.download("b" * 64, target, target / "bundle")
    assert len(calls) == 1
    monkeypatch.setattr(recovery, "run", lambda argv: calls.append(argv) or b"")
    recovery.download("a" * 64, target, target / "bundle")
    assert calls[-2][calls[-2].index("restore") + 1] == "a" * 64
    assert "--verify" in calls[-2]
    assert calls[-1][1] == "verify"
    assert (target / "partial").read_text() == "partial-transfer"


@pytest.mark.parametrize(
    "unsafe", ["unmanaged", "destination-link", "checkpoint-link", "nested-link"]
)
def test_refuses_unmanaged_or_symlinked_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unsafe: str
) -> None:
    target = tmp_path / "download"
    target.mkdir()
    (target / ".snapshot-id").write_text("a" * 64)
    if unsafe == "unmanaged":
        (target / ".snapshot-id").unlink()
        (target / "unknown").touch()
    elif unsafe == "destination-link":
        link = tmp_path / "link"
        link.symlink_to(target)
        target = link
    elif unsafe == "checkpoint-link":
        (target / ".snapshot-id").unlink()
        (target / ".snapshot-id").symlink_to(tmp_path / "missing")
    else:
        (target / "nested").symlink_to(tmp_path / "outside")

    def unexpected(argv: list[str]) -> bytes:
        pytest.fail("Unsafe downloads must not invoke restic")

    monkeypatch.setattr(recovery, "run", unexpected)
    with pytest.raises(ValueError):
        recovery.download("a" * 64, target, target / "bundle")
