# Delivery order

| Phase | Exit gate |
|---|---|
| 0 · Survey | Inspect existing work, branch, runtimes and constraints |
| 1 · Foundation | Reproducible environment and local-only startup |
| 2 · Gateway | Mock and compatible HTTP adapters under shared limits |
| 3 · Orchestration | Manager, concurrent workers, bounded delegation and cancellation |
| 4 · Persistence | Durable tasks, recovery, scoped documents and retrieval |
| 5 · Permissions | Explicit tool allowlists and a bound, single-use sensitive action |
| 6 · Console | Authenticated operator flow in English and Hebrew |
| 7 · Specialists | Domain roles use the existing execution path |
| 8 · Operations | Access controls, telemetry, portable backup and restore |
| 9 · Verification | Offline regression suite and live browser/API acceptance |
| 10 · Server handover | Compose profiles, migration drill, quality and load benchmark |

After deployment, measure real workloads before adding a persistent worker queue, PostgreSQL/pgvector, scheduling or execution sandboxes. See STATUS.md for evidence and field validation.
