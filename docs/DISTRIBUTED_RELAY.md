# Distributed Relay

[הגדרת סביבת RABEN וצירוף מחשבים](RABEN_SHARED_RELAY.md) · [אתר מרכזי ב־Vercel](VERCEL_CONTROL_PLANE.md)

A Relay Coordinator uses PostgreSQL for explicitly shared projects, leases, approvals of shared evidence, and knowledge. Each client retains its own SQLite workbench. Relay's existing Laboratory and Dynamic Evaluation Engine still run locally in the trusted evaluator environment. A distributed evaluation worker exports a bounded summary through the same evaluation pipeline.

```mermaid
flowchart LR
    Operator["Relay administrator"] --> Coordinator["Coordinator API"]
    Coordinator --> Database[("PostgreSQL · relay_cluster")]
    A["Worker A · its own models and hardware"] -->|TLS · scoped key| Coordinator
    B["Worker B · its own models and hardware"] -->|TLS · scoped key| Coordinator
    Local[("SQLite · private work and LabLedger")] -->|Explicit projection + durable outbox| Coordinator
```

## Coordinator setup

Use one existing PostgreSQL database. The coordinator is the only runtime that needs its DSN. Run the coordinator where you control ingress and local SQLite persistence. Workers can run on separate machines and never need PostgreSQL credentials. On a fresh machine install the normal Relay dependencies first. The optional coordinator driver requires system libpq.

```sh
./scripts/setup
.venv/bin/python -m pip install -r requirements-cluster.txt
```

On a Mac using a keg-only Homebrew libpq, make it discoverable with `export DYLD_LIBRARY_PATH="$(brew --prefix libpq)/lib"`. On Linux install libpq through the system package manager. Keep the environment file outside Git and readable by the operator only.

| Environment variable | Purpose |
| --- | --- |
| `RELAY_CLUSTER_ENABLED=1` | Opt in to the coordinator routes and management panel |
| `DATABASE_URL` | Provider's full external PostgreSQL URL, in the coordinator process only |
| `RELAY_CLUSTER_CA_FILE` | Optional trusted CA bundle file for a private provider. Defaults to certifi |
| `RELAY_CLUSTER_POOL_SIZE` | Connection ceiling. Default 4, maximum 12 per coordinator |
| `RELAY_CLUSTER_DAILY_TOKENS` | Central UTC daily reservation ceiling initialized on migration. Default 500,000 |
| `RELAY_CLUSTER_STORAGE_BYTES` | Size used for the storage warning. Default 1,000,000,000 bytes |
| `RELAY_CLUSTER_EXPIRES_AT` | Optional database expiry as an ISO timestamp with an explicit offset |
| `RELAY_CLUSTER_PG_BIN` | Directory containing matching PostgreSQL client tools for backups |
| `RELAY_CLUSTER_LOCAL_DEV=1` | Loopback-only development exception for TLS. Keep it unset on the coordinator connecting to Render |

Run migration explicitly with the database owner before booting a coordinator instance with a dedicated runtime credential. Migration is transactional and guarded by a database advisory lock. A health check, read-committed transactions, bounded connections and credential-safe errors handle database interruptions. The database still supplies PostgreSQL's statement, lock, and idle transaction deadlines.

```sh
.venv/bin/python -m relay_cluster migrate
.venv/bin/python -m relay_cluster ready
./scripts/start
```

Run operations that alter the schema or restore archives as the schema owner. Grant the coordinator's separate database login `CONNECT` on the database, `USAGE` on `relay_cluster`, `SELECT, INSERT, UPDATE, DELETE` on its tables, and `USAGE, SELECT` on its sequences. Keep ownership and any role-creation grants with the migration identity. If the provider restricts role creation, use the provided identity only on the coordinator until an operator-scoped runtime role is available. Do not reuse the identity on Worker hosts.

### Render Free

