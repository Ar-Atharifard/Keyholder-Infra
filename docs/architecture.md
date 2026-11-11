# Architecture and cleanup review

The three repositories have separate release and ownership boundaries:

| Repository | Owns | Must not require |
| --- | --- | --- |
| Marzban-Keyholder (`../keyholder`) | API, database/migrations, identities, panel/account logic, billing/storage rules, subscription rendering, generic Worker | Client source or private infrastructure |
| keyholder-admin (`../keyholder-admin`) | Generic CLI grammar, validation, transport, confirmations, presentation and Telegram command handler | Core source or private adapters |
| keyholder-infra | Deployment, networking, monitoring, backup/recovery, privileged dispatcher and business-specific client extensions | A production source checkout of either public repository |

## Changes from this review

- The private CLI now extends the public grammar and delegates generic command
  execution. It no longer copies public parser, identity/account validation, billing
  handling and inbound interaction code. The private CLI fell from 816 to 470 lines.
- The private bot handles operational commands and composes the public account/billing
  handler. Duplicate inbound/customer parsing and pure formatting/state helpers were
  removed; public CLI/bot inbound presentation uses one implementation.
- Public command extensions use explicit parser/request hooks, not mutations of public
  module globals or imports of private modules.
- Frozen API/subscription fixtures and generic formatter unit tests live in their
  owning public repository. Private tests retain the backup/database-move integration
  contract and operational behavior rather than copying public unit coverage.
- Core recovery contract tests use one local SQLite snapshot helper.
- Private API/startup documentation points at the owning repository or current
  deployment guide. Metadata arrays use consistent formatting without dependency or
  runtime-version changes.

## Deliberate boundaries, not accidental duplication

The client's small supported-profile and inbound-selection contract snapshots remain
independent of application imports. They must evolve through compatible API releases;
creating a fourth shared package just to share these few lines would add coupling.

The explicitly selected legacy injected worker remains because captured old core
images may still need it. Remove it only after deployed/recovery release inventories
no longer require that bridge. It is not the default execution path.

The private bot's operational polling/notification path remains separate where it
preserves operational quick-command behavior and configurable delivery policy.
Shared account/billing behavior is owned by the public handler. No new services,
plugins, event frameworks or generic role system were added for folder symmetry.

Large core business modules were reviewed without arbitrary splitting: moving functions
into additional files would not by itself reduce coupling or improve their tested
contracts. Existing migrations and customer identity semantics remain untouched.

## Verification

- Core: 173 tests passed; strict mypy passed for 63 files.
- Admin: 28 independent tests passed, including a command extension/transport contract.
- Private: 450 integration tests passed, including real controller-side preflight,
  confirmations, inbound/account behavior, recovery and repository compatibility.
  Counts changed because duplicate public-owned tests were removed from private.
- Ruff lint and formatting passed across all repositories; whitespace checks passed.
- All three wheels/source distributions built; the admin wheel installed and imported
  in a fresh environment with neither application nor private package available.

No VM/VPS, customer database, DNS or running service was changed by this cleanup.
Changes remain local and uncommitted. The existing full two-host rehearsal/rollback
acceptance requirement still applies; this review is not production certification.
