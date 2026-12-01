# Phase 8 checkpoint · 2026-12-01

| Item | Recorded state |
|---|---|
| Repository | RABEN-raz-ben/agents-system |
| Base | `dc4030bf1096e1937d38265b3459c8677d877716`, matched GitHub main at inspection. The Cloud checkout began clean. |
| Feature branch | `phase-8-engineering-foundation` |
| Environment | Codex Cloud, Debian 13, Linux x86_64, Python 3.12.14. |
| Actor | Codex authored the Phase 8 changes and ran the validations. Relay served requests and executed tasks inside the named fixture runs. |

## Starting point

The unmodified discovery command ran 307 tests. It passed 303, skipped the three opt-in execution-image tests and errored on the rendered vLLM weights mount. Compose 2.40.3 omits an explicitly false `create_host_path` option from the bind mapping. The revised test checks the target, bind type, read-only flag and effective setting. It renders a control with host-path creation enabled to prove the policy is present on the intended mount.

The native scheduler handled a one-time task, interval, replayed signed event and process restart. Native backup/restore preserved records across schema v5 → v6 and a rollback to v5. Both checks ran on the pristine base with synthetic state and Mock inference.

## Implementation checkpoint

The review branch contains the phases 8–14 contract, suite inventory, tracked-input guard, independent CI jobs and evidence runner. The protected evaluation, approval and production data boundaries continue to apply. Acceptance uses disposable stores, local projects and synthetic credentials. This phase adds no database migration or permission grant.

The verification checkpoint follows the implementation commit. Use the [contract](NEXT_ITERATION_CONTRACT.md), [gate commands](../TESTING.md) and [validation backlog](VALIDATION_BACKLOG.md) to reproduce a specific claim.
