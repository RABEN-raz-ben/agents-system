# Engineering checkpoint

## Phase 9 · 2026-12-01

The Cloud feature branch adds iterative repository engineering against the unpublished Phase 8 checkpoint. The acceptance criteria, reproduction commands and outstanding runtime prerequisites are recorded in the [operator guide](REPOSITORY_ENGINEERING.md), [testing guide](../TESTING.md) and [validation backlog](VALIDATION_BACKLOG.md). The review checkpoint below will identify the tested source revision and sanitized receipts.

## Historical Phase 8 checkpoint · 2026-12-01

| Item | Recorded state |
|---|---|
| Repository | RABEN-raz-ben/agents-system |
| Base | `dc4030bf1096e1937d38265b3459c8677d877716`, matched GitHub main at inspection. The Cloud checkout began clean. |
| Tested implementation | `48c6356f10679b294534100c5321244f0cb555a6`. All six tier receipts record a clean worktree before and after execution or preflight. This subsequent checkpoint adds documentation and sanitized evidence. |
| Feature branch | `phase-8-engineering-foundation` |
| Environment | Codex Cloud, Debian 13, Linux x86_64, Python 3.12.14. |
| Actor | Codex authored the Phase 8 changes and ran the validations. Relay served requests and executed tasks inside the named fixture runs. |

## Starting point

The unmodified discovery command ran 307 tests. It passed 303, skipped the three opt-in execution-image tests and errored on the rendered vLLM weights mount. Compose 2.40.3 omits an explicitly false `create_host_path` option from the bind mapping. The revised test checks the target, bind type, read-only flag and effective setting. It renders a control with host-path creation enabled to prove the policy is present on the intended mount.

The native scheduler handled a one-time task, interval, replayed signed event and process restart. Native backup/restore preserved records across schema v5 → v6 and a rollback to v5. Both checks passed on the pristine base and on the implementation with synthetic state and Mock inference. In disposable copies the corrected mount test rejected both enabling host-path creation and removing the bind policy. [Original discovery and native checks](validation/phase8/base.json) · [Native checks after implementation](validation/phase8/native.json)

## Implementation checkpoint

The review branch contains the phases 8–14 contract, suite inventory, tracked-input guard, independent CI jobs and evidence runner. The protected evaluation, approval and production data boundaries continue to apply. Acceptance uses disposable stores, local projects and synthetic credentials. This phase adds no database migration or permission grant.

## Results by capability

| Capability and scope | Status | Observation |
|---|---|---|
| Lightweight unit checks | VERIFIED | 36/36, zero skips. Coverage includes classification, safe receipt publication, explicit model opt-in and failure accounting. [Unit receipt](validation/phase8/unit.json) |
| Integration, API, SQLite, local processes and transport fixtures | VERIFIED | 282/282, zero skips. The original discovery command now runs 321 tests with 318 passes and three opt-in OCI skips. [Integration receipt](validation/phase8/integration.json) · [Discovery and host checks](validation/phase8/host-checks.json) |
| Bilingual workspace in a real browser | VERIFIED | All five flows passed with Chromium 156.0.8078.79 and Playwright CLI 0.1.25 against the loopback app, using Mock generation and fixture egress. [Browser receipt](validation/phase8/browser.json) |
| Compose installation and recovery | VERIFIED | Docker 29.9.2 and Compose 2.40.3 rendered both limit configurations, verified a Mock task digest after replacement, rejected an occupied restore destination, and verified the restored task and file on both the fresh volume and rollback source. The receipt pins the Linux app image. [Container receipt](validation/phase8/container.json) |
| Bounded task admission and trigger deduplication | VERIFIED | On the base, 24 simultaneous submissions admitted six and rejected 18. All 32 repeated triggers shared one run, and all slots drained after one cancellation and five expected timeouts. [ASGI pressure receipt](validation/phase8/asgi-pressure.json) |
| Same-language lexical retrieval | VERIFIED | Lexical and reranked retrieval each placed the expected document first for all six English and six Hebrew queries on the public base cohort. [Retrieval scores](validation/phase8/lexical-retrieval.json) |
| Cross-language lexical retrieval | FAILED | Both modes missed the expected document in the top three for all four cross-language queries. The benchmark process completed successfully. Its per-query scores determine this quality result. [Retrieval scores](validation/phase8/lexical-retrieval.json) |
| Dependency, input and installer checks | VERIFIED | Dependency consistency, the tracked-input guard, actionlint 1.7.7 and all four installer dry runs passed. [Host checks](validation/phase8/host-checks.json) |
| GitHub-hosted push and PR workflow | IMPLEMENTED_NOT_VERIFIED | The workflow is configured and linted. The branch is local to Cloud. An authorized push and PR can supply Actions run IDs, job conclusions and downloadable receipts. [Workflow](../.github/workflows/checks.yml) |
| Execution-image isolation, PDF/DOCX parsing and lab candidate execution | BLOCKED | The immutable execution image built. Rootless Docker reports cgroup v2 with driver `none` and lacks memory, swap, CPU-quota and PID enforcement. The broker refused execution. Three tests await an enforcing Cloud engine. [OCI preflight](validation/phase8/oci.json) · [Controller readings](validation/phase8/host-checks.json) |
| Real-model task accuracy and autonomous engineering | BLOCKED | The loopback inventory had no available installed `qwen2.5:7b`. The gate made zero inference calls. Model-generated patch and artifact quality remain open. Phase 7's dynamic SQLite generation criterion last failed and still needs a qualified rerun. [Model preflight](validation/phase8/real-model.json) · [Prior acceptance](PLATFORM_ACCEPTANCE.md) |
| Systemd unit and target commissioning | BLOCKED | This Cloud executor has a read-only `/run/systemd` and lacks the host Docker unit. GPU capacity, target-host operation, private access and independent backup media still need their specified test environments. [Host checks](validation/phase8/host-checks.json) · [Server acceptance](SERVER_ACCEPTANCE.md) |

## Phase 9 readiness

**Ready for Phase 9 engineering on the review branch.** Start from this checkpoint, record Phase 9's requested capability and measurable exit gate, and reproduce the offline baseline with `.venv/bin/python -m scripts.test_offline all`. The current evidence supports changes that rely on the verified API, scheduler, browser and recovery paths at the scopes above.

For work that depends on broker isolation, rerun the OCI gate on a Cloud daemon with enforced limits. For autonomous model work, use existing approved local weights and independently grade Relay's output. Keep both quality failures visible until the same criteria pass. The backlog covers the target deployment, protected dataset, live-provider and architectural measurements needed before expanding those scopes. The operator retains the decisions to publish, merge or deploy. [Development contract](NEXT_ITERATION_CONTRACT.md) · [Gate commands](../TESTING.md) · [Validation backlog](VALIDATION_BACKLOG.md)
