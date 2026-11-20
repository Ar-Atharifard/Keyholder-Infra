# Deploy Keyholder

Run the `./deploy/…` commands from `keyholder-infra` on your computer. You need
Python 3.12+ locally and SSH access with root or working privilege escalation on
each new VPS. The supported VPS platforms are Ubuntu 22.04, Ubuntu 24.04 and
Debian 13 on amd64. Ansible installs Python and sudo on the VPS as needed.

This flow restores an existing Keyholder deployment from backup. Pick the path
that matches your operation:

- **Both VPSs:** follow the steps below, foreign first and domestic second.
- **Foreign VPS only:** keep the domestic VPS running and use the
  [foreign-only runbook](../../docs/foreign-migration.md).
- **Disposable VM:** follow [Rehearse on a VM](#rehearse-on-a-vm).

## 1. Set up the files

```sh
./deploy/setup
```

Edit the three files in `.private/production/`. Setup preserves existing files.

| File | What to enter |
| --- | --- |
| `inventory.yml` | Both replacement hosts, their old and new addresses, SSH login, and each server's verified public host key. Leave `public_ipv6` out for IPv4-only. Keep `previous_ipv6` if the old host had IPv6. |
| `settings.yml` | Subscription hostname, the path to your computer's SSH private key, the final snapshot ID, and the handover flags. OS pins are optional. |
| `secrets.yml` | Credentials for the existing backup repository. For the B2 example, enter the bucket, repository prefix, key ID, application key and restic repository password. |

Get the server's public host key from its provider console and paste the full
line into `bootstrap_ssh_host_key` for that server:

```sh
cat /etc/ssh/ssh_host_ed25519_key.pub
```

The login private key stays on your computer. Load it into your SSH agent first
if it has a passphrase. Keep `secrets.yml` private or use Ansible Vault. See
[configuration](CONFIGURATION.md) for field details and Vault setup.

## 2. Restore the foreign VPS

1. Confirm this is the intended empty VPS. Verify provider console access and
   review the firewall rules, including SSH port **2222** for final access.
2. Freeze customer and admin writes. Follow the
   [old foreign VPS handover steps](../../docs/foreign-migration.md#1-record-rollback-state-and-freeze-the-old-foreign-host)
   to stop writers, capture and verify the final backup, then stop the old API.
   Keep the old VPS available for rollback. See the
   [recovery runbook](../../docs/disaster-recovery.md#production-acceptance-and-rollback)
   for the rollback procedure.
3. Put the full 64-character snapshot ID in `recovery_snapshot` in `settings.yml`.
   Set each of these flags to `true` once its corresponding check or action is
   complete: `deployment_empty_hosts_confirmed`, `deployment_console_access_confirmed`,
   `deployment_policy_reviewed`, `deployment_old_foreign_stopped`.

```sh
./deploy/restore-foreign
```

The run prepares the host and restores the applications. Confirm a fresh SSH
login as **`khadmin` on port `2222`**. The management bot and scheduled jobs
activate after the pair passes acceptance.

For a planned handover, you can run `./deploy/restore-foreign --prepare` before
stopping the old foreign server. Set the first three flags and leave
`deployment_old_foreign_stopped` false. After successful preparation and a fresh
SSH login on port 2222, finish steps 2 and 3 above and run
`./deploy/restore-foreign --resume` in place of the plain restore command.

## 3. Restore the domestic VPS

1. Confirm the replacement is empty and review console access and firewall rules.
   Stop the old domestic node identity. Point the existing subscription DNS records
   at the new domestic VPS and the foreign origin records at the new foreign VPS.
   Update these in your DNS provider before running Ansible.
2. Set `deployment_old_domestic_stopped` and `deployment_cutover_approved` to `true`
   once the handover and DNS changes are complete. If the domestic Python version
   is changing, check [node runtime compatibility](../../docs/domestic-node.md#restore-a-replacement-entry)
   before starting the run.

```sh
./deploy/restore-domestic
```

Confirm a fresh `khadmin` SSH login on port 2222. From a real client, open an
existing subscription and test the expected traffic paths. Check quota behavior,
management alerts and the first verified offsite backup before ending the
maintenance window.

If a restore stops, read the failed task before retrying. A restore expects a fresh
target and will refuse to overwrite existing data. Keep the snapshot ID unchanged
when retrying an interrupted download. Use the full inventory for every run.

## Rehearse on a VM

```sh
./deploy/setup rehearsal
```

Fill the same three files under `.private/rehearsal/` for one disposable VM.
Use an isolated test backup and keep the VM away from production peers. Set
`deployment_empty_hosts_confirmed: true` and use `recovery_snapshot: latest`
or a full snapshot ID. Then run:

```sh
./deploy/rehearse
```

The run restores the foreign stack on loopback, verifies it, reboots the VM and
verifies again. Reports are under `.private/recovery-reports/`. To recheck an
already completed rehearsal, run `./deploy/rehearse --check`. If the restore
completed but the verification phase was interrupted, use `./deploy/rehearse --finish`.

For a two-VM development lab, use `./deploy/setup lab`, fill `.private/lab/`,
and run `./deploy/lab`. See the [lab checks](../../docs/development.md#debian-lab-recovery-exercise)
for the optional recovery and tunnel exercises.
