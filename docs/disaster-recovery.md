# Backup and recovery

For operator steps use [QUICKSTART](../deploy/ansible/QUICKSTART.md). For native
inventory, Vault, platform support and safety inputs use
[CONFIGURATION](../deploy/ansible/CONFIGURATION.md).

Normal recovery uses one configured run for the foreign VPS and one for the domestic
VPS. No interactive B2 setup or additional credential command is required. The run
installs repository environment/password files privately from `secrets.yml`. It never
initializes a repository. Production requires an explicit full snapshot ID; an
isolated rehearsal can use latest. Preserve the repository's existing password.

## What must be recoverable

Capture the application SQLite data (including consistent WAL state), panel database, encryption
keys, available receipt objects, panel data/credentials, network identities,
configuration, service definitions, exact container images, domestic archive, and
verified release manifests/artifacts. Runtime credentials and archives stay outside
Git. Keep repository credentials recoverable independently of the server being lost.

For SSH backhauls, Gate stages fresh keys under `etc/kh-*/id` in the private
restore directory. Before enabling links, verify the foreign host key independently,
review peer addresses and authorize each new `id.pub` for its restricted account.
Install the reviewed units and credentials on the replacement host. Revoke old
keys once traffic and panel checks pass. Older archives may lack these units.

Application URLs, token hashes, account mappings, quota state and tunnel identities
must be restored, not regenerated. Captures are not distributed transactions: freeze
changes for the final planned-migration backup and honor storage/recovery locks.

Package recovery saves `/etc/keyholder/release-lock.json` and regular wheel artifacts
under `/opt/keyholder/releases`. It does not capture the venv. On replacement, the
bundle and artifact hashes are verified before complete packages are installed
offline and launchers regenerated. Corrupt or missing artifacts cause refusal.
Legacy snapshots without a lock retain their legacy CLI restoration behavior.

## VM acceptance

`deploy/rehearse` uses `.private/rehearsal/inventory.yml` plus its own adjacent settings and secrets files.
It forces rehearsal mode, restores the foreign stack on VM loopback, disables
restored panel nodes, leaves production bots/jobs off, verifies identities and
subscriptions, reboots and verifies again. Reports are in `.private/recovery-reports`.
`--check` revalidates a completed rehearsal; `--finish` resumes validation only after
restoration has completed. Partial restorations are not silently overwritten.

A single VM does not prove paired public routing. Full paired testing needs separate
lab DNS/certificates/identities, two reachable hosts and both IP families. Native Debian
node dependencies need matching binary wheels or a compatible explicitly provisioned
interpreter. Measure recovery time and validate rollback; neither has been established
by local unit/syntax checks alone.

## Production acceptance and rollback

Before running, freeze writes, complete the final backup, stop old writers and node
identities, record rollback artifacts, and declare the completed handover in config.
Keep independent consoles available. Configure intended DNS externally before the
domestic acceptance run. Failed TLS/DNS/profile/observer checks prevent job activation.
Handover flags are operator assertions rather than proof that old hosts are stopped.

Paired acceptance requires the subscription hostname's correct domestic IPv4 record.
AAAA is optional; every published A or AAAA address must belong to the configured
domestic host. A host having IPv6 does not require publishing an AAAA record.
External profile tests use address families available on both hosts.

The paired scheduled probe tests all `IR | ` profiles, including the T1/T2/T3
transport and routing checks used during acceptance. Other optional profiles are
outside this probe's scope. Existing origin, container and API monitoring continues.
Paired backups include the observer identity, operational units, pinned packages
and existing certificate renewal account. Keep these encrypted offsite.

The foreign bundle restores Marzban's Xray configuration, including the TCP
backhaul selection and Google routing priority delivered to the domestic node.
For Psiphon, capture the exit and hostname-helper configs, their units, and the
installed binaries. Recovery starts the captured primary and standby. Pair
acceptance checks Google HTTPS through the helper and reports a failure
without holding ordinary traffic or recovery jobs. Psiphon establishes fresh
sessions on the replacement. Confirm an actual Gemini prompt after cutover,
since an HTTP 204 does not verify Gemini availability.

When the panel uses the optional node-scope Compose override, capture it and
its three read-only inputs under `/opt/marzban/node-scope/`. The override must
be restored with the pinned Marzban image. Revalidate the patch against the
next image before upgrading. The scope follows the restored node database ID.

Accept real subscription URLs, client traffic, IPv4/IPv6, account/quota behavior,
alert delivery and a successful new offsite backup. Keep prior hosts/artifacts until
acceptance. Rollback must preserve single-writer and single-node-identity operation;
reverting DNS alone is not a complete rollback. Never restore old rotated tokens or
recreate encryption keys as a shortcut.

## Ongoing backup operation

Existing recovery/monitoring services retain their normal capture, verification,
capacity reservation, retention and encrypted-upload behavior. Check scheduled backup
success and periodically rehearse restoration. Same-disk administrative snapshots are
rollback aids, not disaster recovery. Receipt retention and recovery must coordinate
through application storage reservations; financial rows are not erased by capacity
cleanup. Do not put backup archives or passwords in this private Git repository.

