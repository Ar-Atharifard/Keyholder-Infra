# Alert policy

Checks run every two minutes. Notifications never change customer access.
`keyholder monitor status` or bot `/monitor` shows incidents; `/metrics` shows
resources. [Installation and bots](operations.md).

Gate tests the domestic profiles through its loopback listener and sends a
Gemini prompt through one profile. Braavos reads timestamped results over the
restricted observer connection. Stale reports indicate lost visibility.
Check public DNS and ISP access separately.

After rotating `kh_monitor` or changing its profiles, refresh the private
profile file using the export and credential tasks in
`deploy/ansible/roles/keyholder/tasks/gate-checks.yml`. The next run picks it up.

## What reaches Telegram

| Alert | When it sends | First check |
|---|---|---|
| Quota or expiry | 80% and 95% used, or 7, 3 and 1 days left by default | Check `/usage USER` and confirm any renewal |
| Account exhausted, expired or inactive | On confirmed Marzban account state | Check quota, expiry and status in Marzban |
| Unusual traffic | Persists for 2 minutes after exceeding the configured usage thresholds | Check `/usage USER` for the busiest node |
| CPU, RAM, swap, disk, inode or connection tracking pressure | The same incident persists for 4 minutes | Follow the command in the alert on the affected host |
| Critical local disk, inode or connection tracking | Immediately at the critical threshold | Check available capacity and the likely source |
| Gemini prompt delivery | Two consecutive scheduled checks fail, each with a retry. Checks run about 5 minutes apart | Try a prompt on the domestic profile and inspect the active exit's canary log |
| Customer profile delivery | The same profile fails two consecutive authenticated traffic runs, about 2 minutes apart | Test a named profile from an affected ISP and inspect its backhaul |
| Domestic entry or all foreign backhauls down | The same observed failure persists across monitor runs for at least 2 minutes | Check the entry guard, node and backhaul |

Traffic defaults require 1 GiB growth, 20 GiB/hour and 3× the seven-day
hourly baseline when available. Thresholds come from the private monitor config.

Inconclusive or overdue probes, Psiphon standby health, and missing telemetry
stay visible in `/monitor` without Telegram notifications. A missing or
inconclusive report also holds back a recovery notice for an existing delivery
incident. Checks, metrics, heartbeat behavior and automatic repairs continue
as configured.

Telegram sends one notice per incident or threshold escalation and one recovery
for delivered incidents. Exhaustion and expiry combine into one account notice
with at most daily reminders for 72 hours. Alerts include an incident key and
a short action. Delivery failures retry on the next run.

## Control notifications

Copy the exact incident key. These examples use synthetic `user:12:quota`.

| Intent | Bot | CLI (`keyholder monitor …`) |
|---|---|---|
| Rules/controls | `/alertcontrols` | `controls` |
| Acknowledge | `/ack user:12:quota` | `ack user:12:quota` |
| Undo | `/unack user:12:quota` | `unack user:12:quota` |
| Silence two hours | `/silence user:12:quota hours=2` | `silence user:12:quota --hours 2` |
| Unsilence | `/unsilence user:12:quota` | `unsilence user:12:quota` |
| Disable quota notices | `/rule_disable user.quota` + confirmation | `rule-disable user.quota --confirm` |
| Re-enable | `/rule_enable user.quota` | `rule-enable user.quota` |

Acknowledgement ends at recovery/escalation. Silence applies across occurrences
and severity for the chosen key, up to 168 hours (default 24). Rule disable persists.
Removing suppression does not force duplicates of delivered warnings. Suppression
never hides checks/metrics/incidents or changes heartbeat health. Recovery notices
are suppressed while silenced/disabled, but acknowledgements allow recovery notices.
Controls persist privately and serialize with monitor state writes.

## Resolve the cause

Optional authenticated checks (`scripts/proxy_probe.py`, systemd service/timer)
download the internal `kh_monitor` account's current Marzban profiles and test real
HTTPS through each one every two minutes. Keep this account private, active and
enabled for the intended inbounds; it needs no Keyholder customer record. Production
uses a 2 GiB monthly allowance with no expiry. Probe traffic counts against it.
Set `proxy_status_file` to `/var/lib/keyholder-monitor/proxy.json` to include profile delivery alerts.
Two failed runs produce a critical `service.proxy` incident listing affected
profiles. A missing or overdue report also appears in status. These checks cover server/Cloudflare delivery from
the VPS, not reachability from every customer's ISP. No browsing history is stored.
Domestic deployments can add `--domestic-prefix 'IR | '` to the probe service.
Matching profiles also test filtered foreign destinations and Iranian destinations;
this catches poisoned DNS/split-routing failures that a simple example.com test misses.

There is no false “mark solved” command. Repair, then `/runmonitor` or
`keyholder monitor run` to inspect; the timer delivers pending recovery.

| Rule | Repair |
|---|---|
| `user.quota`, `user.account`, `user.expiry` | Renew quota/time upstream or `/update USER quota=GB days=N`; reset usage only deliberately with confirmation |
| `user.status` | Inspect upstream state; Keyholder `/enable` changes delivery only |
| `user.traffic` | Inspect `/usage USER`, ownership and plan before acting |
| `host.memory`, `host.swap`, `host.cpu` | Inspect processes/workload and capacity |
| `host.disk`, `host.inode` | Remove verified obsolete files; preserve live data/recovery material |
| `service.*` | Inspect component logs, health, TLS and routing; avoid blanket restarts |
| `service.proxy` | Inspect the probe journal, monitoring account, container DNS, Xray and gateway; retry `systemctl start keyholder-proxy-probe.service` |
| `service.remote` | Inspect domestic SSH, node, reverse tunnel, guard heartbeat and available resources |
| `service.tls` | Run `keyholder tls status`; inspect renewal before retrying `keyholder tls issue`. Certificate warning at 14 days, critical at 2 days or unreadable certificate |
| `backup.age` | Complete a successful local `/backup` and repair its schedule |
| `backup.offsite` | Repair credentials/connectivity and complete encrypted upload; local backup is insufficient |
| `marzban.usage`, `marzban.users` | Inspect DB permissions/health and inventory; do not delete users to hide an alert |

`host.conntrack` detects Linux connection-tracking pressure: warning at 75% of the
configured limit, critical at 90%. Inspect the count, maximum and kernel table-full
messages before changing capacity. Never flush connection tracking as a capacity fix.

## Automatic recovery

Gate reports HTTPS reachability every minute. Braavos combines these results
with real subscription downloads. The preferred order is Cloudflare, Gate,
then the direct origin. Gate forwards TLS to the origin, so a valid origin
download and Gate's expected response to an invalid token can confirm Gate
when inbound access from abroad fails.

The controller needs three consecutive samples to leave a failing route.
Returning from a working fallback takes eight good samples and at least
15 minutes since the last change. DNS caches can delay convergence.
With no verified alternative it holds the current record.

T2 and T3 reconnect only after all three profiles on that tunnel fail twice
and HAProxy reports it down. Restarts are spaced by at least three minutes
and ten minutes per link. T1 retains its separate listener guard.
Check the decisions with `journalctl -u keyholder-subscription-failover`.
