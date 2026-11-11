# Current local verification

## File-driven Ansible refactor

Normal operator playbooks are foreign, domestic and isolated rehearsal. Five
maintenance playbooks remain separately scoped. Reusable stages and low-precedence
defaults live in one keyholder role. The custom replacement-plan generator, internal
stage playbooks and their obsolete inventory examples have been removed.

Native inventory, shared deployment inputs and a private/Vault secrets file drive
normal runs. No pause/vars_prompt or configure-b2 task remains on those paths.
Verified public SSH keys are configured before contact; no unverified scan or
runtime fingerprint question is used. Production requires a pinned full snapshot
and explicit predeclared handover state. Cached downloads must match the selected
snapshot. External old-server shutdown and DNS are declared prerequisites, not
silently automated changes.

Completed checks:

- 454 integration tests passed, including actual controller-side preflight, Vault
  decryption without stdin prompts, secret redaction, missing approvals/keys, invalid
  snapshot selection, cached-snapshot mismatch, package recovery and bot/client contracts.
- All eight operator/maintenance playbooks passed pinned-controller syntax checks.
- Ruff lint/format, shell syntax and whitespace checks passed.
- Complete infrastructure wheel and source distribution built successfully.
- Earlier core/admin isolation, Docker build, forwarding runtime and Python 3.10
  package recovery checks are unaffected by this private-only orchestration change.

Tests use temporary local fixtures; no VM/VPS, production service, DNS record or
customer database was changed. All changes remain local and uncommitted. No remote
was created or made private by Git initialization. Production rollout and release
selection are separate.

## Remaining acceptance

Run the isolated VM rehearsal, then the two-host test with lab identities/DNS and
both address families. Validate restored versions, node wheel compatibility, traffic,
quota/account behavior, backup success and rollback. Local tests and syntax checks
are not certification of production readiness or recovery timing. Historical public
exposure still needs a separate review; file extraction does not erase prior history.

The supported workflow restores an existing compatible service backup. It is not an
initial blank-business-stack installer or a convergence command over live databases.
See deploy/ansible/QUICKSTART.md and CONFIGURATION.md for the current instructions.
