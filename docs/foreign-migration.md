# Replace only the foreign VPS

Use this after `restore-foreign --prepare` and a successful fresh khadmin/2222
login. The existing domestic node stays installed and running. Keep its addresses
and the subscription hostname unchanged. In inventory, the domestic `previous_*`
addresses equal its current addresses; the foreign `previous_*` identify the old
foreign host. If the new foreign host lacks IPv6, omit its `public_ipv6` but retain its old
`previous_ipv6`. Keep the domestic IPv6 setting if that host still uses it. Both public host keys must be independently verified.

The remaining operation includes downtime: the final capture/upload, download,
verification and restoration happen while the old panel is stopped. There is no
zero-downtime or live database replication claim. Use a maintenance window and keep
administrative changes frozen until acceptance. No commands below run remotely
unless you execute them.

## 1. Record rollback state and freeze the old foreign host

Run as root on the OLD foreign VPS. Stop manual account/billing changes as well.
Save active unit names before stopping them; do not reboot this host during handover.

```sh
systemctl list-units --type=service --type=timer --state=active --no-legend --plain 'keyholder-*' \
  | awk '{print $1}' > /root/keyholder-handover.units
systemctl stop 'keyholder-*.timer' keyholder-management-bot.service
systemctl stop keyholder-foreign-exit.service keyholder-forward-server.service \
  keyholder-frp-client.service keyholder-rathole-client.service
docker stop braavos-gateway marzban-marzban-1
```

Customer interruption begins here. Keep `keyholder-api-1` running for the backup's
storage coordination; do not use it for administration or allow other clients to
make writes. The domestic node is not restarted, preserving its in-memory accounting.

## 2. Capture the final snapshot

Still on OLD foreign:

```sh
systemctl start keyholder-recovery.service
systemctl show keyholder-recovery.service -p ActiveState -p Result
systemd-run --wait --pipe --collect \
  -p EnvironmentFile=/etc/keyholder/recovery.env \
  /usr/bin/restic snapshots --tag keyholder-recovery-v1 --latest 1 --json
```

Proceed only after a successful backup and a snapshot timestamp from this run.
Record the full 64-character `id`. If backup fails, stop here and restore old service
availability; do not use the preparatory snapshot as a final sync. Once successful:

```sh
docker stop keyholder-api-1
```

## 3. Restore the prepared foreign VPS

On your COMPUTER, from `keyholder-infra`, edit `.private/production/settings.yml`:

```yaml
recovery_snapshot: FULL_FINAL_SNAPSHOT_ID
deployment_old_foreign_stopped: true
deployment_old_domestic_stopped: false
deployment_cutover_approved: false
```

Then:

```sh
./deploy/restore-foreign --resume
```

A failure is not permission to rerun over partially restored databases. Inspect the
failed stage first. Bots and scheduled jobs remain disabled after this command.

## 4. Switch peers and accept the pair

Update only DNS/origin records that point to the OLD foreign addresses, using the
new foreign addresses. Keep domestic/subscription addresses unchanged. Preserve
existing Cloudflare proxy modes, hostname/path identities and certificates.
In `.private/production/settings.yml`, set `deployment_cutover_approved: true`, then:

```sh
./deploy/restore-foreign --cutover
```

This preserves original domestic peer files under
`/var/lib/keyholder-recovery/foreign-cutover-backup`, adds new source-restricted
firewall permissions alongside the old rules, maps peer addresses, updates the
observer's source restriction, validates/reloads HAProxy and reconnects only the
outbound REALITY backhaul. It does not restore or restart the domestic node, rotate
keys, reset its firewall or reinstall its software. Any failure stops later plays.

Cutover requires the complete operations runtime restored from pinned artifacts.
Legacy snapshots must first receive a verified package release. Building adjacent
source checkouts is an explicit compatibility override (`operations_force_install`),
not the normal production installation path.

The existing acceptance gates then check the observer, trusted TLS, public DNS,
profiles over each configured domestic address family and monitoring. Operational jobs activate only after those gates
pass; the first new encrypted backup is verified. Confirm a real client subscription,
proxy traffic, account/quota behavior, alert delivery and that backup's success before
ending the maintenance window. Keep old source rules and the stopped old VPS until
acceptance and a rollback retention period are complete.

## Rollback before ending the maintenance window

First stop the new foreign applications/connectors and any activated operational
jobs. Never restart the old controller while the new one can still control the node.
If domestic peer changes were applied, restore the saved originals (preserving owner,
group and mode) to their original absolute paths, validate/reload HAProxy, and restart
`keyholder-forward-client`. Keep the old firewall allowances and revert foreign
DNS/origin changes. On OLD foreign:

```sh
docker start keyholder-api-1 marzban-marzban-1 braavos-gateway
xargs -r systemctl start < /root/keyholder-handover.units
```

Check real traffic and accounting before reopening administrative writes. After new
customer/billing writes have been accepted, rollback needs explicit data reconciliation;
reverting DNS or blindly restoring old databases is not sufficient.

For a foreign-only replacement whose DNS/origin changes and handover are already
approved, set `deployment_cutover_approved: true` before `--resume`. The same run
then performs peer cutover, acceptance and backup verification. `--cutover` remains
available to retry acceptance without replaying restoration. Do not approve early
when external DNS/origin changes are still pending.
