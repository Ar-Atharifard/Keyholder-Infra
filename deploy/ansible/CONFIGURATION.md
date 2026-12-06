# Native Ansible configuration

Every environment has the same native Ansible files:

```text
.private/production/   inventory.yml  settings.yml  secrets.yml
.private/rehearsal/    inventory.yml  settings.yml  secrets.yml
.private/lab/          inventory.yml  settings.yml  secrets.yml
```

`inventory.yml` owns hosts, SSH access, addresses and verified public host keys.
`settings.yml` contains necessary operator choices; omitted values use role defaults.
`secrets.yml` contains only that environment's credentials and may use Ansible Vault.
Known-host records and generated SSH configuration stay in the same environment
folder; they are managed state, not additional operator inputs.

Run `deploy/setup production`, `deploy/setup rehearsal` or `deploy/setup lab` to
create only the selected environment. Existing files are never replaced. Directories
are mode 0700 and files 0600. Setup does not contact targets or copy credentials
between environments.

Launchers load settings and secrets beside their selected inventory. A custom
inventory also needs its own adjacent settings/secrets; no production fallback is
used. Explicit `deployment_config`/`deployment_secrets` overrides remain available
for controlled CI fixtures. Native Ansible variable precedence applies; no custom
configuration language is used.

Initial targets need SSH and root or existing privilege escalation. `raw` installs
Python/sudo before gathering facts. No manual Python installation, PPA, global pip,
or `configure-b2` command is needed. Bootstrap checks OS pins and existing-service
markers before changing packages. It cannot create initial SSH/root access remotely.
A lower-level inventory can select `ansible_become_method: su` when sudo is missing
but root credentials are available; supply the become password through Vault.

Docker bootstrap pins the SHA256 of the official Debian and Ubuntu repository
signing key. A matching installed key is reused. If Docker rotates the key,
review the upstream key and update the pin before bootstrapping fresh hosts.

Controller: Python 3.12+ and pinned ansible-core. Launchers create its local venv;
`KEYHOLDER_CONTROLLER_PYTHON` selects the interpreter during initial setup. Host admin
packages use native Python 3.10+. Core keeps Python 3.12+ inside its pinned container.

| Variable | Default / purpose |
| --- | --- |
| `keyholder_expected_distribution`, `keyholder_expected_version` | Optional Ubuntu / `'22.04'` or `'24.04'` or Debian / `'13'` fact pins |
| `deployment_ssh_private_key_file` | Computer's SSH login private key; never copied to the target |
| `deployment_ssh_public_key_file` | Matching `.pub`, installed for khadmin |
| `bootstrap_ssh_host_key` | Per-host independently verified PUBLIC server key |
| `keyholder_apt_cache_valid_time` | 3600 seconds |
| `keyholder_bootstrap_packages` | ca-certificates, python3, python3-venv, restic, curl |
| `keyholder_weekly_root_trim` | Off by default. Set to `true` on a replacement host in inventory to use weekly TRIM on discard-capable ext4 storage. |
| `keyholder_package_python`, `keyholder_package_python_packages` | `/usr/bin/python3`; python3 and python3-venv |
| `keyholder_docker_channel`, `keyholder_docker_packages` | stable; Docker CE/containerd/Compose packages; apt `name=version` pins are supported |
| `domestic_node_python` | `/usr/bin/python3`; must match captured node binary wheels |
| `domestic_prerequisite_packages` | python3-venv, haproxy, ca-certificates, curl |
| `recovery_project_order` | keyholder-database (if captured), marzban, keyholder, braavos-gateway |
| `recovery_rootfs_paths` | Narrow application restore allowlist; include `etc/keyholder` and `opt/keyholder/releases` for package recovery |
| `recovery_snapshot` | Full 64-character snapshot ID for production; `latest` allowed only for rehearsal |
| `recovery_repository`, `recovery_repository_password`, `recovery_repository_environment` | Existing repository and backend credentials; secrets file only |
| `deployment_known_hosts_file` | Private controller known_hosts, populated only from configured verified public keys |

Weekly root TRIM uses the distribution's `fstrim.timer`. Bootstrap enables the
timer for future boots and backs up `/etc/fstab` when replacing continuous
`discard` with `nodiscard`. The mount change takes effect at the next boot.
Bootstrap leaves the active mount and timer state alone. After boot, check
`findmnt -no OPTIONS /` and `systemctl list-timers fstrim.timer`.

On the foreign target, set `keyholder_journal_max_use: 512M` to cap the
persistent journal. Set `keyholder_remove_duplicate_syslog: true` only after
confirming that local consumers, including intrusion detection, can use the
journal or dedicated log files. It removes the distribution's catch-all
`/var/log/syslog` rule and keeps its separate auth and kernel rules.

