# Relay · Personal AI Workbench

A private, single-operator workbench for continuing project conversations and running bounded plans with local models. The default Mock provider runs on CPU and labels simulated responses.

Operators and administrators land in a new chat and can send the first message immediately. Choose **Work tools → Workspace** for the project overview. **Back to chat** returns to the conversation and its unsent draft, even after viewing another project’s tools. Viewers land in the overview when available.

When a workbench request or run fails, the error dialog prepares a prompt for Codex with the screen, last observed action and available diagnostics. Review the prompt, select **Copy prompt**, then paste it into Codex. You can include the original error message after reviewing it for private details.

The built-in manager can generate up to 2,048 output tokens for a chat answer, subject to the remaining run budget.

Ordinary chat replies appear as the local model generates text. You can scroll back while the answer grows, refresh to recover it, or stop generation and keep the visible part. Replies that require an evidence or acceptance review appear after that check.

For Hebrew chat requests, Relay checks generated prose for joined Hebrew and Latin letters and asks the model to revise within the existing retry budget. Markdown code, web links and exact terms in the request are exempt.

![New Hebrew chat in Relay](docs/chat-home-he.png)

The bilingual **Workspace** brings recent project work, runtime health and usage, pending approvals, scheduled work, and lab reviews into one place. It links directly to saved chats and task evidence. [Platform acceptance](docs/PLATFORM_ACCEPTANCE.md)

In **Work tools → Workspace**, choose a project and enter a goal in Hebrew or English. Relay saves the conversation and shows the plan, selected agents, progress, tool results and available artifacts. Project tools opens managed source, bounded terminal checks, downloads and private app controls when the broker is connected. The workspace summarizes recorded usage separately for tasks and conversations. [Phase 14 capability matrix](docs/PHASE14_ACCEPTANCE.md)

For installation, startup, shutdown, status, diagnostics and recovery, use the [installation and operations guide](DEPLOYMENT.md). The physical Ubuntu/NVIDIA server still requires commissioning. Rehearsals used disposable Codex Cloud services. [Current checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Security review](SECURITY.md) · [Model evaluation](docs/MODEL_EVALUATION.md)

The local-model qualification gate checks four public task answers against the entire manager summary, verifies call accounting and pins the installed model before and after execution. The Cloud audit includes offline replay commands and the outstanding autonomous coding gate. [Engineering audit](docs/audits/2026-12-01-model-evidence/REPORT.md)

The optional software engineering mode creates a design, source candidate and browser test plan from a natural-language request. A separate host broker builds and verifies the candidate in disposable network-disabled sandboxes. Completed runs expose the project ZIP, screenshot and a local preview for static sites. [Engineering setup and workflows](docs/ENGINEERING.md)

**Repository engineering** works on an existing managed Python project. In Conversations, open Chat options, expand **Choose a specific mode**, choose Repository engineering, optionally select editable paths, and describe the change. Relay can inspect source, revise its plan and propose edits against frozen tests. The console streams progress and presents the diff for administrator adoption or rollback. The current Cloud evidence covers scripted decisions, browser interaction and recovery. [Supported projects and review flow](docs/REPOSITORY_ENGINEERING.md) · [Autonomous acceptance gate](docs/NEXT_ITERATION_STATUS.md)

In **Conversations → Projects → Project tools → Development environment**, inspect the managed project, review its dependency lock and run a supported build, test, lint or temporary development server. The first full-stack profile uses Bottle, Python and browser JavaScript. Project-scoped approvals bind registry downloads to exact wheel hashes. [Supported profiles and package workflow](docs/DEVELOPMENT_ENVIRONMENTS.md)

In the chat composer, open **Chat options → Choose a specific mode → Managed application** and describe a database-backed application in English or Hebrew. Relay requests a typed design from the selected local model, checks it against SQLite, and presents it for administrator review. The supported profile delivers one collection with a dashboard, forms, search, filters, reader/editor login, REST endpoints and a downloadable offline release. A follow-up works from the approved schema. The tested Hebrew example uses scripted equipment designs. Autonomous CRM creation has an open model gate. [Operator guide](docs/MANAGED_APPLICATIONS.md) · [Cloud checkpoint](docs/NEXT_ITERATION_STATUS.md)

**Skills** lets administrators review and test versioned workflows and lets operators run them on the selected project. Compose steps for project summaries, indexed source status, local memory retrieval and text normalization. Conversations can select a skill from English or Hebrew trigger phrases. Schedules pin and recheck the exact version. [Skill management](docs/PROJECT_SKILLS.md)

The **Integrations** and **Research** pages let the administrator configure public web search, GitHub, HTTP services and reviewed MCP tools per project. An exact-action approval gates each invocation. Research checks source citations and saves the report to the project library. [Integration setup](docs/INTEGRATIONS.md)

