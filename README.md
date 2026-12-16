# Keyholder Infra

Ansible playbooks and supporting tools for deploying and recovering Keyholder, a
backend for managing proxy subscriptions through Marzban.

## What it covers

- Prepare replacement Linux VPSs and restore an existing Keyholder deployment.
- Restore application data, configuration, and the pinned software artifacts.
- Configure the foreign backend host and domestic entry host, then check the pair.
- Run encrypted restic backups, collect health checks, and deliver operational alerts.
- Rehearse a restore in an isolated VM, or exercise the paired setup in a two-VM lab.

The [Ansible quick start](deploy/ansible/QUICKSTART.md) documents the recovery
sequence. You supply existing hosts, a compatible backup, verified SSH host keys,
and DNS changes. The playbooks restore an existing deployment.

## Quick start

Use Python 3.12+ on the controller. Target hosts need SSH and root or working
privilege escalation. The documented amd64 targets are Ubuntu 22.04, Ubuntu 24.04,
and Debian 13. Check the [configuration guide](deploy/ansible/CONFIGURATION.md)
for captured package and node runtime requirements.

For an isolated foreign restore rehearsal:

```sh
./deploy/setup rehearsal
# Fill the inventory, settings, and secrets under .private/rehearsal/.
./deploy/rehearse
```

For replacement VPSs, use `./deploy/setup` to prepare `.private/production/`. Follow
the handover steps in the quick start before running `./deploy/restore-foreign`
and then `./deploy/restore-domestic`. Keep credentials, databases, and backup
archives outside Git. Store recovery credentials in Ansible Vault or protected files.

## Repository layout

| Path | Contents |
| --- | --- |
| [`deploy/ansible/`](deploy/ansible/) | Playbooks, shared roles, and example configuration |
| [`deploy/recovery/`](deploy/recovery/) | Backup configuration and recovery entry point |
| [`deploy/systemd/`](deploy/systemd/) | Service and timer definitions |
| [`scripts/`](scripts/) | Monitoring, recovery, and host administration tools |
| [`docs/`](docs/) | Operator guides and runbooks |

## Validation

[Infrastructure syntax](.github/workflows/syntax.yml) checks the shell entry points
and Ansible playbooks. The manual [integration workflow](.github/workflows/integration.yml)
uses pinned core and client revisions to run tests, lint, package builds, and an
offline package recovery check. See the [lab guide](docs/development.md#debian-lab-recovery-exercise)
for VM exercises. Use the recovery runbook for acceptance after an actual restore.

## Documentation

- [Backup and recovery](docs/disaster-recovery.md)
- [Gemini through Psiphon](docs/psiphon-gemini.md)
- [Replace only the foreign VPS](docs/foreign-migration.md)
- [Operations](docs/operations.md) and [alerts](docs/alerts.md)
- [Development](docs/development.md)

[Keyholder](https://github.com/Ar-Atharifard/Keyholder) provides the backend.
[Keyholder Admin](https://github.com/Ar-Atharifard/Keyholder-Admin) provides the CLI
and Telegram client. Deployment pins the image digest and verifies wheel checksums.

Developed with substantial direct assistance from OpenAI Codex. Human maintainers
review changes and remain responsible for operation.

[MIT license](LICENSE).
