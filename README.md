# Relay · Personal AI Workbench

A private, single-operator workbench for assigning tasks to a manager and a bounded team of specialists. The default model is deterministic and runs entirely on CPU.

The independent audit verified the local task lifecycle, Chrome console and complete Docker restore. The local model still gives incorrect manager summaries, and deployment on the target server awaits acceptance. [Findings, evidence and remaining risks](AUDIT_REPORT.md)

## Install on a private server

Use the [Ubuntu 24.04 first-boot instructions](SERVER_SETUP.md) for the reviewed release, Mock acceptance, optional NVIDIA setup and private Tailscale access. The [migration guide](MIGRATION_GUIDE.md) includes an offline Git bundle path for this checkout and a rollback procedure. [Model administration](MODEL_COMPATIBILITY.md) · [Benchmark and host diagnostics](BENCHMARK_GUIDE.md) · [Snapshots](BACKUP_AND_RECOVERY.md) · [Recovery](DISASTER_RECOVERY.md)

## Run locally

From this directory with Python 3.12 and its venv module installed:

```sh
./scripts/setup
./scripts/start
```

Open http://127.0.0.1:8780 and paste the value of OPERATOR_TOKEN from the generated local .env file. Use ADMIN_TOKEN for approvals. Role keys stay in browser memory until logout or reload. The initial package installation requires internet access.

## What you can do

Send a message to the manager, select workers or use automatic assignment, inspect the live execution tree, cancel a task and continue the conversation after completion. Search or export saved knowledge, run a saved automation, approve a file deletion and inspect actual usage. Hebrew RTL is the default; the language switch selects English.

![Hebrew task desk after a completed local Mock run](docs/workbench-he.png)

The default CPU path needs no model files, GPU or paid credentials. A real local Qwen run and a separate comparison of task quality are documented in [the hardware and benchmark report](HARDWARE_REQUIREMENTS.md). To use local weights, set MODEL_PROVIDER=local and MODEL_LOCAL_NAME to an installed model, start a trusted loopback inference server and restart Relay. The administrator can choose weights per role via MODEL_LOCAL_MODELS.

## Repository map

| Path | Responsibility |
|---|---|
| backend, security | HTTP API, lifecycle, roles and ingress limits |
| orchestration, agents | Task planning, execution and role definitions |
| models | Routing, adapters and per-task budget |
| memory, tools | SQLite, retrieval, scoped files and approvals |
| integrations | Project recipes and a CLI for owner-managed scheduling |
| frontend | Dependency-free bilingual operator console |
| infrastructure/host, scripts/server-install, scripts/server_host.py | Ubuntu installer and systemd lifecycle |
| scripts/model_admin.py, scripts/check_server.py | Provision/select models and verify authenticated readiness or local inference |
| scripts/compose_state.py, scripts/archive.py | Move and verify private state |
| monitoring, scripts/benchmark.py, scripts/evaluate.py | Host readings, load tests and model quality comparisons |
| tests | Offline component and API tests, plus a disposable Chrome E2E runner in tests/browser |

See the [API and extension guide](docs/EXTENDING.md), [architecture](ARCHITECTURE.md), [decision record](DECISIONS.md), [current status](STATUS.md), [deployment](DEPLOYMENT.md), [test instructions](TESTING.md), [hardware planning](HARDWARE_REQUIREMENTS.md) and [security](SECURITY.md).
