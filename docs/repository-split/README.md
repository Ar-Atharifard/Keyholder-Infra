# Repository ownership review

`ownership.csv` records the 249 tracked paths reviewed before extraction. Mixed tests
and helpers required finer separation during implementation; the CSV is the original
classification, rather than an importable build manifest.

Final ownership:

| Module | Repository |
| --- | --- |
| FastAPI, models, migrations, account/panel operations, billing rules | Marzban-Keyholder |
| Generic Worker source and tests | Marzban-Keyholder, `integrations/cloudflare-subscription` |
| CLI grammar, transport, output, Telegram command handlers | keyholder-admin |
| Host dispatcher, legacy worker compatibility, operational bot adapter | keyholder-infra |
| Deployment, networking, guards, monitoring, recovery, personal tooling | keyholder-infra |
| Wrangler configuration, environment examples, topology and procedures | keyholder-infra |
| Application/release/export contracts | Marzban-Keyholder |
| Client unit tests | keyholder-admin |
| Complete-system and operational tests | keyholder-infra |

Core no longer imports or installs the client. The client imports neither core source
nor infrastructure. The private adapter composes public handlers and retains custom
commands. The private source workspace can select public sources; production installs
verified complete artifacts. No running service or database is changed by extraction.

Local `.private` files were not moved into either new repository. Historical exposure
is unresolved by extraction and requires a separate review before any publication.
