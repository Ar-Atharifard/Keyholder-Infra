# One configured run per VPS

All commands run on your computer, from `keyholder-infra`. The target needs initial
SSH access and root or working privilege escalation. Python and sudo are installed
automatically. Supported targets: Ubuntu 22.04, Ubuntu 24.04 or Debian 13, amd64. The computer
needs Python 3.12+; launchers install the pinned Ansible controller in a local venv.

## 1. Create private configuration

```sh
./deploy/setup
```

Existing files are never overwritten. Edit:

| File | Contents |
| --- | --- |
| `.private/inventory.yml` | Both VPSes: initial SSH account/port, new/previous IPv4 and optional IPv6, independently verified PUBLIC SSH host keys, firewall rules |
| `.private/vm.yml` | The isolated VM's initial SSH details and verified PUBLIC SSH host key |
| `.private/deployment.yml` | Computer SSH private-key path, subscription hostname, snapshot ID, OS pins and handover declarations |
| `.private/secrets.yml` | Existing restic repository/password and backend credentials; optional become password |

Obtain each server's public host key from its independent console:

```sh
cat /etc/ssh/ssh_host_ed25519_key.pub
```

Paste that PUBLIC key into `bootstrap_ssh_host_key` for the corresponding host.
Your login PRIVATE key stays on your computer. No runtime fingerprint prompts or
unverified ssh-keyscan trust are used. Load a passphrase-protected login key into your
SSH agent before an unattended run.

The default secret example uses native B2: supply the existing bucket, repository
prefix, account/key ID, application key and repository password. Other restic
backends can supply their URL and environment entries instead. Credentials are
written privately on the foreign target; no repository is initialized.

Prefer encrypting `secrets.yml` using Ansible Vault. Set `ANSIBLE_VAULT_PASSWORD_FILE`
to your protected local password file, or use your existing Vault identity setup.
Unencrypted private files remain outside Git and mode 0600. A missing Vault secret
fails before connecting; launchers do not request a password interactively.

Old `.private/replacement.yml` and old inventory schemas are no longer consumed.
Existing files are preserved: migrate their values to the new examples. No secret
or production configuration is migrated implicitly.

## 2. Isolated VM test

Use a disposable, isolated VM with enough disk for data and saved images. Prefer
synthetic customer data; real restored data contains real credentials. Prevent the
VM from reaching production peers while allowing required package/backup access.

Edit `vm.yml`, the computer key path and repository secrets. Set:

```yaml
deployment_empty_hosts_confirmed: true
```

For this VM only, `recovery_snapshot: latest` is allowed, or select a full snapshot ID.
Other production declarations can remain false. Then:

```sh
./deploy/rehearse
```

The run provisions prerequisites, downloads/verifies/restores the backup, binds
services to loopback, disables restored panel nodes, validates, reboots and validates
again. No production DNS, bot or timer activation occurs. Reports are under
`.private/recovery-reports/`.

Check a completed rehearsal without another restore/reboot:

```sh
./deploy/rehearse --check
```

`--finish` resumes validation after a completed restoration. Neither option repairs a
partially restored filesystem automatically. Inspect failures before retrying.

## 3. Real foreign VPS

Fill `inventory.yml` with both replacement hosts and matching old addresses. Use
assigned, usable IPv4. Set `public_ipv6` only for hosts with usable IPv6; omit it for IPv4-only. Keep the old `previous_ipv6` if migrating away from IPv6. Check provider firewalls permit the reviewed ports,
including final key-only SSH on 2222. Keep independent consoles available.

Freeze customer changes, capture the intended final backup, stop the old foreign
writers/bots and record rollback details. Pin its full snapshot ID in `deployment.yml`.
Set these declarations to true only after the corresponding action is complete:

```yaml
deployment_empty_hosts_confirmed: true
deployment_console_access_confirmed: true
deployment_policy_reviewed: true
deployment_old_foreign_stopped: true
```

For a planned migration, prepare the new empty foreign host while the old host is
still serving users. Set the empty-host, console and policy declarations truthfully;
leave `deployment_old_foreign_stopped: false`. Preparation does not require a final snapshot ID and restores no data:

```sh
./deploy/restore-foreign --prepare
```

This performs only prerequisite, SSH/firewall and Docker setup. It starts no
applications and does not change the domestic host or DNS. After successful
preparation, SSH is `khadmin` on port 2222. At the later handover, freeze writes,
pin the final snapshot, stop old writers and set `deployment_old_foreign_stopped:
true`. Continue with:

```sh
./deploy/restore-foreign --resume
```

Resume requires the preparation marker and skips the completed SSH transition.
It still downloads and verifies the final backup, so preparation does not eliminate
restore time or promise zero downtime. If preparation fails, inspect its checkpoint;
do not use resume to skip an incomplete SSH/firewall transition.

The domestic restore below is for a replacement domestic host. Do not run it on
an existing domestic VPS during a foreign-only migration; peer updates and final
operational acceptance must be handled separately.

Inspect tasks without connecting if desired:

```sh
./deploy/restore-foreign --list-tasks
```

Deploy the foreign VPS with one run:

```sh
./deploy/restore-foreign
```

It configures private repository access from files and restores/activates the
foreign applications. Bots and scheduled jobs remain off until the pair is accepted.

For a foreign-only migration, keep the existing domestic VPS running and follow
[foreign migration](../../docs/foreign-migration.md). An approved `--resume` run
can perform cutover and final acceptance automatically; `--cutover` retries that
phase without restoring databases again.

## 4. Real domestic VPS

Stop the old domestic node identity. Arrange the intended DNS records for the new
pair before this run: unchanged subscription A/AAAA to the new domestic addresses,
and existing foreign origin/CDN records to the new foreign addresses. This run does
not edit Cloudflare. Plan for the resulting transition window; there is no mid-run
pause for manual DNS changes.

Declare the completed handover and approved activation:

```yaml
deployment_old_domestic_stopped: true
deployment_cutover_approved: true
```

If switching the domestic host's Python version, first supply a matching captured
binary wheelhouse or a separately provisioned compatible `domestic_node_python`.
The installer stays offline and refuses missing/incompatible binary dependencies.

Deploy the domestic VPS with one run:

```sh
./deploy/restore-domestic
```

This also reads the foreign observer key and performs final acceptance on the foreign
VPS. TLS, profiles over configured address families, DNS and monitoring must pass before jobs are enabled
and the first backup is verified. The command does not stop old machines for you.

Final access is `khadmin` on SSH port 2222. Confirm real client traffic, quota/account
behavior, alert delivery and the first successful offsite backup. Keep old machines
stopped but available for a deliberately planned rollback. Do not run both identities.

## Scope and failure behavior

Restores are fresh-target operations. Existing databases, services and staged files cause refusal rather than silent overwrite.
Interrupted downloads resume only with the same recorded snapshot ID; unmanaged
partial downloads and symlinks are refused. Completed downloads are reverified. They are not a
convergence/update command for a running service. Each entrypoint targets its one
configured VPS; do not use `--limit` to skip the companion-host acceptance plays. Normal runs contain no interactive
configuration; handover declarations are operator assertions, not proof that another
machine is stopped.

One local VM tests foreign-stack restoration. Full paired acceptance needs two
suitably routed machines, each configured address family and separate test DNS/certificates/
identities. Do not use production cutover settings in an ordinary NAT lab.
