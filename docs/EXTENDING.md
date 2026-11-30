# Extend the workbench

## Agents and model selection

Built-in roles are in `agents/profiles.json`. Install trusted additional profiles in a private file and set `WORKBENCH_AGENT_PROFILES` to its absolute path. Restart the native service. In Compose, mount the file read-only and set the variable to its in-container path through a local override. The version 1 manifest below and existing plain arrays are accepted. The loader validates unique IDs, delegate references, report caps and the supported query capability. User input and model output cannot register roles.

```json
{"version": 1, "agents": [{
  "id": "editor",
  "label": "Editor",
  "role": "Edit the supplied text for clarity and flag ambiguous claims.",
  "keywords": ["edit", "עריכה"],
  "tools": ["memory.search"],
  "delegates": ["quality_assurance"],
  "model": "editor",
  "max_output_tokens": 512
}]}
```

Legacy workers return validated JSON reports with a summary, findings and limitations. Conversation steps store attributed answer text and verification details. A trusted profile's `model` field is its routing key. The environment uses literal `KEY=value` lines, including unquoted JSON maps. In this example both weights must already be installed locally.

```dotenv
MODEL_PROVIDER=local
MODEL_LOCAL_NAME=qwen2.5:7b
MODEL_LOCAL_MODELS={"manager":"qwen2.5:14b","editor":"qwen2.5:7b"}
MODEL_ROUTES={"quality_assurance":"local"}
MODEL_FALLBACK=
```

Conversation routing can use a host-defined model catalog. The memory limit is per candidate and reflects the host operator's estimates. Provider limits still govern total residency and concurrency. Availability can be disabled in the manifest. A failed local route temporarily loses eligibility and the gateway may use another eligible candidate. The fixed routing above still works with an empty catalog.

```dotenv
MODEL_LOCAL_CATALOG={"version":1,"models":[{"name":"qwen2.5:7b","capabilities":["conversation","analysis","structured","synthesis"],"context_tokens":4096,"quality":70,"latency_ms":5000,"memory_mib":6000,"available":true}]}
MODEL_LOCAL_MAX_MEMORY_MIB=8000
```

Set context to the inference server's actual limit and measure quality, latency and memory for the intended prompts. The router uses a conservative input reservation. Legacy task requests retain their fixed routes.

The registry provides eight specialists alongside the manager. Their actions are advisory. Only registered host code can invoke a capability. Agent-owned notes can be retrieved by a scoped caller. Model-invoked search is restricted to shared notes.

## Versioned contracts

`GET /api/extensions` describes the installed profile, strategy, model adapter, recipe and tool contracts. Host code composes the adapters. Version 1 has no uploaded or remotely loaded executable extensions. The owning seams are `agents`, `models/gateway.py`, `tools/registry.py`, `integrations/recipes.py` and `orchestration/goals.py`. A strategy stores its version with the plan and validates the graph and grants again on resume. A change to stored meanings needs a compatibility reader or an explicit migration. For a new adapter or integration, define its network boundary, limits and failure behavior before registration.

The accepted model tool call is a JSON object with `version`, `id`, `name` and `arguments`. For `memory.search`, the only model argument is a bounded `query`. Application code independently supplies the agent, project and granted capabilities. A receipt carries the protocol version, receipt ID, call ID, tool, status, result or a typed error. An event records the safe receipt metadata. Add a schema, output projection, budget and denial tests before registering a capability. Writes require an explicit approval and replay contract before they can enter a resumable strategy.

The engineering strategy uses a separate versioned Unix broker contract. Models propose source and browser expectations. Trusted code attaches revision digests, validates requests and selects the sandbox command profile. The broker owns managed Git, artifact tickets and wheel approvals. [Operation and extension boundaries](ENGINEERING.md)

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
| List or create saved projects | /api/projects and /api/projects/{project} |
| List or create conversations within a project | /api/projects/{project}/conversations |
| Read a transcript or send an instruction | /api/projects/{project}/conversations/{conversation} and /messages |
| Inspect, cancel or resume a run | Conversation path followed by /runs/{run} and optional /cancel or /resume |
| Read or stream persisted run progress | Run path followed by /events or /stream |
| Keyset-paged history, export and confirmed terminal deletion | /api/projects/{project}/history |
| Document and note CRUD, filtered search, export | /api/projects/{project}/knowledge and /export |
| Create/read project files or request deletion | /api/projects/{project}/files |
| Review bound approvals, inspect audit log | /api/approvals and /api/audit |
| Save, update, invoke and delete local task recipes | /api/projects/{project}/recipes |
| Inspect models, roles, extensions and resource measurements | /api/session, /api/agents, /api/extensions, /api/metrics |

