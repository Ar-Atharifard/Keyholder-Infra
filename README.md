# keyholder-infra — PRIVATE

Operational deployment, networking, monitoring, recovery, host dispatch and personal
tooling for this VPN service. Keep this repository private. Credentials, customer
DBs, archives and repository passwords remain outside Git; `.private` is ignored.
No remote was created or published by the local repository split.

## Deploy an existing service onto replacement VPSes

Prepare native Ansible inventory, deployment settings and secrets once:

```sh
./deploy/setup
```

Then one Ansible invocation per VPS:

```sh
./deploy/restore-foreign
./deploy/restore-domestic
```

An isolated VM has its own command:

```sh
./deploy/rehearse
```

There are no runtime configuration prompts, second-terminal credential commands or
custom replacement-plan generator. Verified server public keys, a pinned backup
snapshot and explicit handover declarations are supplied in files. Standard Ansible
Vault is supported. Direct `ansible-playbook` usage works too.

Read [QUICKSTART](deploy/ansible/QUICKSTART.md) and
[configuration](deploy/ansible/CONFIGURATION.md). These restore a compatible existing
backup, not a new business stack from scratch. The full two-host VM rehearsal remains
required before production acceptance. Old-server shutdown and DNS management are
external prerequisites, checked/declared rather than prompted for mid-run.

## Ownership and packages

`deploy/ansible/playbooks` exposes foreign/domestic/rehearsal entrypoints and separately
scoped maintenance operations. One `keyholder` role contains internal reusable
lifecycle tasks and defaults. No networking/monitoring/recovery repository split is
needed. Operational scripts, service definitions and documentation remain here.

Public core is `../keyholder`; public admin is `../keyholder-admin` in the optional
source workspace. Neither public repository depends on this private checkout.
Production consumes pinned core image digests and checksum-verified admin/infra
wheels. `releases/example.json` intentionally refuses use until real release pins
replace placeholders. Recovery saves the lock and artifacts and reconstructs the
package environment offline, rather than archiving installed virtual environments.

The private dispatcher invokes the installed core administrative API bridge; the old
injected worker remains an explicit legacy option. Core owns panel credentials and
account logic. Private bot/CLI adapters compose the public admin package.

Host admin tools require Python 3.10+; controller/core require 3.12+. The optional
developer workspace uses `uv sync --extra dev` and public source paths; tests live
under `tests`. Production never relies on source submodules or workspace paths.

Publishing, real release selection and production rollout are separate from this
local reorganization. Moving files does not remove earlier public-history exposure.
