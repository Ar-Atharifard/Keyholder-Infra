# Agent instructions

## Production availability comes first

Treat servers, databases, tunnel configurations, credentials and customer services
as production unless the operator explicitly identifies an isolated test environment.
An optimization or cleanup is never a reason to risk working connections.
Do not promise zero downtime or assume a successful command proves service health.

## Read before acting

- Read applicable `AGENTS.md` files and the relevant deployment/runbook instructions.
  Before SSH work, explicitly read `/AGENTS.md` on the target host: local agent
  instruction discovery does not automatically read remote files.
- Inspect the running deployment, service identity, configuration, dependencies and
  current health. Do not assume repository code matches deployed artifacts.
- Trace the full path affected by a change, including shared exits, tunnels, DNS,
  routing, subscription delivery, accounting and management access.
- Begin with bounded, read-only diagnostics. Protect credentials, tokens, customer
  data and traffic destinations in command output and logs.

## Approval boundary

A general request to fix, optimize or deploy is not permission for an undisclosed
production interruption. Before an action that may disconnect users, remove
access or alter essential behavior, explain:
1. The exact change, affected services and expected interruption.
2. The evidence supporting it and the validation already completed.
3. The rollback procedure and how success will be measured.

Obtain explicit approval for that concrete action before proceeding. Approval
covers only the disclosed scope; reassess if new risks or dependencies appear.
Do not restart, reload, rebuild, recreate or stop production services merely to
experiment. Do not change firewall/SSH rules, routes, DNS, database engines,
credentials, certificates, listeners or tunnel dependencies without this review.
Prepare code and isolated tests while approval is pending.

For an explicitly reported active outage, make the smallest evidence-backed
restoration within the requested scope. Tell the operator what you found and
what you are changing; do not bundle upgrades or unrelated improvements.
When uncertain, stop mutations and report the uncertainty.

## Safe implementation

- Preserve a protected rollback copy and record the previous artifact/configuration
  and its owner, group, mode, ACLs and other relevant metadata.
- File replacement must explicitly preserve required ownership and permissions;
  `copy2`/`copystat` alone do not preserve owner/group. Never solve a permissions
  problem by making secrets world-readable or running the service as root.
- Validate the exact candidate with the exact deployed binary, effective service
  user and runtime constraints. A root-only syntax check is insufficient.
- Change one dependency at a time. Test a single instance/path before a wider
  rollout. Avoid simultaneous restarts of shared tunnel/exit components.
- Keep existing customer URLs, credentials, quotas, expiry, inbound selections and
  working fallback paths unless their modification was explicitly approved.
- Do not change automatic failover, watchdog or quota-enforcement behavior silently.
- Do not upgrade packages, images or cores incidentally. Do not weaken database
  durability, TLS, authentication or firewall protections to improve benchmarks.
- Never delete production data, volumes, keys, rollback material or backups as
  speculative cleanup. Database changes require verified backups, migration
  validation and a rollback plan that accounts for writes after cutover.

## Acceptance and rollback

- A momentary `active` state or successful restart is NOT acceptance. Check sustained
  health across the restart interval, unchanged restart counters, listeners and
  fresh errors. Detect crash loops before declaring success.
- Verify actual authenticated traffic through every affected tunnel/path and
  representative generated profiles, with several bounded requests. Include DNS,
  subscription access and quota enforcement where affected. TCP/ping alone is
  insufficient; distinguish server checks from an actual client/ISP test.
- If checks fail or regress, restore the previous known-good state immediately
  when safe. Do not keep layering speculative changes over a broken deployment.
- Report what changed, evidence of recovery and remaining limits. Document the
  deployed state so recovery/Ansible does not reintroduce the defect.

## Access and operational safeguards

- Before firewall, SSH or routing changes, require independent provider-console
  access, a reviewed rollback/recovery path and verification using a fresh SSH
  connection. Preserve the existing session until new access is proven.
- Schedule resource-heavy tests, backup maintenance and builds away from busy
  periods; bound their CPU, memory, I/O, duration and output.
- Preserve essential warning/error and security diagnostics and usage accounting.
  Logging changes are deployments and follow the same safety gates.
- Use isolated tests first. Production test accounts may be changed only within
  explicit authorization; restore their original state and verify cleanup.
- Keep public repository instructions generic. Put host-specific inventory,
  secrets and incident evidence in protected private operational storage.