Recovery restores CPU and I/O collectors, the forward Xray and FRP memory
limits on both hosts, and the foreign bot and backup limits from captured units.
It also preserves captured Xray configuration and binaries and active Marzban
Compose overlays. Keep the snapshot current and update the operations release
pin when the monitor changes. Bootstrap configures key-only SSH on port 2222
with X11 forwarding disabled.

## Secrets and noninteractive runs

Use standard Ansible Vault for `secrets.yml` and an existing vault identity or
`ANSIBLE_VAULT_PASSWORD_FILE`. No vault-password prompt is added by the launcher.
Missing decryption credentials fail before contacting targets. For initial root or
passwordless sudo, no become password is needed; otherwise supply it through Vault.
Encrypted/private files and vault passwords stay outside Git. Secret installation
and validation use `no_log` and target mode 0600. No secret goes in process arguments.

Repository access is configured directly using standard restic environment variables
and a password file. The repository must already exist. No backend setup helper or
repository initialization occurs during restoration. Native B2 and S3-compatible
storage both work through their explicit repository URL and environment settings.

## Safety and external boundaries

Set the empty-host/console/policy declarations only after reviewing the actual
machines. Stop old writers/node identities and declare that state before production
runs. These settings are operator assertions, not remote proof. DNS is managed
externally and must match the replacement pair for final acceptance. There is no
mid-run DNS or handover prompt, and no silent shutdown of another server.

The paired stack retains khadmin/2222 and existing tunnel-layout contracts. Arbitrary
port changes require matching restored network configuration and firewall policy;
those coupled constants are deliberately not independent toggles.

Package recovery captures a verified release lock and complete wheels, never a
nonportable venv. After bundle verification, it reconstructs the environment offline
with SHA256 enforcement before importing recovered package code. Legacy snapshots
without a lock retain their legacy CLI restoration path. Missing/corrupt artifacts
fail; no package-index fallback is used.

Ubuntu 24.04's native Python 3.12 and Debian 13's Python 3.13 cannot automatically
use captured Python 3.10 binary wheels for the domestic node. Supply a matching wheelhouse or provision/select
a compatible interpreter. Dependencies are installed binary-only and offline, before
node activation. Validate routing, quota behavior, backup recovery and rollback in
your VM test; a passing syntax check is not proof of live production readiness.

## Optional IPv6

`ansible_host` and `previous_ipv4` are required IPv4 addresses. `public_ipv6` is
optional per host: omit it, use `''` or YAML null for IPv4-only; set an assigned
IPv6 address for dual-stack. Hosts can use different modes. Keep `previous_ipv6`
when the old host had IPv6, even when removing it on the replacement.

Both hosts with IPv6 use IPv6 for the REALITY backhaul. Otherwise it uses IPv4,
with a matching domestic source allowance. Source pins that cannot reach the new
peer family are removed; unrelated pins and all keys/identities are preserved.
Restored old IPv6 endpoints fall back to the corresponding replacement IPv4.
Wildcard Xray, Nginx and HAProxy listeners follow the selected local mode. Unknown
explicit IPv6 listener bindings require review rather than being widened silently.
Existing panel account/profile identities are retained; address changes are not
newly generated subscription URLs or accounts.

Public profile and DNS acceptance checks use only configured domestic families.
A domestic host that retains IPv6 has its IPv6 listener checked locally. External
profile probes use families available on both hosts. With an IPv4-only foreign
host, the report explicitly states that external domestic IPv6 reachability still
needs an IPv6-capable client; it does not claim that unperformed check passed. Remove stale AAAA records for any host switched to IPv4-only;
Ansible never edits DNS. Enabling IPv6 requires actually assigned/routed addresses,
not just adding an arbitrary value to inventory. Keep IPv6 firewall filtering and
loopback support enabled; no global kernel IPv6 disable is performed.

IPv4-only restoration also removes unreachable public IPv6 DNS resolvers and uses
`UseIPv4` for DNS answers and direct exit destination selection. It refuses a DNS
list that has no IPv4-capable resolver instead of silently choosing a new provider.
Selecting dual-stack permits A/AAAA answers and direct IPv4/IPv6 destinations again
(`UseIP`). DNS transport itself can remain IPv4; that does not prevent IPv6 answers
or IPv6 destination traffic on a host with working IPv6.

Paired operations install fail2ban with the systemd SSH backend and the managed
administration port. Set `keyholder_fail2ban_enabled: false` only when replacing
that protection with a separately managed policy; align the required-unit monitor
list with that policy. The default remains enabled.

Restored certificate renewal timers require the existing ACME settings, token and
lego binary. Missing renewal credentials fail activation rather than leaving an
enabled timer that silently skips renewal. Paired backups capture the existing
renewal account and the restricted domestic observer identity.