In **Automatic** chat, a question such as “What is the latest Python release?” or “מה מזג האוויר בחיפה?” can request a source check in the same conversation. In **Integrations → Search automatically when needed**, an administrator can approve future public searches for that project. Until then, each request waits for review. This covers questions such as “How many goals did Barcelona concede in their last game?” and short follow-ups to a completed public search. For supported football clubs, if search results are missing, unreadable or insufficient to verify the score, Relay checks the approved ESPN schedule for the latest completed match. Checks of URLs pasted into chat and searches through project-configured profiles wait for administrator approval. One line above the composer shows the provider or site Relay is reading. The reply has numbered citations. Open **Sources** below it to see page titles, domains and excerpts. A new project can search DuckDuckGo and read public HTTPS results without an API key or a predefined list of sites. Existing project Web settings take precedence. [Hebrew chat with sources expanded](docs/chat-research-sources-he.png)

Click **Save to memory** beside a message to recall it in later conversations in the same project. Its title, author and source are recorded automatically.

**Project memory** records decisions, requirements, approved preferences and verified engineering lessons with provenance and revisions. Relay can retrieve opted-in records, compact older conversation turns and continue from existing checkpoints. The dashboard imports bounded documents and indexes managed source. [Project memory guide](docs/KNOWLEDGE.md) · [Hebrew dashboard](docs/project-memory-he.png)

**Scheduled workflows** starts disabled on a fresh or restored installation. After an administrator enables scheduling and authorizes a plan, it runs reviewed one-time, recurring and signed-event jobs in the background. Plans have fixed permissions and budgets, recover safe work from SQLite checkpoints, and leave receipts and alerts in the bilingual dashboard. [Schedule setup and controls](docs/AUTOMATIONS.md) · [Hebrew dashboard](docs/scheduled-workflows-he.png)

The **Laboratory** dashboard shows evidence-driven planning and routing experiments, regressions and proposals awaiting review. In the Phase 13 Cloud rehearsal the lab rejected a workflow regression, staged one specialist-routing candidate and restored the incumbent. [Controlled improvement guide](docs/GENERAL_IMPROVEMENT.md)

The separate **engineering laboratory** tracks benchmark cohorts, evaluates local model configurations, and prepares isolated software candidates with patch, evaluation and release evidence. Scheduled workflows can hand off a reviewed intent to an operator-configured worker. [Lab setup and release review](docs/LAB.md)

The Phase 7 audit records browser, local model, OCI, restore and public provider evidence alongside the remaining target gates. [Current status](STATUS.md) · [Independent audit](AUDIT_REPORT.md) · [Threat model](docs/THREAT_MODEL.md)

Development for phases 8–14 uses separate offline, browser, container and real-model gates. The Cloud checkpoint names the tested revision, who performed the work and which capabilities still need evidence. [Development contract](docs/NEXT_ITERATION_CONTRACT.md) · [Current Cloud results](docs/NEXT_ITERATION_STATUS.md)

## Install on a private server

Use the [Ubuntu 24.04 first-boot instructions](SERVER_SETUP.md) for the reviewed release, Mock acceptance, optional NVIDIA setup and private Tailscale access. The [migration guide](MIGRATION_GUIDE.md) includes an offline Git bundle path for this checkout and a rollback procedure. [Server acceptance steps](docs/SERVER_ACCEPTANCE.md) · [Model administration](MODEL_COMPATIBILITY.md) · [Benchmark and host diagnostics](BENCHMARK_GUIDE.md) · [Snapshots](BACKUP_AND_RECOVERY.md) · [Recovery](DISASTER_RECOVERY.md)

## Run locally

