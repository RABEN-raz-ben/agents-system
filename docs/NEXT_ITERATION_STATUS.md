# Engineering checkpoint

## Phase 10 · 2026-12-01

The Cloud branch extends the Phase 9 checkpoint with reviewed package acquisition, a per-project dependency cache and registered development profiles. [Phase 10 acceptance criteria](DEVELOPMENT_ENVIRONMENTS.md) · [Validation procedures](../TESTING.md)

## Historical Phase 9 · 2026-12-01

The implementation was tested on the Cloud feature branch `phase-9-iterative-engineering` at `3bad870e3477bf5af1b4a1b0fd96208af8a3e2c6`. Its parent is the clean unpublished Phase 8 checkpoint `866d130bafe39dec2f7143a29390b246de06ef1f`. GitHub main remained at `dc4030bf1096e1937d38265b3459c8677d877716` at inspection. Codex authored the implementation, prepared the fixtures and ran these checks on Debian 13 x86_64 with Python 3.12.14. The review checkpoint adds sanitized evidence after the tested implementation. [Acceptance criteria and operator guide](REPOSITORY_ENGINEERING.md)

| Capability | Status | Observed outcome |
|---|---|---|
| Continuous execution, dynamic plans and model-role selection | VERIFIED | With deterministic decisions, the API and controller progressed through source inspection, plan changes, actions, check observations, repair and review. Strategy tests chose direct, specialist and multi-role routes as scope and budgets changed. Actual routing quality remains open. [Unit](validation/phase9/unit.json) · [Workflow](validation/phase9/repository-fixture.json) |
| Project exploration, context selection and persistent instructions | VERIFIED | Bounded source reads, text and symbol search, local import and manifest summaries, recent context and root project guidance reached the controller. The browser saved instructions with a version check. Hostile content proposing publication could not invoke it. [Integration](validation/phase9/integration.json) · [Browser](validation/phase9/browser.json) |
| Validated tool calls, edits, diff inspection and conflict detection | VERIFIED | Exact multi-file edits preserved unrelated bytes. Duplicate matches, forbidden operations, unavailable checks and stale revisions were rejected. A user edit while the model was waiting survived. Durable dispatch/result receipts bind operations and revisions. [Integration](validation/phase9/integration.json) |
| Project terminal dispatch and iterative debugging | VERIFIED | The actual Unix broker staged owner tests and issued a fixed unittest command to a simulated sandbox. The controller received failing counts and bounded diagnostics and prepared a corrected candidate. Real isolated execution on this Cloud engine remains BLOCKED. [Workflow](validation/phase9/repository-fixture.json) · [OCI](validation/phase9/oci.json) |
| Adaptive budgets, repeat detection and progress | VERIFIED | Token reservations, model attempts, tool actions, time, prompt/checkpoint bytes and repairs have enforced ceilings. Duplicate actions, repeated candidates and incomplete review stop the run. The browser rendered completed checks, failure and remaining work. [Unit](validation/phase9/unit.json) · [Browser](validation/phase9/browser.json) |
| Checkpoint recovery, cancellation and multi-stage continuation | VERIFIED | A scripted run resumed from its saved partial candidate with consumed budget intact, completed review and continued on the adopted revision. Real process death during adoption and rollback triggered journal recovery before subsequent reads. [Integration](validation/phase9/integration.json) |
| Administrator adoption and rollback | VERIFIED | The administrator reviewed an exact diff and approved a revision-bound operation. Replay, mismatched dependencies, stale user edits and truncated diffs were denied. Follow-on changes began from the adopted source. [Integration](validation/phase9/integration.json) · [Browser](validation/phase9/browser.json) |
| Historical defect reproduction | VERIFIED | Codex ran the trusted parser on two pinned historical commits. The old version accepted one of three fence forms and the existing fix accepted all three. A separate scripted API run exercised a candidate repair against the extracted branch. [Historical revisions](validation/phase9/history.json) · [Workflow](validation/phase9/repository-fixture.json) |
| Autonomous multi-file repair, historical defect diagnosis and coordinated feature quality | BLOCKED | No installed approved loopback model was available. The execution engine lacks cgroup enforcement. The gate made zero inference calls. On a qualifying Cloud host, require model-authored changes, original failures observed during repair, immutable checks, independent grades and zero external spend. [Model prerequisites](validation/phase9/repository-model.json) · [Cloud rerun](../TESTING.md) |
| Long-duration operation and collaboration quality at target capacity | IMPLEMENTED_NOT_VERIFIED | Durable bounded iterations and approval-separated revisions exist. Sustained latency, recovery and role effectiveness on a representative engineering task still need measurements on the qualified Cloud host. [Backlog](VALIDATION_BACKLOG.md) |

### Regression results

The original 318 offline tests passed before editing. On the tested revision, 56 unit checks and 304 integration checks passed with zero skips. The six repository workflow scenarios are included in the integration count. Chromium passed all six console flows. The app-container persistence and restore gate passed on Docker 29.9.2 and Compose 2.40.3. The execution-image gate refused this rootless Docker runtime (cgroup v2 driver `none`, memory, swap, CPU quota and PID controllers unavailable). [Baseline](validation/phase9/base.json) · [Container](validation/phase9/container.json) · [OCI](validation/phase9/oci.json) · [Host capability readings](validation/phase9/host-checks.json)

During development the workflow exposed a source-only versus source-and-dependency fingerprint mismatch. The first aggregate browser run also exposed a hidden repository control sharing a selector with legacy console evidence. Both paths were corrected and retested with the original assertions. An in-progress offline run also caught a static-discovery fixture failing eligibility. The finalized fixture exercised the original two-case inventory and rejected a reported count of one or three. [Intermediate offline failure](validation/phase9/development-offline-failure.json) Independent review tightened the quality gate to check exact integer types, outcomes before and after the follow-on feature, and agent-visible failure evidence. [Intermediate browser failure](validation/phase9/development-browser-failure.json) · [Final browser run](validation/phase9/browser.json)

### Readiness for Phase 10

Phase 10 engineering can begin on the verified API, controller, broker protocol and approval paths. Start from this feature branch and reproduce `.venv/bin/python -m scripts.test_offline all`. The new private broker adoption journal lives beside each managed tree. The application reuses the existing conversation store without a schema migration. Prior phases' existing project data and original engineering mode remain supported. For real execution, rerun the OCI gate first on an enforcing Codex Cloud engine, then run the model gate with installed authorized weights. The earlier cross-language retrieval failure and target-host gates remain open. Publication, merging, real provider spend and deployment remain operator decisions. [Development contract](NEXT_ITERATION_CONTRACT.md) · [Validation backlog](VALIDATION_BACKLOG.md)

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
