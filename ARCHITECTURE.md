# Architecture

A single ASGI process owns the task queue. A same-origin browser console and API reach the same authorization layer. The engine constructs a bounded task graph from registered role definitions, calls the gateway and stores results and events in SQLite. The registry runs named, typed capabilities. The model cannot execute a tool or enlarge its permissions by returning text.

```mermaid
flowchart LR
    UI[Operator console] --> API[FastAPI and RBAC]
    API --> Engine[Manager and bounded workers]
    Engine --> GW[Model gateway]
    Engine --> Registry[Scoped tool registry]
    Engine --> DB[(SQLite)]
    Registry --> DB
    Registry --> Files[Dedicated project workspace]
    GW --> Mock[Deterministic mock]
    GW --> Local[Local model server]
```

Single-tenant roles share one personal workspace. Projects separate context within that workspace. The database and dedicated file tree must travel together during migration. Model weights and credentials have independent lifecycles. Multiple server processes require a different job lease and cancellation design.

## Data flow and failure boundaries

1. The API authenticates a personal role key and validates the project and task. The engine checks queue capacity before committing a new task.
2. A deterministic planner assigns explicit numbered/bulleted objectives by role affinity or fans an unstructured request across complementary roles. Workers may delegate to trusted roles within the node and depth caps. The engine rejects unrecognized workers.
3. Workers see the task, a bounded slice of scoped evidence and any applicable parent report. Their outputs must fit the report schema. One corrective attempt is available for malformed reports. The manager synthesizes accepted evidence; its final report and attributed contributions are stored together.
4. Async tasks share time, token and cost limits. The worker queue is in memory. The task lifecycle, node events and usage are durable. On shutdown or after a crash, unfinished jobs become interrupted; an owner can submit a fresh job. Model generation is stochastic, so automatic replay could duplicate work.
5. A conversation follow-up creates a new task with a durable parent reference and a bounded prior-message excerpt explicitly identified as untrusted context. Deleting one job removes its events. Other completed jobs, snapshots and exports can still contain information derived from it.
6. The user can edit or export private, shared and agent-scoped knowledge. The local retriever ranks lexical matches and expands terms by within-project document co-occurrence using visible records only. Forwarded worker evidence is restricted to shared notes. This method depends on the corpus and has no pretrained multilingual embedding model.

The default caps are two active tasks, eight queued, three primary workers, six total nodes, depth two, 24,000 tokens and 90 seconds per running task. The local-only graph authorizes zero external spending. See [extension and API guide](docs/EXTENDING.md) for role registration, model overrides and resources.

SQLite reserves the writer before mutations that depend on current state. Task admission and its audit/lineage commit before execution can start. For a running task the first stop request determines the terminal state. The engine drains outstanding reads and settles model usage before reporting it. Scoped retrieval runs in a thread. SQLite event writes still run synchronously and queue wait precedes the execution deadline. [Audit evidence](AUDIT_REPORT.md)

If a supervised task exits before it can record a terminal state, readiness and new admissions fail with HTTP 503. A fresh process recovers unfinished records as interrupted. The Compose importer and application startup share the same exclusive volume lock. A pending restore marker guards publication of the database and workspace across interruption. [Recovery procedures](BACKUP_AND_RECOVERY.md)
