"""Exercise real wheel capture, offline recovery and installed entrypoints.

Run with a directory containing newly built admin and infrastructure wheels.
The generated release identities are synthetic test fixtures, never release locks.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts import recovery
from scripts.verify_release import restore_packages


def check(artifacts: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="keyholder-packages-") as temporary:
        root = Path(temporary)
        data = {"schema": 1, "artifacts": {}}
        for component in ("admin", "infra"):
            wheels = list(artifacts.glob(f"keyholder_{component}-*-py3-none-any.whl"))
            if len(wheels) != 1:
                raise ValueError("Supply exactly one wheel per component")
            wheel = wheels[0]
            version = re.fullmatch(r"keyholder_\w+-(\d+\.\d+\.\d+)-py3-none-any.whl", wheel.name)[1]
            data[component] = {"version": version, "commit": "a" * 40}
            data["artifacts"][wheel.name] = hashlib.sha256(wheel.read_bytes()).hexdigest()
        data["core"] = {
            "version": "0.0.0",
            "commit": "a" * 40,
            "image": "ghcr.io/example/test-fixture@sha256:" + "b" * 64,
        }
        lock = root / "release.json"
        lock.write_text(json.dumps(data))
        recovery.capture(
            {
                "service_id": "test-fixture",
                "files": {"release.json": str(lock)},
                "trees": {"artifacts": str(artifacts)},
            },
            root / "bundle",
        )
        recovery.stage(root / "bundle", root / "staged")
        restore_packages(
            root / "staged/release.json", root / "staged/artifacts", root / "env", root / "prefix"
        )
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        python = str(root / "env/bin/python")
        subprocess.run(
            [
                python,
                "-I",
                "-c",
                "import keyholder_admin, keyholder_infra; from scripts import proxy_probe; "
                "assert callable(proxy_probe.accept)",
            ],
            check=True,
            cwd=root,
            env=environment,
        )
        subprocess.run(
            [str(root / "prefix/bin/keyholder"), "--help"],
            check=True,
            cwd=root,
            env=environment,
            stdout=subprocess.DEVNULL,
        )
        assert (
            json.loads((root / "prefix/lib/keyholder-admin/installed-release.json").read_text())
            == data
        )
        print("Real package capture, offline recovery and installed CLI passed.")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
