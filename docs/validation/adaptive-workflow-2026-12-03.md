# Adaptive workflow validation · 2026-12-03

The feature starts at `2ee1d53dfce28183ffc22fd85346a2a1979f4e16`. Codex authored the implementation; Relay executed the fixture and loopback model runs. Case assertions and the smoke scorer are separate from the proposed plans.

## Baseline CI

[Run 47155147289](https://github.com/RABEN-raz-ben/agents-system/actions/runs/47155147289) recorded 256 Unit tests with 3 skips and 743 Integration tests with 27 skips. Both lanes recorded zero errors and zero failed assertions. The runner rejects skips. The Unit skips were the enforcing-image probes. Integration attempted PostgreSQL-dependent and opt-in local-model cases before provisioning their prerequisites. Browser passed with Chrome 158. The Compose gate failed and the baseline receipt retained only the exit status. Independently, the application factory imports the Coordinator package on startup while the base image omits it from both its build context and image. The revision adds the source, retains the strict offline assertions, provisions disposable PostgreSQL before Integration and runs actual OCI probes in their own gate.

A packaging reproduction using the base image's copied source directories failed to create the backend factory with `ModuleNotFoundError: No module named 'relay_cluster'`. Adding the Coordinator runtime sources to the image passed the same factory check and the hosted container persistence and restore gate. The first hosted OCI attempt built the image and was blocked by the enforcing-engine preflight. The OCI job now provisions a dedicated rootless Docker instance with delegated cgroup v2 controllers, preserving the existing enforcement checks. [Initial OCI receipt](https://github.com/RABEN-raz-ben/agents-system/actions/runs/47162321493) · [Docker rootless resource limits](https://docs.docker.com/engine/security/rootless/tips/#limiting-resources)

The feature's Linux integration receipt identified an exact-tree Git hook fixture still expecting the pre-PostgreSQL command. The assertion continued to check the selected Git tree, credential removal and the broken revision. A separate branch run reported a concurrent open error. A two-connection SQLite probe reproduced a transient lock during conversion to WAL. The conversion now retries only SQLite lock errors within a bounded interval. Five focused Linux tests covered the hook and first-open cases after the fixes. [Integration diagnostic and passing OCI gate](https://github.com/RABEN-raz-ben/agents-system/actions/runs/47163348959)

The configured Codex Cloud environment was listed by the desktop connector. The current Cloud CLI returned `environment not found` for its saved identifier and display name. Hosted GitHub Actions is the Linux verification path for the review revision.

## Local and transport evidence

The macOS offline run with disposable PostgreSQL ran 1,028 tests and recorded 1,004 passes, 11 failures and 13 errors. The failed cases are the platform-dependent managed-process and native resource-limit lanes already documented at the [baseline checkpoint](vercel-control-plane-2026-12-03.md). The standalone candidate Unit lane passed 274 checks with zero skips. Linux CI is the release gate.

- Conversation tests exercise graph selection, one agent, parallel joins, durable restart, failure repair, permission fallback and stopping on a stalled dependency. The fixture model uses the production gateway interface. [Conversation tests](../../tests/test_dynamic_conversation.py)
- The graph suite exercises invalid cycles and grant escalation, duplicates, sorted dependencies, conditional branches and bounded repairs. [Graph tests](../../tests/test_dynamic_workflow.py)
- The distributed suite exercised actual disposable PostgreSQL 17, project-scoped publication, typed aggregate receipts, shared comparison, two Worker transports and the explicit lesson export. The focused run reported 74 passes and one separate installed-model skip. The Worker model responses were scripted.
- Chrome 158 with Playwright CLI 0.1.25 exercised the existing conversation plan and Dynamic Evaluation screens with synthetic data. The hosted workbench flow selected a pinned synthetic evaluator, model and cohort, then verified the queued strategy and limits on its claimed lease. A rapid project switch initially exhausted the bounded connection pool. Project refresh now waits for the previous batch of reads. The captures show the [revised graph](../screenshots/adaptive-workflow-he.png) and [Laboratory candidate](../screenshots/dynamic-evaluation-mobile-he.png).

## One installed-model smoke task

The public task requested a two-bullet museum access guide using an east step-free entrance, tactile maps loaned at Cedar Hall and sound exhibit transcripts at Birch Hall. The independent smoke script checked two bullets, the east step-free route, exact Cedar Hall plus tactile maps and exact Birch Hall plus transcripts. The same installed `qwen2.5:7b` digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`, 24,000-token ceiling, 55-second wall allowance and local loopback gateway were used. The model identity was unchanged before and after each arm. Wall time includes local orchestration.

| Requested mode | Observed mode | Checks | Calls | Tokens | Wall time |
| --- | --- | --- | --- | --- | --- |
| Direct | Direct | 3/4 | 1 | 192 | 3.30 s |
| Fixed Workflow | Fixed Workflow | 3/4 | 7 | 2,444 | 7.43 s |
| Adaptive, initial | Fixed Workflow fallback | 3/4 | 4 | 1,716 | 5.69 s |
| Adaptive, structured request | Fixed Workflow fallback | 3/4 | 4 | 1,741 | 5.11 s |
| Adaptive, explicit field and dependency instructions | Adaptive, three nodes | 4/4 | 4 | 1,495 | 4.03 s |

A separate diagnostic planning call observed an overlong rationale and a condition referring to an undeclared dependency. The final prompt made both constraints explicit. The schema and graph checks still reject inadmissible responses. All completed arms reported zero external cost and zero uncertain calls. This is a public, iterative engineering smoke test with one task. It proves one real model used the new path. It cannot establish a comparative quality or efficiency gain. The held-out cross-model, resource-efficiency and production gates remain open.

Use the existing Laboratory's [registered strategy trial](../DYNAMIC_EVALUATION.md) for independent comparisons, and [adaptive workflow guide](../ADAPTIVE_WORKFLOW.md) for entry points. Preserve all arm results, including rejected graph proposals and fallback execution.


## Preregistered six-pair Laboratory pilot

The clean feature commit `c0d73e8d21143d6cc72c24d2bad21961cdfb23d4` used the same pinned `qwen2.5:7b` and public synthetic families 2 and 5 for both arms. Seed `relay-adaptive-fixed-pilot-v1` fixed the six task inputs, with a 14,000-token and 18-second case limit and 65,000-token and 95-second limit per arm. This pilot used the standard trusted Laboratory grader.

| Observed mode | Full successes | Mean correctness | Calls | Tokens | Wall time |
| --- | --- | --- | --- | --- | --- |
| Direct in 6/6 | 0/6 | 0.250 | 6 | 2,982 | 11.72 s |
| Adaptive in 6/6 | 0/6 | 0.083 | 14 | 9,191 | 22.61 s |

The model identity matched at the end of both runs, total external cost was zero and both arms scored all six tasks. The paired full-success comparison found zero gains and zero regressions. The adaptive arm used more resources and scored lower on partial correctness. This pilot does not support promotion or a generalization claim.
