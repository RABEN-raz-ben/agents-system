# Scoped runtime policy

A project starts with its configured strategy. A research preference changes which hypothesis the Coordinator tests next. A Research Champion supplies a baseline for compatible studies. A pending runtime proposal records protected evidence for one execution scope. Only an administrator’s subsequent approval of the proposal’s exact review digest enables runtime selection for new matching work.

The executor supports Dynamic strategy settings for agent count, parallelism, independent review and replanning. The single-agent variant uses the same bounded Dynamic implementation used in the experiment. Raw model calls, fixed routing variants and artifact repair have research-only status for this policy path. Policies cannot change models, providers, software, tools, permissions or task limits.

## Evidence and eligibility

The Coordinator accepts a reviewable or promoted study with repeatable gains on full development and fresh cohorts, observed Dynamic execution in both arms, complete answers, passing regression controls, and zero regressions and security losses. Adaptive studies additionally require the intact preregistration, the corrected decision rule, complete diagnostic and reference screens, and matching family and language observations in both confirmatory cohorts. Their hardware, model, revision and task limits must match the registered study. Legacy studies use their original research gate and require the same protected evidence as new studies before runtime review.

The independent evaluator preregisters and scores a paired comparison on protected, representative real tasks for the exact execution scope. The evaluator keeps cases, answers, scoring rules and execution artifacts privately. The administrator authenticates the evaluator’s receipt separately and attests to its hashes, scope and counts. The Coordinator verifies the receipt’s shape, binding and thresholds. Administrator authentication is the trust boundary for the authenticity of the private evidence.

The protected comparison requires at least 30 complete pairs, at least 11 gains, and zero regressions, security losses or unanswered runs. The corrected two-sided exact McNemar probability must be less than 0.001. With zero discordant losses this requires `2 × comparisons / 2^gains < 0.001`. The evaluator declares the number of preregistered comparisons, including other candidates or scopes examined in the same family. One comparison needs 11 gains. Two need 12. A candidate execution receipt can be used once per project.

## Stage, approve or withdraw

The API requires cluster schema 9 and administrator access. Migration 8 creates the runtime table and task assignment column. The dashboard displays study eligibility and the separately reviewed policy state. Use the following administrator API under `/api/cluster/projects/{project}/learning/runtime-policies`.

| Request | Result |
| --- | --- |
| `POST` with `experiment_id`, `scope`, `evidence` | Stage a pending proposal bound to the measured baseline, candidate and current predecessor. |
| `GET` | Read the scope, evidence, policy ID, review digest, predecessor and state. |
| `POST /{id}/approve` | Approve the reviewed pending proposal after rechecking the study, evidence binding and predecessor. |
| `POST /{id}/revoke` | Withdraw an active, pending or superseded policy. Revoking the active policy returns new matching work to its configured default. |
| `POST /{id}/rollback` | Withdraw the active policy and restore its superseded predecessor, if one is eligible. A revoked predecessor stays withdrawn. |

Each transition on a policy ID takes `{"review_digest":"<64 lowercase hex characters>"}`. Multiple scopes can be active within a project. Each scope has at most one active policy. Each project retains up to 48 proposals including withdrawn history. A restored database holds prior runtime approvals out of service. Use fresh, independently attested evidence to propose a policy there.

| Staging field | Required value |
| --- | --- |
| `scope` | `path` (`worker` or `conversation`), reasoning `family` 1–10, `language` (`he` or `en`), `context_tokens`, `max_tokens`, `timeout_seconds`, and `hardware`. |
| `scope.hardware` | Exact `os`, `arch`, `cpu_cores`, `ram_mib`, `vram_mib` and `device_digest`. The digest identifies the observed hardware class, including CPU, thread and core counts, installed memory, unified memory and GPU inventory. It excludes available memory and device serial numbers. |
| `evidence` | `source="protected_real_tasks"`, five distinct SHA-256 commitments (`dataset_digest`, `evaluator_digest`, `preregistration_digest`, `baseline_digest`, `candidate_digest`), `binding_digest`, and integer counts `comparisons`, `pairs`, `gains`, `regressions`, `security_losses`, `unanswered`. |

For `binding_digest`, hash the UTF-8 representation of canonical JSON with sorted object keys, literal Unicode and no whitespace. The object has `version: 1`, the project ID in `project`, experiment ID in `experiment`, both versioned variants in `baseline` and `candidate`, and the requested `scope` extended with the study’s `revision`, `model` and `model_digest`. The reference function is `evidence_binding`. The binding prevents an attested result for one configuration from being presented as evidence for a different configuration. [Runtime policy contract](../relay_cluster/runtime_policy.py)

## Run and inspect

- Submit a distributed workflow with `payload.mode="dynamic"`, `requirements.benchmark_family` and `requirements.language`. The Worker needs a workflow grant, workflow consent, a configured `RELAY_WORKER_CONTEXT_TOKENS`, and an installed model with observed context. The Coordinator selects the model through normal routing before resolving the exact policy. A Worker advertises the runtime hardware fields after negotiating Coordinator support. Learning receipt format 2 has a separate heartbeat capability. An upgraded Worker sends the existing learning format to an older Coordinator. It rechecks source, device, budget and model before applying a strategy and verifies source and model again before reporting success.
- For a local conversation attached to the project’s PostgreSQL Coordinator, send `mode="dynamic"`, `strength="medium"`, `runtime_family` and `runtime_language` on its message endpoint. The server must have started from the same clean checkout. Its gateway must route every call to one admissible local Ollama model with a resource-aware context cap and strict model response identity. The service checks the loopback model digest and pins the route during execution.
- Inspect distributed `result.execution.runtime_policy` for policy ID, version and `applied`. On a matched assignment, an incompatible Worker reports `applied=false` and runs the configured default. An unmatched or untagged workload receives ordinary routing. Local conversation events record `runtime.policy` alongside the saved plan. The actual mode and graph show how planning completed.
- An issued Worker lease retains its attempt snapshot. On a new attempt the Coordinator resolves the current policy again, dropping a previous checkpoint if the assignment changed. A resumed local policy-bound plan must still match the active policy and model. A fresh tagged local conversation uses its configured default when it cannot establish a match.

## Reproduce the integration gate

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_runtime_policy
```

The suite uses disposable PostgreSQL, synthetic attestations and a scripted model transport. Inspect these results separately from a protected comparison with installed models and independent scoring. [Runtime tests](../tests/test_runtime_policy.py)
