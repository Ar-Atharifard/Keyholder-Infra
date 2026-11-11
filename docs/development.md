# Infrastructure development

This private repository owns deployment, networking, monitoring and recovery.
The sibling `keyholder` repository owns the application and administration API;
`keyholder-admin` owns the reusable public client. Neither public package requires
this repository.

## Workspace

Use Python 3.12+ on the controller, with the public repositories checked out beside
this one. Source checkouts are a development convenience; production consumes
verified artifacts and immutable images.

```sh
uv sync --extra dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

The test environment needs the pinned Ansible controller. Its fixtures use synthetic
data and local SSH/network listeners. They must never load production credentials.

## Code ownership

| Location | Responsibility |
|---|---|
| `deploy/ansible/playbooks/` | Host and operation boundaries |
| `deploy/ansible/roles/keyholder/` | Shared deployment stages and defaults |
| `deploy/systemd/`, `deploy/domestic/` | Service definitions and network assets |
| `scripts/` | Packaged operational tools and recovery bootstrap helpers |
| `src/keyholder_infra/` | Private CLI and public-client composition |
| `tests/` | Synthetic regression and integration checks |
| `.private/` | Ignored operator configuration and reports |

Keep shell launchers thin. Prefer native Ansible modules for host configuration
and tested Python helpers for substantial logic. Change detection should control
reloads and restarts. Add configuration only when an operator has a real choice;
omitted optional settings retain built-in defaults.

## Artifact recovery check

Build the complete packages and exercise capture, staging, offline installation
and installed CLI execution in a fresh temporary environment:

```sh
uv build --wheel --out-dir /tmp/keyholder-wheels
uv build --project ../keyholder-admin --wheel --out-dir /tmp/keyholder-wheels
uv run python -m tests.check_packages /tmp/keyholder-wheels
```

Use an empty artifact directory for each build. This check creates synthetic test
release identities; it does not publish a release or validate a real image digest.
The pinned integration workflow runs it alongside the regression suite.

## Verification boundaries

Unit/controller tests and offline package recovery do not prove VPS compatibility,
public routing or a rebooted full-stack restore. Use the isolated rehearsal and a
separate synthetic two-host lab for those checks. Cover supported OS versions,
IPv4-only and mixed/dual-stack pairs, interrupted downloads, restrictive SSH policy,
service activation and a restore from the newly generated backup.

See [QUICKSTART](../deploy/ansible/QUICKSTART.md) for operator steps and
[disaster recovery](disaster-recovery.md) for acceptance and rollback boundaries.
No CI workflow deploys production.
