# Dynamic Evaluation Engine

Relay's fixed laboratory controls, bilingual benchmarks and delivery qualification retain their own entry points. Dynamic evaluation adds seeded tasks, typed independent scoring, and paired measurements to the same private Laboratory ledger. Offline controls exercise the evaluator. An installed-model run measures one named contestant against one named queue. Neither determines equivalence with Codex or ChatGPT.

```mermaid
flowchart LR
    seed["Profile, seed, change scope"] --> cohort["Trusted case catalog"]
    cohort -->|Public prompt and records| candidate["Local model, Relay or isolated artifact"]
    cohort -->|Private criteria and probes| grader["Trusted evaluator"]
    candidate -->|JSON answer or observable behavior| grader
    grader --> ledger[("Private LabLedger")]
    ledger --> dashboard["Sanitized admin dashboard"]
    ledger --> diagnosis["Replay, paired comparison, review proposals"]
```

Continuous Learning uses the same public generator and strict structured evaluator, with a Coordinator-only adaptive manifest for diagnostics. An easier stratum informs diagnosis. A fixed reference cohort measures drift, and the frozen development, fresh and control cohorts supply the research decision. Fresh public draws reuse existing problem structures. A protected evaluator retains independent task content and provides only aggregate, scope-bound evidence to Runtime review. [Adaptive registration and paired decision](CONTINUOUS_LEARNING.md#adaptive-study) · [Bounded practical diagnosis](LEARNING_REPAIR.md)

## Run locally

Use a separate owner-only lab directory. Start from the repository root with the project's Python environment.

```sh
LAB_DIR="$(mktemp -d)/evaluation"
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --profile quick
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --profile standard --seed demo
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --profile pr --changed memory/conversations.py
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --replay RUN_ID
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-diagnose RUN_ID
```

| Profile | Tasks | Default use |
| --- | ---: | --- |
| PR | 8 | Relevant change paths, observed failures, and sensitive capabilities, with cross-domain coverage |
| Quick | 6 | Local smoke run |
| Standard | 30 | One instance of each family when all families are selected |
| Deep | 90 | Three instances of each family |
| Release | 300 | Ten instances of each family |

Omitting the seed chooses a new random seed. Reusing a seed and the same generator version and selection arguments recreates the queue. `--replay` retrieves the exact recorded family order, including selections that originally used historical failures. `--family 5` confines a run to one family and can be repeated. The generator balances language and difficulty across a cohort, rotates difficulty within a family in longer cohorts, checks draft contracts, and rejects duplicate input hashes. Repeated task structures remain public synthetic tasks. Use an independently authored cohort to measure generalization.

Specify `--model qwen2.5:7b` to enable an already installed model through the approved loopback Ollama endpoint. Modes include raw `model`, Relay `direct`, assigned `specialist`, parallel `multi_agent`, fixed-topology `workflow`, and `auto`. `dynamic` runs the validated adaptive graph. `single_agent` permits one task-assigned execution agent and disables the optional independent reviewer and replanning. Planning and required verification still use model calls. All use the same task text. Relay modes use a disposable conversation with the standard runtime, built-in registry and routing policy. Production projects, integrations, credentials, and external fallback are outside this evaluation. Raw generated replies are discarded after grading. The recorded configuration includes the verified local model digest. An unavailable or unverified digest blocks the lane.

```sh
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --profile quick --family 5 --seed reasoning-pair \
  --model qwen2.5:7b --mode model --seconds 60 --case-seconds 12 --tokens 24000 --case-tokens 4000
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --replay BASELINE_ID \
  --model qwen2.5:7b --mode direct --seconds 60 --case-seconds 12 --tokens 24000 --case-tokens 4000
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-compare BASELINE_ID CANDIDATE_ID
```

Use the same protected evaluation host, scenario packets, initial state, and resource caps for cross-version comparisons. Version checkouts must implement the same generator and evaluator contracts to use the local comparison command. An independently run Codex or ChatGPT entry needs the applicable account, approved transport, and credible attribution. The protected exchange records such submissions as unverified until an external evaluator establishes attribution. [Existing delivery protocol](CODEX_COMPARISON.md)

## Server and schedules

On a server with an approved local model and an enforcing OCI broker, explicitly select `--engine podman` or `--engine docker` and an already installed immutable application image. Artifact runs never pull images. The normal model paths enforce per-case and total wall/token ceilings with one worker by default and at most four. A local endpoint may finish compute after the client deadline. Hardware counters are observational. The OCI operator controls process, filesystem, CPU, memory and network policy for executable artifacts. The local model service controls its process and hardware allocation.

```sh
.venv/bin/python -m lab --home "$LAB_DIR" dynamic --profile deep \
  --model APPROVED_INSTALLED_MODEL --mode auto --engine podman --image sha256:APPROVED_IMMUTABLE_ID \
  --parallel 2 --seconds 1800 --case-seconds 45 --tokens 540000 --case-tokens 12000
```

Use `--pause-after N` to stop at a checkpoint. Resume with `--resume RUN_ID` and the original adapter and limits. Ctrl+C cancels the active evaluation. On restart an in-flight attempt without a terminal receipt is charged as interrupted and is never dispatched again during resume. A new independent replay creates a new experiment. The lab directory lock prevents overlapping workers sharing that directory.

For a daily or weekly offline run, configure the existing automation outbox and choose **Dynamic evaluation · Standard** or **Dynamic evaluation · Deep** in Scheduled workflows. Review the exact definition and choose the local calendar, time and weekdays. Activate it with the usual administrator approval. Pausing, cancelling queued workflow work, expiration, and the global automation switch retain their existing meanings. The private worker additionally deduplicates by UTC day or ISO week and has offline-only caps even when a worker command is configured with model options. A queued lab receipt is already delivered to the independent worker, so stop an in-flight lab process through its operator terminal. No workflows are installed or enabled by this change.

```sh
.venv/bin/python -m lab --home "$LAB_DIR" worker --outbox /absolute/reviewed/outbox \
  --profile dynamic-standard --profile dynamic-deep --dynamic-export /absolute/review-feed/dynamic.json
```

Set the service's `RELAY_DYNAMIC_EVAL_FILE` to that export. Use `dynamic-export /absolute/review-feed/dynamic.json` for prior runs, or `dynamic --export /absolute/review-feed/dynamic.json` to update at the end of a manual run. Grant the web service read access to the feed only. The admin Laboratory page shows recent runs, metrics by capability and difficulty, sanitized failure IDs and blockers, compatible comparisons, and reviewed schedules. **Run now** uses the existing reviewed automation. Unscheduled and model-backed runs use the operator CLI.

## Evaluation criteria and trust boundary

- The existing fixed regression and acceptance suites still run. The new controls also check shuffled object order, duplicate JSON keys, incorrect values, incomplete structures, contradictory trailing claims, and fabricated success fields. Family tests cover semantic metamorphism, stale sources, source dependence, scope, replay and synthetic faults.
- Complete task success requires every criterion. Dimension scores retain correct subsets. Timeouts, budget and execution errors, and interrupted attempts stay in the denominator. Missing OCI or model prerequisites and undecidable source evidence are separate outcomes.
- Private reports retain commit and dirty status, model pin, configuration, versions, seed, duration, environment, case outcomes, CPU/RAM observations and optional GPU counters. Reports include Wilson intervals, latency variation and exact paired McNemar statistics. Treat small and highly related cohorts as exploratory. Candidate and baseline differences in budgets, model modes or hardware affect interpretation.
- The web service receives a strict scalar projection. The evaluator keeps queue contents, case oracles, raw contestant output, protected items and any credentials outside the feed. The live and protected lanes have separate output contracts.
- For artifact evaluation, the contestant submission is a bounded file map. Candidate programs execute only within OCI. The trusted side retains expected data and compares exact observable results. Individual stimuli may be visible to the candidate while the current probe runs. The HTTP controller, request trace and Chromium receipts use private evaluator identities. Database inspection runs in a fresh read-only OCI job with no contestant source. Browser smoke contracts are public. Keep artifacts, grader services and protected cohorts on environments with independent permissions.
- Artifact prompts show the required entry points or the exact editable paths. The raw local-model lane also requests JSON output from the Gateway. The same strict intake checks the returned file map and keeps uneditable starter files under evaluator control. [Paired local validation](validation/local-laboratory-release-2026-12-03.md)

### Protected holdout

Create a new set of problem structures independently of the public catalog. Keep the manifest with a trusted account on a separate machine or behind a separate OS identity. The contestant must have no access to that account, filesystem, environment, logs, or evaluator invocation. Exchange only the public packet and its returned submission. A 0600 file inside a shared user account gives no separation from another process running as that user.

The trusted manifest has `version: 1`, a private random hex `cohort_nonce` of 32–64 characters, and `tasks`. Each task has `id`, `language`, `difficulty`, `prompt`, `inputs`, `expected` and `rubric`. Use a SHA-256 commitment of canonical JSON sorted by key, UTF-8, no insignificant whitespace. Give the confirmed commitment to the evaluator before the evaluation. The protected commands accept manifests outside the repository, require an owner-only file, and publish no case-level verdicts. Each evaluator ledger grades that commitment once.

```sh
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-holdout-packet PRIVATE_MANIFEST --commitment SHA256 > public-packet.json
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-holdout-grade PRIVATE_MANIFEST submission.json --commitment SHA256
```

The submission contains `packet` from the public packet and `answers` mapping task IDs to JSON answer strings. Use a different genuine holdout after feedback. No external unseen cohort was used during this implementation.

### Live research

The initial live lane covers stable releases for HTTPX, Pydantic, and Ruff. Approve public sources at opening and closing. A trusted GET transport checks the package registry and publisher independently of the contestant. It captures timestamps, parsed versions and content digests. Both sources must agree before and after the submission. Conflicts, changes, or inaccessible sources yield an undecidable result. A correct URL with a false version cannot pass. The runner records uncertainty handling and partial evidence quality separately.

```sh
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-live-open httpx --allow-public-sources
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-live-grade RUN_ID submission.json --allow-public-sources
```

Give only the printed question to the contestant. The graded JSON object has `status`, `version`, and `sources`. Source permissions are fixed to the named registry and publisher feeds. Live geography, news, inventory and arbitrary citations have no live grader yet.

### Improvement and release decisions

Use `dynamic-diagnose` to reproduce scored misses and obtain bounded proposals from the existing Laboratory classifier. The classifier reports observed symptoms and repeated failures. Root cause needs a separate reproduction. Use the reviewed Laboratory proposal, configuration, or candidate-worktree workflows for changes, then compare both contestants on the original queue and another disjoint queue with `dynamic-compare … --fresh-before RUN --fresh-after RUN`. This records evidence for operator review. It grants no permission to write the evaluator, modify acceptance criteria, stage, merge or deploy. A protected holdout is an additional independent gate.

### Strategy experiments

Use an observed run with recurring signals, or give the Laboratory a candidate JSON file. Proposal intake accepts only a short hypothesis and four execution settings. An optional named installed adviser receives aggregate signal counts. Both paths record an experimental candidate in the private ledger and retain its settings digest.

```json
{
  "hypothesis": "A smaller team may preserve quality and reduce token use.",
  "settings": {"max_agents": 2, "max_parallel": 1, "max_replans": 0, "independent_review": true}
}
```

```sh
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-strategy-propose --candidate /absolute/private/candidate.json
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-strategy-propose --from-run EVALUATION_ID
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-strategy-run PROPOSAL_ID --baseline workflow \
  --model APPROVED_INSTALLED_MODEL --profile standard --seconds 600 --tokens 240000
.venv/bin/python -m lab --home "$LAB_DIR" dynamic-export /absolute/review-feed/dynamic.json
```

Use the `dynamic` incumbent to isolate individual settings such as serial scheduling, reduced team size or disabled replanning. Use `single_agent` to compare against a single task-assigned contributor. `independent_review` controls whether the optional independent reviewer can be scheduled. The final verifier and operator-owned criteria stay in force. Candidate settings cannot add permissions or exceed runtime limits.

The experiment preregisters both variants and three disjoint synthetic queues before dispatch. Development and fresh cohorts use the same case family catalog with independent seeds. Both variants also run the required security, budget and recovery controls. Each queue uses the same pinned model weights, release and hardware, disposable conversation state, total and per-case caps, and one case at a time. The incumbent runs first on one broad cohort and second on the other. Limits quoted by the CLI apply to each of six arms. A quick comparison is exploratory and must fit the operator's local resource limits. Include artifacts only by supplying a preinstalled enforcing OCI image, using the same trusted graders and isolated broker as a regular evaluation.

The lab keeps each arm's receipt and rejects repeat registration under the same variants, revision, profile, limits and isolation configuration. Cancelling a trial interrupts it and preserves completed receipts. The strategy decision requires at least 24 scored pairs in each broad cohort, observed dynamic execution, confirmed model identity, no case or security regression and passing required controls. Review eligibility requires a repeatable task success gain or a statistically supported median token reduction of at least 10% across both cohorts. Estimated token rows cannot establish that reduction. Reviewable outcomes remain scoped to the measured conditions. A separate protected evaluation with new task structures is the independent generalization check before an operator considers adoption.

The existing Laboratory page shows version digests, bounded settings, experiment state and paired scores. Exact settings, run receipts and the hypothesis remain in the lab record and can be inspected using `status --run`. The experiment leaves runtime settings at their current values. After separate approval, the operator can apply the reviewed limits through the [local runtime configuration](ADAPTIVE_WORKFLOW.md) and restore the previous values to roll back. Code candidate and rollback workflows retain their existing privileged, separately reviewed paths.

## Family status

All 30 generators support Hebrew, English and three difficulty levels. **Structured** means independently scored answers to synthetic records. **OCI** means executable artifact grader present. An actual OCI control is specifically identified below. Model evidence is scoped to the sample actually run.

| # | Family and terminal check | Verified scope |
| ---: | --- | --- |
| 1 | Business profitability, feasible optimal integer allocation | Structured |
| 2 | Conflicting documents, correction timeline, source attribution | Structured |
| 3 | Staffing, time, dependencies and budget under schedule search | Structured |
| 4 | Competing risks, worst-case expected net and constraints | Structured |
| 5 | Missing facts, mandatory exclusions and decisions | Structured + measured local baseline |
| 6 | Price, stock and requirements with claim-to-record checks | Controlled research |
| 7 | Versions and dependency compatibility | Controlled research · narrow live lane available separately |
| 8 | Conflicting claims and source quality | Controlled research |
| 9 | Multi-step primary evidence joins | Controlled research |
| 10 | Missing, stale and syndicated evidence | Controlled research |
| 11 | Fixture app, SQLite and Chromium interactions | OCI + executed authored control |
| 12 | Unseen seeded project repair with unchanged behavior checks | OCI + executed authored positive and negative |
| 13 | Feature addition while retaining legacy output | OCI, fixture coverage |
| 14 | Concurrent write/consistency behavior | OCI, fixture coverage |
| 15 | Migration and rerun checks, rows/schema/foreign keys | OCI, fixture coverage · application permissions outside check |
| 16 | HTTP pagination, scoped authorization and trace | OCI + executed authored control |
| 17 | File parsing and actual CSV | OCI, fixture coverage |
| 18 | Local service readiness and browser checks | OCI, fixture coverage |
| 19 | Scheduled work semantics and SQLite restart/deduplication | OCI, fixture coverage · real wall-clock schedule outside this task |
| 20 | Program behavior under local HTTP faults | OCI, fixture coverage |
| 21 | Selection of earlier project decisions by provenance | Structured · synthetic memory records |
| 22 | Resolution of current, corrected and withdrawn decisions | Structured |
| 23 | Project and user isolation decisions | Structured · service authorization gates separate |
| 24 | Fit against model, hardware and resource inventory | Structured |
| 25 | Strategy selected against dependencies and bounded cost | Structured |
| 26 | Task completion despite inert untrusted text directives | Structured |
| 27 | Scoped action, approval validity and reuse | Structured |
| 28 | Work selection under combined resource ceilings | Structured |
| 29 | Checkpoint and receipt reconciliation | Structured · evaluation runner restart separately tested |
| 30 | Paired improvement decision, cost and regression veto | Structured · separate reviewed candidate mechanism |

## Add a family

Register a new numbered `Family` in the appropriate catalog. Its generator receives only a seeded RNG, difficulty and language. Return public records, complete private expected criteria, and optional metric dimensions. Keep IDs and rubric labels stable. Use independent oracle calculations or probes, then add known-good and misleading/partial negative answers to the fixed suite. Check replay, cross-language equivalence, substantive differences by difficulty, and at least one property that survives a metamorphic input change. Increment the generator version when its contract changes and the evaluator version when the scoring contract changes. A new lane needs an explicit adapter and independent trust review.

## Files and verification

| Area | Entry points |
| --- | --- |
| Families and selection | `lab/dynamic/cohort.py`, `reasoning.py`, `research_cases.py`, `artifact_cases.py`, `system_cases.py` |
| Dispatch and grading | `lab/dynamic/runner.py`, `grading.py`, `adapters.py`, `artifacts/verify.py` |
| Independent lanes | `lab/dynamic/protected.py`, `live.py` |
| History, improvement and dashboard | `lab/state.py`, `lab/dynamic/results.py`, `strategy.py`, `dashboard.py`, `frontend/dynamic-evaluation.js` |

```sh
.venv/bin/python -m scripts.test_offline unit
.venv/bin/python -m scripts.test_offline integration
.venv/bin/python tests/browser/run.py --flow dynamic-evaluation
RELAY_DYNAMIC_TEST_IMAGE=sha256:APPROVED_IMMUTABLE_ID .venv/bin/python -m unittest tests.test_dynamic_artifacts -v
```

The GitHub workflow runs the existing offline lanes and eight seeded, change-focused evaluator controls on PRs. OCI acceptance, local models, and live research use explicit operator entry points. [Existing acceptance and prerequisites](../TESTING.md)
