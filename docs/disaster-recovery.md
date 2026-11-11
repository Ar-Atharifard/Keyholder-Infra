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

Capture the application SQLite data (including consistent WAL state), encryption
keys, available receipt objects, panel data/credentials, network identities,
configuration, service definitions, exact container images, domestic archive, and
verified release manifests/artifacts. Runtime credentials and archives stay outside
Git. Keep repository credentials recoverable independently of the server being lost.

Application URLs, token hashes, account mappings, quota state and tunnel identities
must be restored, not regenerated. Captures are not distributed transactions: freeze
changes for the final planned-migration backup and honor storage/recovery locks.

Package recovery saves `/etc/keyholder/release-lock.json` and regular wheel artifacts
under `/opt/keyholder/releases`. It does not capture the venv. On replacement, the
bundle and artifact hashes are verified before complete packages are installed
offline and launchers regenerated. Corrupt or missing artifacts cause refusal.
Legacy snapshots without a lock retain their legacy CLI restoration behavior.

## VM acceptance

`deploy/rehearse` uses `.private/vm.yml` plus the shared deployment/secrets files.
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
