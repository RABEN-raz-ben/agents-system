# Personal AI Workbench

A private, single-operator workbench for assigning tasks to a manager and a bounded team of specialists. The default model is deterministic and runs entirely on CPU.

## Run locally

From this directory with Python 3.12 and its venv module installed:

```sh
./scripts/setup
./scripts/start
```

Open http://127.0.0.1:8780 and paste the value of OPERATOR_TOKEN from the generated local .env file. Use ADMIN_TOKEN for approvals. Role keys stay in browser memory until logout or reload. The initial package installation requires internet access.

## Repository map

| Path | Responsibility |
|---|---|
| backend, security | HTTP API, lifecycle, roles and ingress limits |
| orchestration, agents | Task planning, execution and role definitions |
| models | Routing, adapters and per-task budget |
| memory, tools | SQLite, retrieval, scoped files and approvals |
| frontend | Dependency-free bilingual operator console |
| infrastructure, scripts, monitoring | Deployment, diagnostics and operations |
| tests | Offline component and API acceptance tests |

See [architecture](ARCHITECTURE.md), [decision record](DECISIONS.md), [current status](STATUS.md), [deployment](DEPLOYMENT.md), [test instructions](TESTING.md), [hardware planning](HARDWARE_REQUIREMENTS.md) and [security](SECURITY.md).
