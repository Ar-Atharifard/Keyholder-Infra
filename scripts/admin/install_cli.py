#!/usr/bin/env python3
"""Install checksum-verified complete packages without restarting services."""

import argparse
from pathlib import Path


def install(manifest: Path, artifacts: Path, environment: Path, prefix: Path) -> None:
    from scripts.verify_release import restore_packages

    restore_packages(manifest, artifacts, environment, prefix)


def write_launchers(environment: Path, prefix: Path) -> None:
    """Install entrypoints for a complete package environment; never restart services."""
    python = str(environment / "bin/python")
    directory = prefix / "lib/keyholder-admin"
    directory.mkdir(parents=True, exist_ok=True)
    modules = {
        "host": "scripts.admin.host",
        "monitor": "scripts.monitor",
        "management_bot": "scripts.management_bot",
        "tls": "scripts.tls",
        "proxy_probe": "scripts.proxy_probe",
        "gate_snapshot": "scripts.gate_snapshot",
        "domestic_guard": "scripts.domestic_guard",
        "backhaul_guard": "scripts.backhaul_guard",
        "backhaul_probe": "scripts.backhaul_probe",
        "gate_status": "scripts.gate_status",
        "component_config": "scripts.component_config",
    }
    for filename, module in modules.items():
        wrapper = (
            "#!/usr/bin/env python3\nimport subprocess, sys\n"
            f'raise SystemExit(subprocess.call([{python!r}, "-m", {module!r}, *sys.argv[1:]]))\n'
        )
        destination = directory / (filename + ".py")
        destination.write_text(wrapper)
        destination.chmod(0o755)
    # Server CLI preserves local dispatch by default; the public client defaults to SSH.
    command = prefix / "bin/keyholder"
    command.parent.mkdir(parents=True, exist_ok=True)
    command.write_text(
        "#!/usr/bin/env python3\nimport subprocess, sys\n"
        f"args = sys.argv[1:]\n"
        'if "--local" not in args: args = ["--local", *args]\n'
        f'raise SystemExit(subprocess.call([{python!r}, "-m", "keyholder_infra.cli", *args]))\n'
    )
    command.chmod(0o755)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--venv", type=Path, default=Path("/opt/keyholder-admin"))
    parser.add_argument("--prefix", type=Path, default=Path("/usr/local"))
    args = parser.parse_args()
    if not args.venv.is_absolute() or not args.prefix.is_absolute():
        parser.error("Installation paths must be absolute")
    install(args.manifest, args.artifacts, args.venv, args.prefix)


if __name__ == "__main__":
    main()