Use **Connect → External Database URL** in the Render database dashboard. Keep the hostname intact so libpq can verify the server identity and send SNI. Relay requires `verify-full` for hosts beyond numeric loopback, even when the supplied URL says `sslmode=require`. When supported by your network, allow only the coordinator's egress address through Render's ingress rules. The worker URL is the coordinator API, normally HTTPS behind a reviewed TLS endpoint. [Render connection options](https://render.com/docs/postgresql-creating-connecting#external-connections)

The free plan currently has **1 GB**, expires **30 days** after creation, and supplies neither provider backups nor managed pooling. The grace period after expiry does not provide database access. Set the expiry from the dashboard. The admin view reports measured bytes and warns at 80% of configured capacity and in the last seven days. At 95% Relay defers new task admission to preserve space for receipts and operator work. Retain a signed encrypted archive under a separate operator-controlled account before expiry. [Render Free limits](https://render.com/docs/free#free-postgres)

## Add a computer

1. In Relay, create or choose a local project and register that project for the cluster using the administrator panel.
2. Enroll a Worker with only the projects, task kinds, slot limit and per-task token ceiling required. Save its issued token outside Git. To change grants or rotate a key, pause the worker and let any live leases drain. The old credential becomes invalid on rotation.
3. Install Relay's normal Python dependencies on the new computer. Configure the variables below in a protected environment file and start that machine's worker process.

| Worker variable | Purpose |
| --- | --- |
| `RELAY_COORDINATOR_URL` | HTTPS origin of the coordinator. Numeric loopback HTTP is supported for tests |
| `RELAY_WORKER_ID`, `RELAY_WORKER_TOKEN` | Exact enrolled ID and its one-time-disclosed credential |
| `RELAY_WORKER_MODELS` | Comma-separated allowlist of already installed local Ollama model names |
| `RELAY_WORKER_MODEL_URL` | Local provider endpoint, default `http://127.0.0.1:11434/v1` |
| `RELAY_WORKER_MAX_TOKENS`, `RELAY_WORKER_CASE_SECONDS` | Additional local ceilings |
| `RELAY_WORKER_POLL_SECONDS` | Worker polling interval, default 3 seconds |
| `RELAY_WORKER_IDLE_POLL_SECONDS` | Idle polling ceiling, default 30 seconds with jitter |
| `RELAY_WORKER_WORKFLOW=1` | Enable the adaptive workflow executor on a separately authorized worker |
| `RELAY_WORKER_EVALUATOR=1` | Enable the Dynamic Evaluation executor on an approved evaluator host |

```sh
.venv/bin/python -m relay_cluster.worker
```

The Worker announces available CPU, memory, GPU capacity and the installed model digests it can verify. It can claim only appropriately scoped work while its heartbeat is fresh. The built-in worker process runs one job at a time. A policy can permit several independently started processes using the same identity. Client and central caps both apply.

## Routing and shared work

The Coordinator combines project/kind permission, heartbeat age, actual leased slots, minimum RAM and VRAM, and requested model digest, language, context or revision. `worker_id` may restrict jobs to a preapproved host. Within one eligible worker, an optional `benchmark_family` uses matching reviewed measurements for that worker, hardware, exact model pin and revision. Sparse or incompatible measurements never increase confidence. Eligible nodes pull work, so similar workers can divide work without a new messaging service.

- **Prompt** runs an eligible local model, without external inference, tools or fallback. Include an approved memory query to supply verified project context. Dependency answers can be included as untrusted evidence, explicitly and with bounded size.
- **Workflow** runs Relay's local adaptive runtime with Direct, Specialist or Multi-Agent, using a pinned local model in a private temporary workbench with limited local memory access. The Worker must grant and advertise the selected mode. The Coordinator receives only phase metadata, resource usage and the final text.
- **Evaluation** executes seeded Dynamic Evaluation on an enrolled evaluator worker. Set model requirements for a local-model run, or omit them for evaluator controls. A worker result is a claim until the administrator reviews the exact receipt and explicitly publishes it.
- **Fixture** is a bounded synthetic echo for transport and integration checks.

Create an acyclic graph by enqueuing a root, independent children and a final synthesis that depends on the children. Dependencies must already exist and have the same project, and all dependencies must succeed before a node can lease. To escalate or cross-check, pin another node or model for the dependent task and carry results forward only when selected. Existing local adaptive orchestration remains available. Cross-worker graph authoring, task authorization and model escalation are explicit operator actions.

Every claim creates a new per-attempt fencing token. PostgreSQL checks the lease owner and expiry on renew, checkpoint and finish. Expired leases and selected replay-safe provider errors are retried with backoff and bounded attempts. Token reservations are charged at dispatch even when a result is lost. There is no external spend in these workloads. A result receipt may be retried idempotently while that fence is current. Workers stop if coordinator authority cannot be confirmed. One local provider call may finish after a disconnect, while its expired receipt remains fenced. All registered work types are side-effect-free. A future irreversible operation requires a distinct approval, reconciliation and retry policy.

## Knowledge, synchronization, and improvement

Local SQLite conversations, embeddings, secrets, protected tests, arbitrary repository files and provider settings stay private. Share compatible records using the transfer command with a project and exact record selection. The receipt projection admits only the supported fields of public Dynamic Evaluation. A reference to a fixed Laboratory lesson does not export its protected test outcomes or files. Cross-project joins are denied. Knowledge changes use compare-and-set revisions, provenance and retraction, and lexical lookup returns verified entries within the permitted project only.

```sh
.venv/bin/python -m relay_cluster.transfer --home /private/relay-outbox stage-evaluation \
  SHARED_PROJECT RUN_ID --lab-home /private/relay-lab
.venv/bin/python -m relay_cluster.transfer --home /private/relay-outbox stage-note \
  SHARED_PROJECT NOTE_ID --from-project LOCAL_PROJECT --sqlite /private/relay/workbench.sqlite3
.venv/bin/python -m relay_cluster.transfer --home /private/relay-outbox status
.venv/bin/python -m relay_cluster.transfer --home /private/relay-outbox flush
```

Transfer runs with `RELAY_CLUSTER_URL` and `RELAY_CLUSTER_ADMIN_TOKEN` on an operator host. It keeps failed deliveries in a bounded SQLite outbox, and exact duplicate receipts are acknowledged safely. A conflict stops that item for review. Local work, local evaluation and local staging remain available during an outage. Shared claims, approvals, central budgets and publication require a live coordinator. There is no import of a whole SQLite database and no global offline ownership election.

For a recurring problem, compare the reviewed shared receipts and rerun the same public cohort with the affected scope. The admin endpoint `POST /api/cluster/projects/{project}/tasks/{task}/replay-evaluation` takes a new `request_key` and optional `worker_id` or `revision`. It preserves the original public seed, profile, model requirements and budget. The admin endpoint `POST /api/cluster/projects/{project}/evaluations/{run}/investigate` creates up to three idempotent local Laboratory proposals from a clean, published model receipt. It records them as unverified hypotheses. Synthetic receipts cannot produce proposals and the proposal path grants no rights or candidate execution. Use the existing Laboratory candidate workflow on a separate approved checkout and compare the candidate on both the original queue and a fresh queue. Import the revised evaluation as a distinct receipt and publish only the resulting reviewed lesson. Revision, difficulty and hardware differences are visible in the comparator. The coordinator carries evidence and assertions. GitHub remains the authority for reviewed code and changes. [Lab approval path](LAB.md) · [Dynamic evaluation](DYNAMIC_EVALUATION.md)

## Backup, restore, and switch providers

Use a trusted, full OpenPGP signing fingerprint and a backup recipient fingerprint. Prepare an owner-only GnuPG home that has the required local keys. For scheduled backup, use the host scheduler after an operator enables the job, with an unattended signing key strategy approved for that host and a unique archive destination for each run. The output is signed, encrypted and published atomically. Moving it offsite is a distinct operator-controlled action. Backup restores the shared namespace and does not contain local Relay data even if it runs beside a SQLite installation.

```sh
.venv/bin/python -m relay_cluster backup /private/backup/relay-YYYYMMDD.pgdump.gpg \
  --gpg-home /private/relay-gpg --signer SIGNING_FINGERPRINT --recipient RECIPIENT_FINGERPRINT
```

To switch PostgreSQL providers, stop taking shared work on the old coordinator, take the last backup, and set `DATABASE_URL` for the **destination** using its owner. Leave its Relay namespace empty and the coordinator stopped. Restore first verifies the signature and archive scope. The database load uses one transaction. On success all restored workers are paused, and jobs whose old lease was active are fenced and recorded as uncertain. Review those jobs before deciding to requeue. Resume only the reviewed workers after validating the destination. Keep the old database until the operator checks project ownership, knowledge, evaluation counts and recovery requirements. Point workers at just one coordinator authority during cutover.

```sh
.venv/bin/python -m relay_cluster restore /private/backup/relay-YYYYMMDD.pgdump.gpg \
  --gpg-home /private/restore-gpg --signer SIGNING_FINGERPRINT
.venv/bin/python -m relay_cluster restore /private/backup/relay-YYYYMMDD.pgdump.gpg \
  --gpg-home /private/restore-gpg --signer SIGNING_FINGERPRINT --apply
.venv/bin/python -m relay_cluster ready
```

Joined member credentials and outstanding invitations are invalidated on restore. Issue fresh invitations after reviewing the destination. The stable cluster identifier and its knowledge are retained.

The restore signer must be authorized to supply trusted database archives. Use a supported compatible PostgreSQL target and a current enough `pg_dump` client. Provide the destination runtime grants again. PostgreSQL roles and credentials are outside the archive. [PostgreSQL backup scope and compatibility](https://www.postgresql.org/docs/17/app-pgdump.html) · [PostgreSQL restore options](https://www.postgresql.org/docs/17/app-pgrestore.html)

Use `python -m relay_cluster prune --days 30` to preview old finished synthetic tasks and selected lease audit events. `--apply` removes only the previewable classes in bounded batches and preserves tasks used as dependencies. Real evaluation, project knowledge, grant history and user data are outside that cleanup. PostgreSQL can reuse released space after maintenance. A delete need not reduce the physical database's reported size immediately.

## Test entry points

```sh
.venv/bin/python -m scripts.test_offline unit
.venv/bin/python -m scripts.test_offline integration
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_cluster_postgres tests.test_cluster_shared tests.test_cluster_process
```

The disposable harness runs SCRAM on loopback and stops PostgreSQL on exit. It creates separate source and destination databases for the restore test. PostgreSQL tests skip in normal offline runs without that fixture. [Working tree and hosted checks](../TESTING.md)

| Module | Responsibility |
| --- | --- |
| `relay_cluster/db.py` and `schema.sql` | PostgreSQL connection policy, pooling and schema |
| `relay_cluster/queue.py` and `routing.py` | Admission, capability matching, lease fencing and dependency graph |
| `relay_cluster/worker.py` and `worker_tasks.py` | Remote coordinator client, native probing and local execution |
| `relay_cluster/shared.py` and `transfer.py` | Project scoping, validated receipts, verified memory and durable sync |
| `backend/cluster.py` and `frontend/cluster.js` | Worker API and admin controls |
| `relay_cluster/backup.py` | Encrypted portability and explicit retention |
