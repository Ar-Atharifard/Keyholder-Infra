# Operator CLI

`keyholder` manages customers over SSH. Credentials stay on the server.
Use `keyholder help RESOURCE ACTION` for every command's arguments; `man keyholder`
is the offline reference. On the server, commands dispatch locally by default.

## Install

Install the public `keyholder-admin` wheel on workstations. Configure SSH with
`KEYHOLDER_ADMIN_CONFIG`, for example:

```json
{"host":"keyholder-server","remote_path":"/usr/local/lib/keyholder-admin/host.py"}
```

On the server, use Python 3.10+ and a reviewed release lock with full source commits,
core image digest, package versions and artifact SHA256 hashes. Install complete
packages with:

```sh
python -m scripts.admin.install_cli --manifest /secure/release.json --artifacts /secure/artifacts
```

The installer verifies all artifacts before modifying the environment, installs
complete admin/infra wheels offline, and creates compatibility launchers. It does
not restart services. Use the private `install-packages.yml` Ansible playbook for
host installation; no public repository is required on the server. Server CLI
launchers default to local dispatch. The management service uses the package venv.

The root-owned dispatcher reads mode-0600
`/usr/local/lib/keyholder-admin/host.json`, or `KEYHOLDER_HOST_CONFIG`. Its default
mode executes the installed `keyholder.admin_operations` module in the core
container, calling authenticated `/admin/operations`. It supports configurable
container/API paths, backup inventories and operational helper paths.

Upgrade core to 0.3.0 before switching the dispatcher. `legacy_worker: true` opts
into the preserved old source worker for older images. Record the matching worker
and dispatcher as part of the previous pinned release when planning rollback.
Panel credentials stay in core. See the repository README for release verification,
package-runtime prerequisites, recovery inventories and staged rollback.

## Daily use

```sh
keyholder user inbounds
keyholder user defaults
keyholder user create customer_001 --name 'Alice Example' --quota-gb 20 --days 30 --inbounds default
keyholder user attach existing_username
keyholder customer list --brief --search Alice
keyholder customer show customer_001
keyholder customer link customer_001 --save-link ./subscription.json
keyholder customer configs customer_001
keyholder customer config customer_001 CONFIG_ID --save-link ./profile.json
keyholder user usage customer_001
keyholder user update customer_001 --quota-gb 30 --days 30
keyholder user inbounds customer_001
keyholder system metrics
```

`user create` provisions a panel account; `user attach` reuses an existing account
and is idempotent. Omitted `--name` uses its username. Private names never rename
panel accounts. Phone and Telegram are nullable and unique when present; use
international `+digits` phone numbers. Update them with `customer update`, including
`--clear-phone` and `--clear-telegram`. Customer metadata stays out of subscriptions.

Links and individual URIs require a terminal or a new `--save-link FILE`; overwrites
and symlinks are refused. Configuration IDs describe exact published URIs and may
change when profiles change. List them again before selecting. Retrieving a link
never rotates it. After an uncertain mutation response, check state before retrying.

## Inbound selection

`user inbounds` lists available entries; adding a username shows that user's picker.
Choose comma-separated numbers, `all` or `default`, then review and confirm. Numbers
refer to the current catalog, not permanent IDs. Scripted changes use:

```sh
keyholder user inbounds customer_001 --select 1,3,5 --confirm
keyholder user defaults --select 1,3,5 --confirm
```

The picker replaces the whole selection, preserves credentials and rejects stale
catalogs. Advanced `--protocol PROTOCOL --tags TAG...` changes one protocol only.
`user create --inbounds` accepts the same choices and infers protocols; omitted means
`default`. `all` selects current enabled public hosts, not future additions.
Legacy `--protocols`/`--inbound-tags` remain supported; do not combine these forms.

Defaults are stored per backend and affect future CLI/bot users only. Before a saved
override, `KEYHOLDER_DEFAULT_INBOUND_TAGS` supplies them. Panel-created users retain
panel choices; no background process resets selections. Zero quota/days means
unlimited. Updating expiry calculates from now and does not reset traffic.

The picker previews generated profiles using subscription delivery rules, excluding
the usage row. Account exceptions require selecting that account. Dynamic templates
may have no preview. Totals require provider-authoritative mode; legacy policies can
further restrict output. A preview does not prove network connectivity.

## Other tools

- `keyholder help` lists all resources; detailed help and the manual cover flags.
- [Operations](../../docs/operations.md): releases, private panel, bots and monitoring.
- [Alert policy](../../docs/alerts.md): acknowledgement, silences, thresholds and repair.
- [Networking](../../docs/networking.md): delivery, personal MASQUE/DNSTT and experiments.
- [Domestic entry](../../docs/domestic-node.md): TLS renewal and tunnel recovery.
- [Recovery](../../docs/disaster-recovery.md): encrypted offsite backups and Ansible.

In the allowlisted management chat, use `/help`, `/directory`, `/inbounds USER`,
`/link USER`, `/configs USER` and `/config USER CONFIG_ID`. Explicit link commands
return secrets there; protect the chat and administrator account. `/cancel` abandons
a pending change. HTTP-source providers support customer/link operations, not panel
provisioning. Local disable/revoke stops delivery, not previously imported proxies;
enforce access in the panel. `upstream reconcile --confirm` is a legacy recovery
operation that can rotate links, not routine maintenance.

## Purchases, payments and referrals

The `purchase`, `payment`, `referral`, `gift`, `receipt`, `billing` and `storage`
resources use the same SSH transport and customer selectors. See
[ledger operations](../../docs/billing.md) for payment verification, partial
allocations, gift batches, image retention and recovery capacity. The bot provides
`/billinghelp`. Refresh the CLI with its installer and install the matching
`billing_bot.py` and `component_config.py` alongside `management_bot.py`.
[Operational helper deployment](../../docs/operations.md#lightweight-monitoring-and-bots)
describes installation and import validation.
