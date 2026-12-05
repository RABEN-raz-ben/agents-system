# Architecture

The personal learning LaunchAgent polls an authenticated Coordinator instruction and supervises one local Worker. The Coordinator owns project power and quota accounting, and PostgreSQL persists the reset boundary separately from usage. [Personal learning controls](docs/CONTINUOUS_LEARNING.md#personal-learning-controls-on-mac)

## Background research

The execution engine handles user conversations and project work. Continuous Learning uses the same Coordinator queue and Worker inference runtime for its own typed `learning` jobs. After the foreground queue offers no eligible lease, an opted-in Worker's poll can advance one registered study in PostgreSQL. Each paired cohort keeps one Worker identity and the same model digest, checkout revision and resource ceiling for both arms. Coordinator-owned grading checks public synthetic task answers against private preregistered oracles. Accepted answers become sanitized scores. A qualifying research champion changes the incumbent for compatible future studies. [Learning protocol and limits](docs/CONTINUOUS_LEARNING.md)

The adaptive study binds baseline, candidate, workload manifest, scoring contract and decision rule at registration. Prior compatible receipts influence diagnostic slots and hypotheses. A bounded proposal ledger and the isolated repair grader feed diagnostic cohorts. Separate operator approval binds protected aggregate evidence to a Runtime policy with exact revision, model, budget and hardware matching. [Research and replay](docs/CONTINUOUS_LEARNING.md#adaptive-study) · [Operational scope](docs/RUNTIME_POLICY.md)

## Adaptive conversation execution

The existing conversation orchestrator compiles model suggestions into a versioned, bounded DAG. Its scheduler persists each contribution and can apply one validated repair revision to the pending graph. The same detached conversation service runs this mode on enrolled Workers. The Laboratory scores preregistered variants through the existing grader and the Coordinator stores reviewed, project-scoped evidence. [Execution, contracts and file map](docs/ADAPTIVE_WORKFLOW.md)

## Adaptive inference

The gateway shares one resource controller across agents in a serving process. `models/hardware.py` probes the host and trusted local inventory, `models/resources.py` selects limits and admits leases, and `models/routing.py` reads capability and artifact profiles. Native Ollama requests carry explicit context and output limits. Role selection and verification remain in the orchestrator. `models/cloud.py` gates the approved destination, price class, account-origin quota and circuit state before dispatch. [Configuration and provider boundaries](docs/ADAPTIVE_HARDWARE.md)

## Repository work and comparative evaluation

The private broker indexes an owner-registered Git mirror by project and immutable commit. File search and paged reads use Git object identities. A materialized subset feeds the existing revision-bound candidate and adoption workflow. Complete-tree checks and delivery provenance bind the approved edits to the original Git tree. A separate project integration prepares and authorizes GitHub writes. The paired evaluator holds the task manifests, oracles, blinded roles and individual observations outside the application and Git repository. [Broker and check profiles](docs/REPOSITORY_ENGINEERING.md) · [Delivery](docs/INTEGRATIONS.md) · [Evaluator](docs/CODEX_COMPARISON.md)

Public research runs inside the existing conversation and integration workers. The approved search question supplies candidate terms. Read-only adapters return bounded source projections, a verifier links findings to offsets in the stored excerpts, and the integration receipt supplies the private project note and chat response. The source cache is scoped by project, integration revision and projection. [Flow and validation](docs/RESEARCH_CHECKPOINT.md)

The browser error reporter in `frontend/error-report.js` listens for uncaught exceptions, rejected promises and asset load failures. The shared API client records bounded request outcomes in the tab by screen and action. Run views supply known execution settings and timestamps, and the chat watcher describes where live updates failed when reconnect attempts are exhausted. A transport failure and a failed run record are separate observations. The operator can copy the report for manual sharing.

The copied report names the Relay repository, relevant source paths and how to reproduce the failure with disposable data. The authenticated session response provides the service version and, when available, a cached checkout observation from `backend/build_info.py`. The report labels that observation as a server-reported checkout commit. Packaged builds can omit the commit. The chat-streaming fixture checks the report's source and reproduction context on an interrupted stream. [Browser scenarios](TESTING.md#chat-interface)

## Phase 14 integration boundaries

The workspace calls the project conversation API with an operator-authored goal. A small bilingual recognizer can route explicit delivery requests into an existing engineering, managed application or repository strategy. The API checks the broker's advertised project capability before dispatch. Conversation admission, budget accounting, staged adoption and administrator approvals still apply. The ordinary planner handles other goals, including requests to explain how to build something. Explicit mode selection remains available.

The managed CRM evaluator passes one immutable local profile from Ollama inventory through Relay's conversation API to both release checks. The disposable broker advertises only managed application operations. Qualification requires agreement between the selected identity, durable run events, accounting and independently graded releases. [Acceptance profile](scripts/acceptance_profile.py) · [Evaluator](scripts/accept_managed_crm.py)

The project dashboard reads count and usage columns from SQLite. It samples the latest 24 task rows and 24 runs across the newest 24 project threads. Missing historical measures remain unavailable. The endpoint requires operator or administrator and returns neither prompts nor results. A saved message enters durable project knowledge by operator action. Each record binds to the source project, conversation and message and has its own context opt-in. PR preparation derives a pending draft from approved, project-bound issue, branch and comparison receipts. The ordinary integration decision controls any dispatch.

The native restore procedure treats the workbench and broker roots as a single stopped generation. The broker has its own lifetime lease. Recovered automation state requires an explicit administrator decision before dispatch, including when an old source database had scheduling enabled. The separate lab owner controls its ledger, evaluation inputs and private release stage. [Recovery boundaries](BACKUP_AND_RECOVERY.md) · [Security review](SECURITY.md) · [Capability evidence](docs/PHASE14_ACCEPTANCE.md)

A single ASGI process owns admission and execution capacity for both the conversation scheduler and the existing task engine. The same-origin console reaches both through the same authorization layer. The runtime constructs a bounded graph from registered roles and stores results and events in SQLite. The registry validates and executes named capabilities using grants from trusted application code.

The task benchmark observes the registered manager’s final structured reply in the context of each submitted task. Parallel tasks and format retries have distinct observations. The four-case evaluator scores the full summary. The bilingual evaluator uses the full manager report. Benchmark schema 3 identifies this scoring boundary. [Measurement contract](BENCHMARK_GUIDE.md)

The validation harness sits outside the serving process. It runs bounded suites against disposable state. Compose recovery, broker isolation, interactive browser behavior and installed-model quality have individual evidence gates. SQLite write serialization, process-local admission, bounded retrieval and the broker's two execution slots constrain scaling. The backlog ties each boundary to a workload and measurement. [Validation backlog](docs/VALIDATION_BACKLOG.md)

```mermaid
flowchart LR
    UI[Operator console] --> API[FastAPI and RBAC]
    API --> Admission[Shared bounded admission]
    Admission --> Chat[Conversation scheduler and planner]
    Admission --> Engine[Task desk and recipe engine]
    Chat --> GW[Model gateway]
    Chat --> Registry[Scoped tool registry]
    Chat --> DB[(SQLite)]
    Engine --> GW
    Engine --> Registry
    Engine --> DB
    Registry --> DB
    Registry --> Files[Dedicated project workspace]
    GW --> Mock[Deterministic mock]
    GW --> Local[Local model server]
    DB --> Progress[Authenticated progress stream]
    Progress --> UI
```

Single-tenant roles share one personal workspace. Projects separate context within that workspace. The database and dedicated file tree must travel together during migration. Model weights and credentials have independent lifecycles. Multiple server processes require a different job lease and cancellation design.

The bilingual Workspace composes existing project, history, readiness, metric, approval and schedule APIs. Destination screens retain their action policies and scoped approval challenges. Recent legacy task usage comes from the shown records. Runtime memory is a process high-water mark. An optional bounded file projection exposes completed lab experiment scores to the administrator. The operator exports it from the separate lab and grants the application read-only access. Release review and mutation remain in the lab operator path. [Acceptance matrix](docs/PLATFORM_ACCEPTANCE.md)

## Reviewed skills and recurring intelligence

The Skills API and conversation strategy call the same service. Each execution pins project, scope, version, generation, validated inputs and the definition digest. The registry validates the declarative graph and intersects its derived requirements with the host's read capabilities. It executes bounded steps on local data. The scheduler can call an exact skill using the same preconditions. SQLite v7 stores immutable definitions, revision history, bounded run receipts and durable integration request keys. The workflow reuse endpoint builds an inactive draft from completed, project-scoped receipts and rechecks the original grants.

Project memory combines local bilingual engineering concepts with the existing ranking and opt-in filters. Source references bind reviewed records to versions and detect drift. The integration SDK retains code-owned provider registration. External reads, communication and writes use the separate project integration policy and decision ledger. [Skill and storage contracts](docs/PROJECT_SKILLS.md) · [Memory retrieval](docs/KNOWLEDGE.md)

## Conversational execution

The shell remembers the last chat project for the current session. Opening the tools directory keeps the chat mounted. Tool navigation can change its own project selection, and returning to chat restores the previous project and its conversation draft.

The chat router recognizes explicit broker requests and reviewed skill triggers before adaptive planning. The planner assigns task-specific roles to individual work items and binds them to registered execution profiles and enforces the selected worker ceiling when creating and restoring the plan. The manager is outside the ceiling. SQLite v9 records the strength per conversation run. Task desk clients can pass the same ceiling to the standalone task planner.

For ordinary direct and specialist answers, the model gateway forwards content fragments to the run event log. The authenticated SSE endpoint wakes on new events. The browser renders the accumulated Markdown at most once per animation frame and displays the saved answer in the same bubble on completion. Run snapshots include the current partial answer and its event cursor so replay can skip fragments already displayed. A retry or resumed attempt resets the preview.

The composer sends an optional ordered `replies` array alongside the general `prompt`. Each item pairs a selected passage with the operator's comment. SQLite persists the items with the user turn. Local models receive the pairs as structured input, with quotes treated as reference material. Annotated messages in Automatic mode stay in the local conversation flow.

1. The browser opens an in-memory draft in the active project. On the first submission it creates the conversation with a title derived from the message, retains its ID, then posts the message. Later submissions reuse the saved conversation. Sending a message commits the user turn, queued run, first event and audit record in one transaction. One run per conversation may be active. The same project ID scopes project tools, legacy jobs and recipes.
2. The planner reads a bounded excerpt of the preceding turns. Auto identifies actions in the current English or Hebrew request in `orchestration/auto_routing.py`. Simple questions take the direct path. A focused task matching a specialist skips the planner call. Parallel assignments and ordered steps retain their requested topology within the execution limits. The operator can request direct, single-specialist, multi-agent or staged workflow execution. A local model can suggest work and criteria. Application code chooses execution profiles, constructs edges, allocates capabilities and can reduce delegation to fit available execution capacity.
3. Independent steps can run concurrently. Dependent steps consume persisted results from their prerequisites. Only the registry can dispatch the typed shared-note call, using the step's project and role. Tool outcomes have receipt IDs and bounded data. Model usage is reserved before a request and recorded with progress and checkpoints.
4. Verification records the available checks and their limits. The runtime checks requested exact strings, recomputes supported literal arithmetic and compares numeric and reference anchors against available evidence. The model can review proposed criteria and attempt a correction. Run completion records a saved answer. The overall verdict requires review when the checks include model judgment or anchor comparison. Worker text remains attributed and available alongside manager synthesis.
5. Each accepted step output becomes a durable checkpoint. Run detail includes the plan, checkpoints, error and final result. The authenticated event stream relays stored events in ID order and can reconnect from a cursor. Cancellation and restart preserve finished work. An operator can resume the eligible latest run with its existing plan and the remaining cumulative token budget. Each dispatch has a time limit. Unfinished steps can be replayed, so model-call accounting is conservative and tools are replay-safe reads.
6. Local routing can use a host catalog of capabilities, context capacity, quality, latency, availability and memory ceilings. Runtime errors can temporarily remove a candidate. The default Mock route is explicitly simulated. Conversations use local or Mock adapters. Operator-approved external handoff remains a separate host command.

## Software engineering strategy

Project environment inspection is a data-only broker operation. Source evidence selects a registered adapter. Package policy maps exact lock entries to reviewed registry artifacts. An administrator authorizes the project, lock and source revision. A separate broker-side HTTPS client verifies and caches bytes. Named actions stage a fresh snapshot and attach the exact approved wheel bundle to applicable Python jobs. The image ID, policy version and source/manifest fingerprints bind the inspected revision. The source distribution uses the existing deterministic ZIP and loopback delivery service. [Architecture and profile details](docs/DEVELOPMENT_ENVIRONMENTS.md)

Repository conversations store an application-owned controller cursor in the existing step checkpoint. The gateway routes bounded decisions to engineer, manager and QA roles according to scope and budget. The broker re-derives the candidate from a versioned project snapshot and exact edits, and runs a fixed test command. Context search, dependency and symbol queries, verification and replanning can interleave. Checkpoints retain observations, outstanding work, provenance and spend before the next dispatch. The authenticated event stream can replay progress after reconnect.

The broker owns a per-project SQLite journal outside the source tree. It records verified candidates and applies approved changes under the workspace lock. A reader completes an interrupted write before opening managed source. Adoption and rollback compare source and dependency revisions and mutate only reviewed paths. Restart keeps project review records, while outstanding HTTP approval challenges expire with the process. [Repository operator and recovery guide](docs/REPOSITORY_ENGINEERING.md)

The conversation scheduler records the selected engineering strategy in SQLite v3. Phase 1 runs retain their plan shapes and controls. A deterministic stage graph includes technical design, source proposal, verification and delivery. The model sees a bounded source manifest, excerpts, symbol matches and dependency manifests. Its JSON source proposals are validated against the source revision. An immutable browser plan remains in force during the bounded correction attempt.

```mermaid
flowchart LR
    Operator[Software engineering conversation] --> Run[Shared scheduler]
    Run --> Model[Private model gateway]
    Run --> Client[Unix socket client]
    Client --> Broker[Trusted native broker]
    Broker --> Source[Managed source and local Git]
    Broker --> OCI[Disposable OCI sandboxes]
    OCI --> Browser[Chromium and separate backend UID]
    Broker --> Delivery[Separate loopback preview and ZIP]
    Run --> DB[(Run checkpoints and receipts)]
```

The broker copies candidate source as bytes over a bounded channel. The sandbox uses temporary storage and prohibits network egress. Engine inspection and in-container checks confirm resource and privilege boundaries before staging. A failed check produces evidence for correction; only a successful verification ticket can deliver the exact tested snapshot. Transient broker outages can be retried by resuming the run. A lost verification ticket requires fresh verification. [Runtime setup](docs/ENGINEERING.md)

The engineering strategy validates declared source files before starting builds. Bounded per-file generation can recover when an aggregate proposal from an empty project omits or misformats files. The broker retains capacity during cleanup after active disconnect and skips disconnected requests still waiting for admission.

## Managed applications

The `application` conversation strategy sends the operator's goal, approved descriptor and latest validation error to the local or simulated model route. The controller checkpoints design attempts and provenance. It validates the returned data against the fixed schema before asking the broker to stage a candidate. The broker runs declared record cases in disposable SQLite and rehearses an additive migration against a private copy of the current project database. A successful run ends at a reviewable candidate.

The administrator reviews the exact base and candidate revisions, stops any active instance and approves adoption through the engineering API. A cross-process lifecycle lock serializes broker catalog access. Each project has a separate SQLite database under the broker's private `applications/` directory. Adoption rechecks compatibility and migrates in one write transaction. The catalog records pending candidates, instance generations and lifecycle events. Run checkpoints live in Relay's existing conversation store.

On start, the supervisor passes a bound loopback socket and private configuration descriptor to a fresh, limited Python worker. Reviewed code serves the app's UI and authenticated CRUD endpoints. A restart brings up the new worker and checks its private health route before retiring the previous instance. The supervisor uses pidfds with boot/process identity checks when reconciling saved instances. Workers enforce their own expiry if the broker exits unexpectedly.

The supervisor caps installed projects at 32 and live workers at six. Each worker admits six concurrent requests, and SQLite serializes writers within a project. The lifecycle lock also covers startup health checks and migration rehearsals, so lifecycle requests across projects can contend. The `--managed-apps-only` broker profile uses these reviewed components without an OCI engine. The full profile retains container execution for other engineering strategies. Source export uses the existing private ZIP delivery service and hashes the descriptor plus the portable runtime. [Operator and REST guide](docs/MANAGED_APPLICATIONS.md)

## Project integrations and research

The automatic conversation route applies offline and private-context guards and defaults to the local chat. Stable knowledge, creative requests, greetings and topicless turns use the normal answer stream and local conversation context. Explicit search and current facts can trigger research. Bounded local classification is reserved for questions with a public service cue. A contextual follow-up may reuse the query from the immediately preceding completed public search receipt. When it selects web research, the run and its exact-action approval share an identifier. After a project administrator grants standing search consent, the built-in web profile automatically authorizes a keyless DuckDuckGo search for public questions without source URLs. Requests with explicit URLs and project-configured profiles follow the administrator decision path. The chat planner selects an initial source count within the configured page budget. A local model can propose a strictly validated integer. During collection the executor checks independent support and uses only continuation routes included in the receipt. The secondary index and Wikipedia citation metadata provide candidates. The executor fetches publisher pages over the pinned transport, selects passages specific to the question, and checks the answer against exact offsets in two separate publications. Discovery scopes source reads to the URLs selected for the approved research run. The built-in planner and executor share the route selection in `integrations/research_destinations.py`. Coding-tool matches select fixed vendor documents from `integrations/source_routes.py`. Other eligible queries can fall back to the existing Wikimedia search adapter. Execution checks the stored destinations before using either route. The stored link-following scope also enables a bounded queue of candidate URLs. The HTML adapter collects visible links in `integrations/research_links.py`. The Wikipedia adapter can collect article references in the same extract request. `integrations/research_traversal.py` ranks candidates against the question, and `integrations/research.py` owns the read budget, visited URLs, evidence selection and synthesis. Each successful linked read can contribute a new excerpt even when the publisher uses different words from the question. The pending review occupies no model worker. Approval transitions publish conversation events, and the receipt, library report and cited chat reply complete in the same SQLite transaction.

```mermaid
flowchart LR
    Actor[Operator or administrator] --> Action[Versioned project capability]
    Action --> DB[(SQLite pending approval)]
    Admin[Administrator] --> DB
    DB -->|One-use claim| SDK[Reviewed adapter]
    Vault[Owner-only credential store] --> SDK
    SDK --> HTTP[Pinned public HTTPS]
    HTTP --> Site[Configured service]
    SDK --> Replay[Networkless Chromium broker]
    SDK --> Evidence[Ranked excerpts and optional local model]
    Evidence --> Result[Private project note and receipt]
    SDK --> Result
    Result --> DB
```

The registry is assembled from host-installed factories and describes the schema, destinations and effects of each capability. The administrator controls the project profile. Requests bind arguments and destination scope to one profile revision and can be claimed once. The application invalidates pending approvals on restart and records in-flight work as interrupted. Two integration slots bound concurrent calls. Timeouts and uncertain writes leave evidence for administrator review.

The public transport checks every DNS answer, pins a public address and retains normal TLS peer validation. It reads bounded bodies and rejects redirects. MCP adds endpoint and per-tool schema pins. Browser snapshots stage sanitized content in the existing host broker with networking disabled. Research uses the private model gateway at zero external cost with a deterministic extraction path. Approved dedicated providers can run before general discovery. For news and weather, the evidence layer checks topic, entity and date before including a passage in the answer. An exhausted search can complete the chat with an explanation and an empty source list. Source excerpts and receipts have no authority over tool grants, budgets or policy. A saved research note is private within the selected project and is committed atomically with its receipt. [Operator guide](docs/INTEGRATIONS.md) · [SDK](docs/EXTENDING.md)

## Persistent memory and project intelligence

```mermaid
flowchart LR
    Operator[Project memory dashboard] --> API[Project-scoped memory API]
    API --> DB[(SQLite v5)]
    Broker[Networkless parsing and source broker] --> DB
    Run[Conversation scheduler] --> Compact[Bounded transcript extracts]
    Compact --> DB
    Run --> Search[Metadata filters and hybrid ranking]
    DB --> Search
    Search --> Embed[Optional loopback embedding server]
    Search --> Evidence[Opted-in records and revision references]
    Evidence --> Run
    Run --> Outcomes[Observed engineering outcomes]
    Outcomes --> DB
```

SQLite contains current project records, up to 11 previous revisions per item, source digests, bounded chunks and a size-limited derived vector cache. Existing task notes stay in their original library and keep their visibility rules. The memory API supports metadata filters, project export, revision-bound edits and deletion. Equal category and normalized topic key with differing text flags a conflict. Stale items and unresolved conflicts are excluded from model context.

The scheduler keeps the full transcript and persists a bounded extract of older turns addressed by message IDs. A dispatch sees a limited set of recent turns, compaction excerpts and up to four relevant project memories within a byte allowance. Model context requires deliberate opt-in for each eligible record. The retrieved evidence is passed as data with source, revision, trust and score. Engineering design checkpoints retain the evidence used to prepare them. Confirmed broker receipts can produce private workflow and solution records. Exhausted checks can produce a lesson with the original run ID.

Repository indexes use the managed base tree. Manifest digests limit reads to changed files. Each batch binds to a source revision. Managed writes invalidate the old index before a refresh and interrupted or raced scans leave older repository evidence stale. Missing files retain provenance and are excluded from current retrieval. Vectors use the installed local model digest and the exact indexed chunk revision. [Operator guide](docs/KNOWLEDGE.md)

## Background automations

```mermaid
flowchart LR
    Operator[Operator supplies text or a template] --> Draft[Typed trigger and workflow draft]
    Admin[Administrator reviews scope and budgets] --> DB[(SQLite schedules and run ledger)]
    Draft --> Admin
    Clock[UTC clock and IANA calendar] --> DB
    Hook[Signed webhook with a delivery ID] --> DB
    DB --> Runner[Bounded background scheduler]
    Runner --> Local[Scoped local actions and saved conversation plans]
    Runner --> Read[Pinned integration reads]
    Runner --> Approval[One-use integration requests]
    Runner --> Result[Checkpoints, reports and in-app notifications]
    Result --> DB
```

The FastAPI lifespan owns the scheduler under the existing single-instance lock. Trigger materialization and advancement share a SQLite transaction. Recurring opportunities coalesce to the latest eligible slot. Run claims persist before execution, and only a bounded number of workflows can be active. Each schedule has one queued or running occurrence. Manual idempotency keys and signed delivery IDs have a separate bounded ledger.

The reviewed definition is immutable. The app maps its sequential steps to a host-owned capability registry and persists the exact scope digest. Conditions compare one top-level field from a prior receipt. Each step starts durably before external work and commits its bounded receipt before a dependent step. Replays and automatic retries apply only to eligible local operations. An unknown outcome pauses the schedule and records an actionable alert. A saved conversation step is pinned to the plan and attempt count and receives a reduced token and time envelope.

At startup, queued retries whose original start lies ahead of the recovered clock expire. A queued first attempt retains its scheduled eligibility.

The out-of-process broker and model gateway retain their own boundaries. The global kill switch persists in SQLite and cancels active work. It can also be forced off on a restore target. Notifications live in the same database and work independently of an open browser. [Operator guide](docs/AUTOMATIONS.md)

## General improvement cycle

A reviewed scheduler handoff carries a bounded, text-free window of project outcomes. The independent lab records triage, repeats visible failures, searches a typed planning parameter space, then sends candidate configurations to a separate trusted grader. A single CPU and wall allowance bounds both child processes. Frozen same-input comparisons and host-owned controls determine eligibility. Versioned releases and the recovery archive live under a private lab stage. The administrator dashboard receives a read-only projection. [Interfaces and measurements](docs/GENERAL_IMPROVEMENT.md)

## Controlled improvement laboratory

```mermaid
flowchart LR
    Schedule[Reviewed Relay schedule] --> Outbox[Typed local outbox]
    Operator[Lab owner and reviewed settings] --> Lab[Separate lab process]
    Outbox --> Lab
    Lab --> Ledger[(Private experiment ledger)]
    Lab --> Git[Private pinned Git worktree]
    Git --> OCI[Networkless candidate job]
    Public[Protected fixture inputs] --> OCI
    OCI --> Grade[Independent host evaluator]
    Labels[Protected expected results] --> Grade
    Grade --> Ledger
    Grade --> Review[Patch, report and local PR draft]
    Review --> Owner[Operator release decision]
    Owner --> Stage[Verified stage and rollback copies]
```

The application contributes a small reviewed maintenance intent. The lab owns profiles, local model allowances, fixed metadata URLs, repository and base commit, expected outcomes and release state. The candidate is copied into an existing bounded execution image with synthetic inputs only. Its output is an observation. The trusted evaluator alone decides correctness, evidence comparability and regressions.

The ledger stores frozen dataset bytes and hashes, incumbent evidence, experiment checkpoints, learned outcomes and durable delivery identities. A worker restart marks active attempts interrupted. Identical requests cannot silently trigger a second experiment. A candidate comparison and control checks can qualify a patch for review. Release rehearsal verifies stopped-state archives and checks a fresh staged migration and rollback. A separate exact decision materializes fresh data and patch artifacts. The live service lifecycle remains operator-controlled. [Lab guide](docs/LAB.md)

## Existing task desk and recipes

1. The API authenticates a personal role key and validates the project and task. The engine checks queue capacity before committing a new task.
2. The task planner reserves bounded worker slots and profiles. For automatic assignments the manager can name a role and objective for each primary worker in one model call. An automatically assigned worker with a scheduled child must return a role and a concrete follow-up objective alongside its findings. The child receives both fields and the parent report. The manager receives the child report as evidence for synthesis. A fallback derives roles from the task when a manager proposal is unavailable. An explicit worker selection or saved recipe uses its registered profiles.
3. Workers see the task, a bounded slice of scoped evidence and any applicable parent report. Their outputs must fit the report schema. One corrective attempt is available for malformed reports. The manager synthesizes accepted evidence; its final report and attributed contributions are stored together.
4. Async tasks share time, token and cost limits. The worker queue is in memory. The task lifecycle, node events and usage are durable. On shutdown or after a crash, unfinished jobs become interrupted; an owner can submit a fresh job. Model generation is stochastic, so automatic replay could duplicate work.
5. A conversation follow-up creates a new task with a durable parent reference and a bounded prior-message excerpt explicitly identified as untrusted context. Deleting one job removes its events. Other completed jobs, snapshots and exports can still contain information derived from it.
6. The user can edit or export private, shared and agent-scoped knowledge. The local retriever ranks lexical matches and expands terms by within-project document co-occurrence using visible records only. Forwarded worker evidence is restricted to shared notes. This method depends on the corpus and has no pretrained multilingual embedding model.

The default caps are two active runs, eight queued, three primary workers, six total nodes, depth two, 24,000 tokens and 90 seconds per running dispatch. The two entry points share active and queued capacity. Both regular paths authorize zero external spending. See the [extension and API guide](docs/EXTENDING.md) for role registration, model overrides and resources.

SQLite reserves the writer before mutations that depend on current state. Task admission and its audit/lineage commit before execution can start. For a running task the first stop request determines the terminal state. The engine drains outstanding reads and settles model usage before reporting it. Scoped retrieval runs in a thread. SQLite event writes still run synchronously and queue wait precedes the execution deadline. [Audit evidence](AUDIT_REPORT.md)

If a supervised task exits before it can record a terminal state, readiness and new admissions fail with HTTP 503. A fresh process recovers unfinished records as interrupted. The Compose importer and application startup share the same exclusive volume lock. A pending restore marker guards publication of the database and workspace across interruption. [Recovery procedures](BACKUP_AND_RECOVERY.md)

## Dynamic Evaluation

The private Laboratory runs seeded cohorts through the existing model gateway or an explicitly selected OCI runtime. Its read-only projection feeds the administrator dashboard. [Execution and data flow](docs/DYNAMIC_EVALUATION.md)

## Distributed Relay

The optional PostgreSQL Coordinator arbitrates scoped worker leases, shared knowledge and published evaluation evidence. The workbench and private evaluator retain their local SQLite stores. [Distributed data flow](docs/DISTRIBUTED_RELAY.md)

## Shared RABEN Relay

A companion Relay pairs once to a pinned coordinator identity, uses separate member and worker credentials, and forwards explicitly scoped operations. Unsent transfers remain in the companion's private outbox. [RABEN enrollment](docs/RABEN_SHARED_RELAY.md)

## Hosted control plane

`backend/control_plane.py` mounts the shared Frontend and PostgreSQL-backed Coordinator without importing the local workbench, model gateway, or agent runtime. `relay_cluster/control_identity.py` holds independent named browser identities and project grants. `relay_cluster/worker.py` pulls authorized tasks and `relay_cluster/worker_tasks.py` dispatches them locally, including explicitly enabled adaptive workflows. PostgreSQL leases and authentication state survive function replacement. [Deployment and topology](docs/VERCEL_CONTROL_PLANE.md)

`relay_cluster/queue.py` serializes daily token reservations with a transaction-level advisory lock. The Vercel runtime reads cluster policy with a limited database role. A Worker retries keepalive within a conservative lease deadline. Hosted browser tasks use one execution attempt, and the same submission key retrieves the same stored task.
