# Deploy from configuration

Normal deployment has two entrypoints, one Ansible run per VPS:

```sh
./deploy/restore-foreign
./deploy/restore-domestic
```

An isolated foreign-stack VM test has its own safe entrypoint:

```sh
./deploy/rehearse
```

All inputs come from files. Runs do not prompt for B2 credentials, require a second
terminal, or ask for STOPPED/CUTOVER confirmations. They do not run `configure-b2`.
Explicit handover settings are validated before connecting; normal host-key checking
uses public keys you verified through the provider/VM console. Secrets support
standard Ansible Vault. Passwords never belong in command arguments.

Start with [QUICKSTART.md](QUICKSTART.md), then [CONFIGURATION.md](CONFIGURATION.md).
These are existing-service recovery workflows, not an initial VPN stack installer.
For replacement of only the foreign VPS, follow [foreign migration](../../docs/foreign-migration.md).
Completion requires a fresh verified offsite backup, not merely a queued backup job.

## Files and responsibilities

- `playbooks/foreign.yml`: bootstrap, host security, repository access, restore, activation.
- `playbooks/domestic.yml`: foreign observer lookup, domestic restore, pair acceptance and job handover.
  Its separate plays represent actual host boundaries; they still execute in one run.
- `playbooks/rehearsal.yml`: restore/validate an isolated VM, keeping production jobs disabled.
- `roles/keyholder/tasks/stages/`: internal reusable lifecycle stages, not additional operator commands.
- `roles/keyholder/tasks/`: shared platform, Python bootstrap, secrets validation, volume restore and job gates.
- `roles/keyholder/defaults/` and `roles/keyholder/vars/`: low-precedence defaults and platform profiles.
- `config/`: example inventory, deployment and secrets files.

Backup, package installation, component settings, volume repair and the optional
restart scheduler remain separate maintenance playbooks because they have different
scope and safety requirements. They are not steps of normal VPS deployment.
One cohesive role provides reuse and native variable precedence; no role framework or custom inventory generator is required.

## Native Ansible usage

The launchers only prepare the pinned controller venv, select an inventory and invoke
Ansible. If the pinned Ansible controller is already on your PATH, the equivalent commands from repo root are:

```sh
ansible-playbook deploy/ansible/playbooks/foreign.yml
ansible-playbook deploy/ansible/playbooks/domestic.yml
ansible-playbook -i .private/rehearsal/inventory.yml deploy/ansible/playbooks/rehearsal.yml
```

Root `ansible.cfg` provides the default inventory and strict host-key checking.
No deployment command stops existing production machines or updates Cloudflare DNS.
Those prerequisites must be completed and declared in configuration before the run.
A production restore uses a full pinned snapshot ID, never an implicit latest backup.

A full paired recovery still needs the operator's two-host rehearsal; syntax and
unit checks do not establish public reachability, recovery timing or rollback success.

Each selected environment has three operator files: `inventory.yml`, `settings.yml`
and `secrets.yml`. Production, rehearsal and lab use separate `.private/`
subdirectories. Settings and credentials never fall back to another environment.
Use `deploy/setup lab` and `deploy/lab` for native bootstrap testing.
