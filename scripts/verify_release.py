"""Verify a private release lock and all local artifacts without network access."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any


def verify(manifest: Path, directory: Path) -> dict[str, Any]:
    data = json.loads(manifest.read_text())
    if data.get("schema") != 1:
        raise ValueError("Unsupported release lock schema")
    for component in ("core", "admin", "infra"):
        spec = data[component]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", spec["version"]):
            raise ValueError("Invalid pinned version")
        if not re.fullmatch(r"[a-f0-9]{40}", spec["commit"]):
            raise ValueError("Pin full reviewed source commits")
    if not re.fullmatch(r"[a-z0-9._:/-]+@sha256:[a-f0-9]{64}", data["core"]["image"]):
        raise ValueError("Pin an immutable image digest")
    artifacts = data["artifacts"]
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("Release artifacts are required")
    for component in ("admin", "infra"):
        name = "keyholder_" + component + "-" + data[component]["version"] + "-py3-none-any.whl"
        if name not in artifacts:
            raise ValueError("Complete admin and infra wheel artifacts are required")
    for name, checksum in artifacts.items():
        if Path(name).name != name or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise ValueError("Invalid artifact name or checksum")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Artifact must be a regular local file")
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            actual = digest.hexdigest()
        if actual != checksum:
            raise ValueError("Artifact checksum mismatch")
    return data


def restore_packages(manifest: Path, directory: Path, environment: Path, prefix: Path) -> None:
    """Bootstrap verified artifacts before importing any recovered package code."""
    import sys

    data = verify(manifest, directory)
    if sys.version_info < (3, 10):  # noqa: UP036 - standalone bootstrap can precede installation
        raise ValueError("Python 3.10+ is required")
    subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
    with tempfile.TemporaryDirectory(prefix="keyholder-install-") as work:
        requirements = Path(work) / "requirements.txt"
        requirements.write_text(
            "".join(
                str((directory / name).resolve()) + " --hash=sha256:" + checksum + "\n"
                for name, checksum in data["artifacts"].items()
                if name.endswith(".whl")
            )
        )
        python = str(environment / "bin/python")
        subprocess.run(
            [
                python,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--require-hashes",
                "-r",
                str(requirements),
            ],
            check=True,
        )
    subprocess.run([python, "-m", "pip", "check"], check=True)
    subprocess.run(
        [
            python,
            "-c",
            "from pathlib import Path; import sys; "
            "from scripts.admin.install_cli import write_launchers; "
            "write_launchers(Path(sys.argv[1]), Path(sys.argv[2])); "
            "record = Path(sys.argv[2]) / 'lib/keyholder-admin/installed-release.json'; "
            "record.write_bytes(Path(sys.argv[3]).read_bytes())",
            str(environment),
            str(prefix),
            str(manifest),
        ],
        check=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--environment", type=Path, default=Path("/opt/keyholder-admin"))
    parser.add_argument("--prefix", type=Path, default=Path("/usr/local"))
    args = parser.parse_args()
    data = verify(args.manifest, args.directory)
    if args.install:
        restore_packages(args.manifest, args.directory, args.environment, args.prefix)
    print(data["core"]["image"])


if __name__ == "__main__":
    main()
