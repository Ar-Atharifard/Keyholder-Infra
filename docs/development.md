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

## Debian lab recovery exercise

After lab bootstrap, run `./deploy/lab --recovery`. This uses the same lab inventory,
settings and secrets, captures a synthetic SQLite database with committed WAL data,
backs it up to a fresh encrypted local restic repository, restores it and checks
identity, quota, URL preservation, permissions and failure boundaries. It reads the
bootstrap-installed recovery helpers. Synthetic credentials, data and repository
are deleted when the test exits; the non-secret report is saved at
`.private/lab/recovery-report.json`.

This is a recovery subsystem test. It does not establish off-host durability,
application/container restoration, public subscription delivery or paired tunnels.

## Actual application container exercise

`./deploy/lab --application` builds the public core Dockerfile from an explicit
source allowlist on the foreign VM, runs its migrations and authenticated API,
registers a synthetic account against an internal HTTP subscription fixture, and
captures the real SQLite database, environment and immutable container image.
It then starts the restored database with the saved image and checks the same
subscription token/URL, delivered profiles and quota/usage headers.

No application ports are published. HTTP checks run inside the container against
its loopback listener; the provider network is internal. Test containers
are stopped on exit, while the synthetic source volume and build cache remain for
retries. Results are saved to `.private/lab/application-report.json`. The first
build needs access to the pinned base image and package dependencies. This exercise
does not test Marzban, ISP/CDN reachability, paired tunnels or off-host storage.

## Off-host recovery exercise

`./deploy/lab --offhost` uses the same synthetic recovery checks with an encrypted
restic repository on the domestic VM over SFTP. It generates a dedicated foreign
SSH key, creates an unprivileged storage account restricted to SFTP from that VM,
and pins the host identity obtained over the controller's trusted connection.
It tests that shell execution and TCP forwarding are refused. No workstation
private key is copied and no SSH daemon policy is replaced.

The temporary repository is removed after a successful run; the restricted account
and test identity remain for repeat runs. Results are in
`.private/lab/offhost-report.json`. This verifies cross-VM transport and recovery,
not a geographically independent backup or the real B2 account. Failed runs may
leave an encrypted repository under the dedicated lab account for inspection.

Lab test commands run a shared configuration/access preflight, not the fresh-host
installer. Run `./deploy/lab` once to provision prerequisites, then choose a test.
The preflight rejects non-lab inventories on the controller before remote host
selection, including inventories that would otherwise silently skip every test.

## Real Marzban API exercise

`./deploy/lab --marzban` reuses the application fixture with an immutable Marzban
v0.8.4 linux/amd64 image and a separate synthetic database/project. The core and
panel share an isolated network namespace so the panel can retain its loopback-only
API. No ports are published. The test creates a lab admin with the upstream CLI,
exports an IPv4 VLESS REALITY account through the actual core adapter, and checks
quota changes and account disable/reactivation, then restores both databases and
immutable images with the original core/panel stopped. Subscription identities
and quota/usage must still match after restoration.

Readiness requires the configured REALITY short ID, not just HTTP 200: the pinned
panel can omit it on its first export after startup. Account information labels
may change with time; actual proxy URIs, subscription identity and quota metadata
must match. This does not patch the upstream panel's first-export behavior.

This fixture uses SQLite and does not validate MySQL, Marzban Node or actual tunnel
traffic. The panel image digest is recorded in `deploy/fixtures/marzban.compose.yml`;
a preloaded copy of that exact digest is reused, otherwise a bounded download is
attempted. Results are in `.private/lab/marzban-report.json`. Registry connectivity
failures must not be worked around by changing to unverified mirrors or mutable tags.

## Paired tunnel exercise

After `./deploy/lab --marzban` has cached the pinned image, run
`./deploy/lab --tunnels`. One command tests REALITY forward, FRP with mutual TLS,
and rathole with Noise between the two VMs. It uses the deployment generator and
templates, generated lab identities, and checksum-pinned binaries. Reusable
archives are cached under `.private/lab/artifacts`; reruns work offline.
The FRP hash matches the publisher's checksum; rathole's hash pins the reviewed
official HTTPS release asset, which supplies no separate publisher checksum.
Lab versions and provenance are recorded in `deploy/fixtures/tunnel-artifacts.json`.

A foreign loopback HTTPS fixture supplies the REALITY target and traffic
endpoint. The probe verifies its lab certificate and requires repeated
correct responses and incorrect-password rejection through each path. No external
decoy or production credentials are needed. Configurations are checked as the
unprivileged service user before startup. Eight transient services must stay
healthy without restarts before and after the observation interval.

One service list controls startup and reverse-order cleanup, including failed
runs. Services are not enabled; SSH and firewall policy are unchanged. Generated
files remain for repeat runs. A fresh success report is written only after cleanup
to `.private/lab/tunnels-report.json`.

This validates IPv4 tunnel traffic, not Marzban Node, HAProxy/SNI routing, public/ISP
reachability, reboot recovery or IPv6. These are synthetic lab fixtures, not
production release selections or deployment settings.
