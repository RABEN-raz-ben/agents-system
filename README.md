# Relay · Personal AI Workbench

A private, single-operator workbench for continuing project conversations and running bounded plans with local models. The default Mock provider runs on CPU and labels simulated responses.

Start in **Workspace**, choose a project and enter a goal in Hebrew or English. Relay saves the conversation and shows the plan, selected agents, progress, tool results and available artifacts. Project tools opens managed source, bounded terminal checks, downloads and private app controls when the broker is connected. The workspace summarizes recorded usage separately for tasks and conversations. [Phase 14 capability matrix](docs/PHASE14_ACCEPTANCE.md)

For installation, startup, shutdown, status, diagnostics and recovery, use the [installation and operations guide](DEPLOYMENT.md). The physical Ubuntu/NVIDIA server still requires commissioning. Rehearsals used disposable Codex Cloud services. [Current checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Security review](SECURITY.md) · [Model evaluation](docs/MODEL_EVALUATION.md)

The optional software engineering mode creates a design, source candidate and browser test plan from a natural-language request. A separate host broker builds and verifies the candidate in disposable network-disabled sandboxes. Completed runs expose the project ZIP, screenshot and a local preview for static sites. [Engineering setup and workflows](docs/ENGINEERING.md)

**Repository engineering** works on an existing managed Python project. In Conversations, choose Repository engineering, optionally select editable paths, and describe the change. Relay can inspect source, revise its plan and propose edits against frozen tests. The console streams progress and presents the diff for administrator adoption or rollback. The current Cloud evidence covers scripted decisions, browser interaction and recovery. [Supported projects and review flow](docs/REPOSITORY_ENGINEERING.md) · [Autonomous acceptance gate](docs/NEXT_ITERATION_STATUS.md)

In **Conversations → Development environment**, inspect the managed project, review its dependency lock and run a supported build, test, lint or temporary development server. The first full-stack profile uses Bottle, Python and browser JavaScript. Project-scoped approvals bind registry downloads to exact wheel hashes. [Supported profiles and package workflow](docs/DEVELOPMENT_ENVIRONMENTS.md)

In **Conversations → Managed application**, describe a database-backed application in English or Hebrew. Relay requests a typed design from the selected local model, checks it against SQLite, and presents it for administrator review. The supported profile delivers one collection with a dashboard, forms, search, filters, reader/editor login, REST endpoints and a downloadable offline release. A follow-up works from the approved schema. The tested Hebrew example uses scripted equipment designs. Autonomous CRM creation has an open model gate. [Operator guide](docs/MANAGED_APPLICATIONS.md) · [Cloud checkpoint](docs/NEXT_ITERATION_STATUS.md)

**Skills** lets administrators review and test versioned workflows and lets operators run them on the selected project. Compose steps for project summaries, indexed source status, local memory retrieval and text normalization. Conversations can select a skill from English or Hebrew trigger phrases. Schedules pin and recheck the exact version. [Skill management](docs/PROJECT_SKILLS.md)

The **Integrations** and **Research** pages let the administrator configure public web search, GitHub, HTTP services and reviewed MCP tools per project. An exact-action approval gates each invocation. Research checks source citations and saves the report to the project library. [Integration setup](docs/INTEGRATIONS.md)

**Project memory** records decisions, requirements, approved preferences and verified engineering lessons with provenance and revisions. Relay can retrieve opted-in records, compact older conversation turns and continue from existing checkpoints. The dashboard imports bounded documents and indexes managed source. [Project memory guide](docs/KNOWLEDGE.md) · [Hebrew dashboard](docs/project-memory-he.png)

**Scheduled workflows** starts disabled on a fresh or restored installation. After an administrator enables scheduling and authorizes a plan, it runs reviewed one-time, recurring and signed-event jobs in the background. Plans have fixed permissions and budgets, recover safe work from SQLite checkpoints, and leave receipts and alerts in the bilingual dashboard. [Schedule setup and controls](docs/AUTOMATIONS.md) · [Hebrew dashboard](docs/scheduled-workflows-he.png)

The **Laboratory** dashboard shows evidence-driven planning and routing experiments, regressions and proposals awaiting review. In the Phase 13 Cloud rehearsal the lab rejected a workflow regression, staged one specialist-routing candidate and restored the incumbent. [Controlled improvement guide](docs/GENERAL_IMPROVEMENT.md)

The separate **engineering laboratory** tracks benchmark cohorts, evaluates local model configurations, and prepares isolated software candidates with patch, evaluation and release evidence. Scheduled workflows can hand off a reviewed intent to an operator-configured worker. [Lab setup and release review](docs/LAB.md)

The Phase 7 audit records browser, local model, OCI, restore and public provider evidence alongside the remaining target gates. [Current status](STATUS.md) · [Independent audit](AUDIT_REPORT.md) · [Threat model](docs/THREAT_MODEL.md)

Development for phases 8–14 uses separate offline, browser, container and real-model gates. The Cloud checkpoint names the tested revision, who performed the work and which capabilities still need evidence. [Development contract](docs/NEXT_ITERATION_CONTRACT.md) · [Current Cloud results](docs/NEXT_ITERATION_STATUS.md)

## Install on a private server

