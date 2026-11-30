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