Create a project with `id` and `title`, create a conversation with `title`, and submit `prompt` with optional `mode`. Supported mode values are `auto`, `direct`, `specialist`, `multi_agent` and `workflow`. Use the plan's effective mode to see any capacity-driven change. Project lists use `after` with the last project ID. Conversation lists use `before` with the last conversation ID. A transcript page returns `next_cursor` for earlier messages. Run events and Server-Sent Events use `after` with the last integer event ID. For browser streams, use `fetch` with the Authorization header. A stream can close while the run continues. Reconnect using the last received cursor or use the run snapshot. Conversation access requires an operator or admin key.

A recipe can be invoked by its generated host CLI command. Scheduling frequency belongs to the owner's crontab. Saved recipe payloads use version 1. Existing unversioned payloads retain their behavior and unsupported versions are rejected before execution. API keys, Shell, Git, Docker, general outbound HTTP, MCP dispatch and an arbitrary-code runner are outside the agent tool catalog.

The knowledge list accepts `limit` (1–100, default 100) and `offset` (0–256). It orders by most recent update with the item ID as a tie breaker. With a nonblank `q`, the endpoint returns up to 20 ranked matches and requires an offset of zero. File deletion decisions require a JSON boolean in `approve`. A denied or malformed decision leaves a pending approval available for an explicit administrator decision.

## Integration SDK v1

Create a host-reviewed Python adapter in a separate package. A configuration factory returns an object implementing the `Provider` protocol from `integrations.sdk`. It exposes a dictionary of named `Capability` values and implements `async invoke(name, args, *, credential, transport)`. Supply the factory to `create_app(env, integration_providers={"my-adapter": build_adapter})` in a trusted ASGI bootstrap. The UI and API discover the registered kind without changes. Install a project profile through the administrator UI, with configuration validated by the factory. Deploy the same bootstrap on a restore target that needs those profiles.

```python
from integrations.sdk import Capability, IntegrationError

EMPTY = {"type": "object", "additionalProperties": False}
STATUS = {
    "type": "object",
    "properties": {"version": {"type": "string", "maxLength": 24}},
    "required": ["version"],
    "additionalProperties": False,
}

class LocalVersion:
    def __init__(self, config):
        if config:
            raise IntegrationError("invalid_config", "This adapter takes no settings")
        self.capabilities = {
            "version": Capability("version", "Read adapter version", EMPTY, STATUS,
                                  destinations=("local adapter",), timeout=2, max_bytes=256)
        }

    async def invoke(self, name, args, *, credential, transport):
        return {"version": "1.0"}
```

Declare bounded schemas, side effects, destination scope, time and output size on every capability. The v1 schema subset supports typed objects, arrays and scalars, required properties, additional properties, simple bounds, enumerations and constants. Complex MCP schemas use a stricter reviewed intersection. Use an `approval_targets(name, args)` method to expose the HTTP method, exact resolved path and reviewed destination before approval when they depend on arguments. Preserve the original approved host allowlist when invoking the HTTPS gate. The full invocation arguments are stored separately for review.

External calls go through the provided `PublicHTTP` transport. Use the capability's configured host allowlist, fixed method and documented path. Set byte and time ceilings. Use the supplied project credential only in the expected authentication header and only for its origin. Keep descriptions, settings, arguments and responses free of secrets. Return typed outputs and raise bounded `IntegrationError` codes. Add fixture tests for denied destinations, credentials, effects and schema mismatch. Treat all provider output as untrusted data.

Registration is a host-code deployment decision. A factory runs inside the trusted ASGI process. Use reviewed owner-installed packages, keep package provisioning outside the web API and bump the SDK version for breaking contracts. Models, MCP tool metadata, repository instructions and web content have no adapter registration authority. [Operator configuration](INTEGRATIONS.md) · [MCP](MCP.md)