Download retries reuse only files belonging to the recorded full snapshot ID and
repeat restic and bundle verification under an exclusive lock. Rehearsal `latest`
is resolved to a full ID before transfer; if latest changes, use the recorded ID
to resume. This does not permit replaying restoration over existing databases.

Operational acceptance checks all required private configuration and service files
before enabling jobs. It then checks active services/timers and runs fresh host
monitoring without notifications after the first verified backup. Infrastructure
alerts block completion; customer quota/expiry warnings remain visible without
being mistaken for deployment failures.

## MariaDB panels

A MariaDB-backed Marzban panel is captured
with `mysql: {databases/marzban.sql: /etc/keyholder/panel-database.json}` instead of
the panel's SQLite entry. Include the database Compose project, private environment,
client defaults file and settings JSON in the normal inventory. Never copy a live
MariaDB data directory. The JSON selects the database/container/client defaults path;
passwords stay in the root-only defaults file.

Native dumps use a consistent InnoDB transaction. Recovery verifies the dump and
starts the captured database image before importing into an empty schema, then starts
Marzban. Existing SQLite bundles remain supported. Verification restores a temporary
reference schema to check credentials and plans, then drops that reference schema.
For a planned engine migration, freeze writers, retain the original database and
environment, compare every transferred row and foreign key, and test account writes,
subscriptions and proxy traffic before resuming management. Never revert to an old
database after accepting new administrative writes without reconciling those writes.

### Keyholder on PostgreSQL

Use `deploy/postgres/compose.yml` as a third Keyholder Compose file after
`deploy/compose.host.yml`. Select a reviewed, digest-pinned official PostgreSQL
18 image in the project's private `.env`. The service listens on foreign host
loopback TCP 15432 and authenticates the API with a dedicated application role.
Place `deploy/postgres/init-role.sh` at `/srv/keyholder/postgres/init-role.sh` and
store the two passwords as `admin-password` and `app-password` in
`/etc/keyholder/postgres-secrets`. Give the selected image's PostgreSQL OS user
read access to those two files and restrict directory traversal to that identity
and root. Confirm the file access using the exact selected image. Set the API
connection in `KEYHOLDER_CONTAINER_DATABASE_URL` with the application role and
URL-encoded application password. Keep the existing vault encryption key.

For offsite capture, replace Keyholder's SQLite entry with the following
configuration. Continue capturing Marzban according to its own engine.

```json
{
  "postgres": {
    "databases/keyholder.pgdump": "/etc/keyholder/postgres-database.json"
  }
}
```

The root-owned `0600` settings JSON contains
`{"container":"keyholder-postgres","database":"keyholder","role":"keyholder"}`.
Include it, the role initializer, private credential files and recovery helper
in the restore inventory. Capture the `keyholder-postgres` container to retain
the exact image and Compose dependencies. Use `postgres_backup_config` in the
host dispatcher for on-demand backups and include the recovery credentials in
its private extra backups. For a packaged operator installation, deploy the
PostgreSQL-aware infrastructure wheel through the package installer and retain
the generated launchers. Before the outage window, exercise the packaged
dispatcher with the PostgreSQL backup configuration. The recovery unit also uses
that dispatcher for its local backup after uploading the offsite bundle. Backup uses a custom-format `pg_dump`; fresh-host
recovery starts PostgreSQL first and imports into an empty database. The bundled
verification restores a disposable reference database and compares rows.

### Cutover with zero lost writes

Rehearse the transfer and restore complete encrypted backups on a disposable host
before requesting cutover approval. Measure memory, disk use, restore time and
subscription response times. Test write paths against synthetic data in rehearsal.

1. Pause and drain Keyholder admin clients, bots, scheduled jobs and any in-flight
   work that also alters Marzban or receipt storage. Stop the old API and verify that
   no process can write to SQLite. No customer operations should be acknowledged
   while writes are paused.
2. Take the final SQLite backup with its backup API so it includes committed WAL
   data. Preserve an untouched, verified backup, the original volume, the previous
   API image and its configuration and vault key. Upgrade a working copy of the
   backup, import it into an empty PostgreSQL database and require row-for-row
   verification to pass.
3. Keep writers blocked while checking the candidate API through read-only database
   access and subscription requests. Verify a new encrypted offsite capture of
   PostgreSQL, the vault key and any retained receipts. Confirm PostgreSQL is the
   only destination reachable by writers before reopening them.
4. Before any new write is accepted, you can roll back to the untouched SQLite
   volume and the previous API release. Once PostgreSQL has accepted writes, keep it
   authoritative. Recover that database or reconcile all later database, panel and
   receipt changes before switching engines again. Rehearse both rollback paths.

A periodic dump has a recovery point equal to the last completed backup. Zero
lost acknowledged database writes after loss of the primary host requires
a synchronous standby on a separate failure domain, with commits waiting for
durable WAL on that standby, and a tested failover that fences the old primary.
Writes wait if the required standby is unavailable. Keep versioned offsite
backups for operator errors and corruption. Receipt images and Marzban changes
need their own durability and reconciliation rules. PostgreSQL protects the
records stored in PostgreSQL.