To check whether an installed Ollama model can take the two-turn Hebrew CRM challenge, run the read-only preflight. Its receipt identifies the selected model, host prerequisites and the first blocker. [Managed CRM commands](docs/MODEL_EVALUATION.md#reproduce-a-managed-crm-acceptance-profile)

From this directory with Python 3.12 and its venv module installed:

```sh
./scripts/setup
./scripts/start
```

Open http://127.0.0.1:8780 and paste the value of OPERATOR_TOKEN from the generated local .env file. Use ADMIN_TOKEN for approvals. Role keys stay in browser memory until logout or reload. Use an authorized package source or stage the locked wheelhouse for offline setup.

## What you can do

Send a message in the default project or choose another project in the sidebar. The first message names the conversation. Enter sends and Shift+Enter starts a new line. New chat opens a draft. Reopen a thread from its project history to continue. Long histories include a filter for loaded conversations and dates for repeated titles. Drafts stay available while you navigate within the signed-in session.

From **Workspace**, select a project and start a goal. Automatic mode recognizes explicit requests such as “Build a responsive website”, “Create a database-backed app” and “בנה אפליקציה לניהול ציוד”. Delivery requests go through the same broker capability and approval checks as the corresponding explicit mode. Ordinary questions use the existing conversation planner. You can request a single specialist, independent specialists or a sequence of dependent steps. The plan shows the chosen roles, step status, acceptance criteria and any verification limits. Stop or resume eligible work and reopen a conversation to send a follow-up.

Select a passage in a Relay answer and choose **Reply to selection** (תגובה לקטע). A small editor opens beside the highlighted passage. Type your comment and choose **Done**, or click outside to keep it in your draft. The passage stays marked. Click or tap it to reopen its comment, or select another passage to add a separate reply. Removing a reply clears its mark. Sending clears the submitted marks. Each draft reply has **Edit** and **Remove** controls above the general message box. Send the comments together, with an optional message about the whole answer. [Hebrew example](docs/chat-quote-he.png)

The **Chat options** button shows the current depth. Open it and click the track, drag its handle in either direction, scroll, or use the arrow keys to choose Quick, Light, Medium (default), Deep, or High. This controls Relay’s execution plan and team size.

![Phase 14 Hebrew workspace showing goal entry, project analytics and approvals with disposable Mock data](docs/validation/phase14/workspace-he.png)

Automatic mode answers a simple question directly at every strength. “נתח את הנתונים” can go to one analyst. “סקור את הקוד ואז בדוק את התיקון” gives an engineer the code review and passes the result to quality assurance. Independent assignments can run in parallel. If the budget or team ceiling is tight, Relay combines work. The execution plan shows the chosen route, assigned team and each objective. Explicit build requests can select available engineering tools automatically. The advanced options also let you choose a route yourself. Starter prompts can be edited before sending. Live status and Stop are available while Relay works. Each turn shows your message, its execution plan, and then the answer. The plan stays in place when the answer arrives and when you reopen the chat. Sent messages have a copy button that appears on hover or keyboard focus and stays visible on touchscreens. Answers display formatted Markdown as they stream, including lists, tables and highlighted code. Code blocks keep their original indentation, use left-to-right layout, and have a copy button.

While Relay works, the composer shows current activity and any action required. A finished reply appears below its collapsed **Execution plan**, with the run outcome and verification status visible. Open any turn’s plan to inspect its steps and expand **Verification** to see which checks passed, failed or still need review. The screenshots show a synthetic saved run in the Hebrew interface. [Desktop](docs/chat-plan-he.png) · [Phone](docs/chat-plan-mobile-he.png)

**Work tools** groups daily project work, reusable tools and management. Use **Work templates** for tasks you want to repeat and **Scheduled workflows** for reviewed runs on a schedule. Hebrew RTL is the default. **Settings** controls language and appearance. Appearance follows the device unless you select light or dark. On phones and compact tablets the header offers one-touch access to the sidebar and a new chat. When a reply arrives while you read an older turn, use the down arrow to jump to it.

[Phone layout](docs/chat-mobile-he.png) · [Hebrew answer with highlighted Python](docs/chat-code-he.png) · [Hebrew workspace overview](docs/workspace-he.png) · [Completed conversation with Mock inference](docs/conversations-he.png) · [Hebrew research workspace and cited report from the Chrome fixture](docs/research-he.png)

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
| frontend/app.js, frontend/shell.js | Session, bilingual navigation, appearance, task desk and agent directory |
| frontend/conversations.js, frontend/chat.css | First message, project history, drafts, transcript, run stream and composer |
| frontend/chat-quotes.js, frontend/chat-passages.js | Selection action, draft replies, passage anchors and highlights |
| frontend/message-format.js, scripts/ui-format | Safe Markdown DOM rendering and reproducible offline syntax-highlighting bundle |
| frontend/workspace.js, frontend | Project overview and individual tool screens |
| infrastructure/host, scripts/server-install, scripts/server_host.py | Ubuntu installer and systemd lifecycle |
| scripts/model_admin.py, scripts/check_server.py | Provision/select models and verify authenticated readiness or local inference |
| scripts/compose_state.py, scripts/archive.py | Move and verify private state |
| scripts/accept_*.py, docs/PLATFORM_ACCEPTANCE.md | Disposable acceptance rehearsals and capability matrix |
| monitoring, scripts/benchmark.py, scripts/evaluate.py | Host readings, load tests and model quality comparisons |
| tests | Offline component and API tests, plus a disposable Chrome E2E runner in tests/browser |

See the [API and extension guide](docs/EXTENDING.md), [architecture](ARCHITECTURE.md), [roadmap](ROADMAP.md), [current status](STATUS.md), [deployment](DEPLOYMENT.md), [test instructions](TESTING.md), [hardware planning](HARDWARE_REQUIREMENTS.md) and [security](SECURITY.md).