Use the [Ubuntu 24.04 first-boot instructions](SERVER_SETUP.md) for the reviewed release, Mock acceptance, optional NVIDIA setup and private Tailscale access. The [migration guide](MIGRATION_GUIDE.md) includes an offline Git bundle path for this checkout and a rollback procedure. [Server acceptance steps](docs/SERVER_ACCEPTANCE.md) · [Model administration](MODEL_COMPATIBILITY.md) · [Benchmark and host diagnostics](BENCHMARK_GUIDE.md) · [Snapshots](BACKUP_AND_RECOVERY.md) · [Recovery](DISASTER_RECOVERY.md)

## Run locally

From this directory with Python 3.12 and its venv module installed:

```sh
./scripts/setup
./scripts/start
```

Open http://127.0.0.1:8780 and paste the value of OPERATOR_TOKEN from the generated local .env file. Use ADMIN_TOKEN for approvals. Role keys stay in browser memory until logout or reload. Use an authorized package source or stage the locked wheelhouse for offline setup.

## What you can do

From **Workspace**, select a project and start a goal. Automatic mode recognizes explicit requests such as “Build a responsive website”, “Create a database-backed app” and “בנה אפליקציה לניהול ציוד”. Delivery requests go through the same broker capability and approval checks as the corresponding explicit mode. Ordinary questions use the existing conversation planner. You can request a single specialist, independent specialists or a sequence of dependent steps. The plan shows the chosen roles, step status, acceptance criteria and any verification limits. Stop or resume eligible work and reopen a conversation to send a follow-up.

The task desk still supports explicit worker selection, the live execution tree and task follow-ups. Search or export saved knowledge, run a recipe, approve a file deletion and inspect usage. Hebrew RTL is the default. The language switch selects English.

![Phase 14 Hebrew workspace showing goal entry, project analytics and approvals with disposable Mock data](docs/validation/phase14/workspace-he.png)

[Hebrew conversation and completed workflow plan using Mock inference](docs/conversations-he.png)
[Hebrew research workspace and cited report from the Chrome fixture](docs/research-he.png)

[Legacy task desk screenshot](docs/workbench-he.png)

[Field Notes generated and tested by Relay in Phase 2](docs/field-notes-phase2.png)

The default CPU path needs no model files, GPU or paid credentials. Earlier hardware measurements are documented in [the historical hardware report](HARDWARE_REQUIREMENTS.md). Current-revision inference and GPU qualification are tracked in the [model evaluation report](docs/MODEL_EVALUATION.md). To use local weights, set MODEL_PROVIDER=local and MODEL_LOCAL_NAME to an installed model, start a trusted loopback inference server and restart Relay. The administrator can choose weights per role via MODEL_LOCAL_MODELS.

## Repository map

| Path | Responsibility |
|---|---|
| backend/conversations.py, backend/conversation_runs.py | Project/conversation API, live progress and checkpoint scheduler |
| backend, security | Legacy API, lifecycle, roles and ingress limits |
| orchestration, agents | Goal planning, verification, shared admission, legacy task engine and role definitions |
| orchestration/engineering.py, backend/engineering.py | Engineering strategy, project actions and administrator approval |
| execution | Unix broker, managed source and Git, constrained OCI, Chromium and delivery |
| models | Capability routing, adapters and model-call budget |
| memory/conversations.py, memory/continuity.py | Durable projects, transcripts, run checkpoints and extractive compaction |
| memory/knowledge.py, memory/hybrid.py, backend/project_memory.py | Versioned evidence, filtered hybrid retrieval and project memory API |
| memory/ingestion.py, execution/document_parser.py | Bounded text ingestion and networkless PDF and DOCX extraction |
| tools | Typed model-call receipts, scoped files and approvals |
| integrations, backend/integrations.py | Versioned adapters, public HTTPS gate, researcher, project administration and approvals |
| security/integration_vault.py | Owner-only credential storage and response redaction |
| integrations/recipes.py | Legacy project recipes and manual execution |
| automation, backend/automations.py | Reviewed schedules, time and webhook triggers, durable dispatch, scoped actions and notifications |
| lab | Separate evaluation ledger, benchmark fixtures, improvement proposals, isolated worktrees and review-bound releases |
| frontend/workspace.js, frontend | Bilingual overview, scoped navigation and task, conversation, approval and health screens |
| infrastructure/host, scripts/server-install, scripts/server_host.py | Ubuntu installer and systemd lifecycle |
| scripts/model_admin.py, scripts/check_server.py | Provision/select models and verify authenticated readiness or local inference |
| scripts/compose_state.py, scripts/archive.py | Move and verify private state |
| scripts/accept_*.py, docs/PLATFORM_ACCEPTANCE.md | Disposable acceptance rehearsals and capability matrix |
| monitoring, scripts/benchmark.py, scripts/evaluate.py | Host readings, load tests and model quality comparisons |
| tests | Offline component and API tests, plus a disposable Chrome E2E runner in tests/browser |

See the [API and extension guide](docs/EXTENDING.md), [architecture](ARCHITECTURE.md), [roadmap](ROADMAP.md), [current status](STATUS.md), [deployment](DEPLOYMENT.md), [test instructions](TESTING.md), [hardware planning](HARDWARE_REQUIREMENTS.md) and [security](SECURITY.md).
