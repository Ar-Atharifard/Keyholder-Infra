import json

import pytest

from scripts import recovery


def test_postgresql_bundle_tracks_the_dump_and_exact_container_image(tmp_path, monkeypatch):
    settings = tmp_path / "database.json"
    settings.write_text(
        '{"container":"keyholder-postgres","database":"keyholder","role":"keyholder"}'
    )
    settings.chmod(0o600)
    compose = tmp_path / "compose.yml"
    compose.write_text("services: {}")
    inspected = {
        "Image": "sha256:" + "a" * 64,
        "Config": {
            "Labels": {
                "com.docker.compose.project": "keyholder",
                "com.docker.compose.service": "postgres",
                "com.docker.compose.project.config_files": str(compose),
            }
        },
    }

    def docker(args, **kwargs):
        if args[:2] == ["docker", "save"]:
            from pathlib import Path

            Path(args[3]).write_bytes(b"synthetic image")
            return ""
        return json.dumps([inspected])

    monkeypatch.setattr(recovery, "run", docker)
    monkeypatch.setattr(recovery, "postgres_config", lambda path: json.loads(settings.read_text()))
    monkeypatch.setattr(
        recovery, "dump_postgres", lambda cfg, out: out.write_text("synthetic dump")
    )
    bundle = tmp_path / "bundle"
    recovery.capture(
        {
            "service_id": "test",
            "containers": ["keyholder-postgres"],
            "files": {"rootfs/etc/keyholder/postgres-database.json": str(settings)},
            "postgres": {"databases/keyholder.pgdump": "/etc/keyholder/postgres-database.json"},
        },
        bundle,
    )
    manifest = recovery.verify(bundle)
    assert manifest["schema"] == 3
    assert manifest["images"][0]["service"] == "postgres"
    assert manifest["postgres_databases"] == [
        {
            "dump": "databases/keyholder.pgdump",
            "config": "rootfs/etc/keyholder/postgres-database.json",
        }
    ]
    (bundle / "databases/keyholder.pgdump").write_text("corrupt")
    with pytest.raises(ValueError, match="integrity"):
        recovery.verify(bundle)
