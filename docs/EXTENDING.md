# Extend the workbench

## Agents and model selection

Built-in roles are in agents/profiles.json. Install trusted additional profiles as a JSON array in a private file and set WORKBENCH_AGENT_PROFILES to its absolute path. Restart the native service. In Compose, mount the file read-only and set the variable to its in-container path through a local override. The loader validates unique IDs, delegate references, report caps and the supported query capability. User input and model output cannot register roles.

```json
[{
  "id": "editor",
  "label": "Editor",
  "role": "Edit the supplied text for clarity and flag ambiguous claims.",
  "keywords": ["edit", "עריכה"],
  "tools": ["memory.search"],
  "delegates": ["quality_assurance"],
  "model": "editor",
  "max_output_tokens": 512
}]
```

Each worker returns a validated JSON report with a summary, findings and limitations. A trusted profile's model field is its routing key. The environment uses literal KEY=value lines, including unquoted JSON maps. In this example both weights must already be installed locally.

```dotenv
MODEL_PROVIDER=local
MODEL_LOCAL_NAME=qwen2.5:7b
MODEL_LOCAL_MODELS={"manager":"qwen2.5:14b","editor":"qwen2.5:7b"}
MODEL_ROUTES={"quality_assurance":"local"}
MODEL_FALLBACK=
```

The registry provides eight specialists alongside the manager. Research and memory retrieve bounded shared project evidence, the software engineer proposes code changes, DevOps proposes operating procedures, the analyst reasons about supplied data, the security reviewer checks defensive controls, QA examines results, and the automation specialist drafts procedures. Their actions are advisory. Only registered host code can invoke a capability. A new tool needs typed arguments, a trusted allowlist, its own resource budget and tests for denials. Agent-owned notes are stored and can be retrieved by a scoped caller; multi-agent tasks use shared notes for all forwarded reports.

## API entry points

The authenticated OpenAPI schema lives at /api/schema and uses the role key as a Bearer token. Use the same JSON API as the console. This sample reads the operator key locally and submits a project task.

```python
import os
import httpx
from scripts.config import load_env

load_env()
with httpx.Client(base_url="http://127.0.0.1:8780", trust_env=False,
                  headers={"Authorization": "Bearer " + os.environ["OPERATOR_TOKEN"]}) as client:
    created = client.post("/api/tasks", json={
        "project": "lab", "prompt": "Compare two local backup strategies.",
        "workers": ["research", "software_engineer"]
    })
    created.raise_for_status()
    task_id = created.json()["id"]
    print(client.get(f"/api/tasks/{task_id}").json()["status"])
```

| Resource | Entry point |
|---|---|
| Submit, inspect, cancel or continue a task | /api/tasks and /api/tasks/{id} with /cancel, /followup, /events |
| Keyset-paged history, export and confirmed terminal deletion | /api/projects/{project}/history |
| Document and note CRUD, filtered search, export | /api/projects/{project}/knowledge and /export |
| Create/read project files or request deletion | /api/projects/{project}/files |
| Review bound approvals, inspect audit log | /api/approvals and /api/audit |
| Save, update, invoke and delete local task recipes | /api/projects/{project}/recipes |
| Inspect models, roles and resource measurements | /api/session, /api/agents, /api/metrics |

A recipe can be invoked by its generated host CLI command. Scheduling frequency belongs to the owner's crontab. API keys, Shell, Git, Docker, general outbound HTTP, MCP dispatch and an arbitrary-code runner are outside the agent tool catalog.

The knowledge list accepts `limit` (1–100, default 100) and `offset` (0–256). It orders by most recent update with the item ID as a tie breaker. With a nonblank `q`, the endpoint returns up to 20 ranked matches and requires an offset of zero. File deletion decisions require a JSON boolean in `approve`. A denied or malformed decision leaves a pending approval available for an explicit administrator decision.
