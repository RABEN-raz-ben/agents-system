# Approved runtime policies

An Active Runtime Policy changes the strategy settings used by new, explicitly scoped Dynamic workflows. Relay keeps it separate from the Research Champion. The supported changes are agent count, per-graph parallelism, independent review and replanning within existing hard limits. A single-agent candidate maps to the existing bounded Dynamic strategy. Model identity, revision, task family, language, path, hardware, context and task budgets must match the protected evidence. Current runtime policies keep the default model and use the existing tool grants and project isolation.

## Record and review evidence

Use migration identity privileges to apply cluster schema 8. The Coordinator needs `SELECT`, `INSERT` and `UPDATE` on `relay_cluster.learning_runtime_policies` and its existing access to the other cluster tables. Existing Workers can keep running ordinary jobs after the upgrade. The Coordinator advertises runtime policy protocol 1 in heartbeat replies, so upgraded Workers send compatible metadata only after negotiating support.

A study must finish the full development, fresh and regression gates before it can be staged. It may be reviewable or selected for research. Before staging, have an independent evaluator preregister a paired comparison on protected, representative real tasks for each proposed scope. Preserve the preregistration, dataset, scoring rules and execution artifacts with the evaluator. Review that the task inputs stayed protected, both arms used the declared model and configuration, and no runs were dropped. Use a signed or otherwise authenticated receipt in your evaluator workflow. The Coordinator stores only hashes and aggregate counts. It trusts the authenticated administrator's attestation of the evidence and does not download or authenticate the underlying artifacts.

The protected comparison requires at least 30 paired tasks, 11 candidate gains and zero losses, security regressions or unanswered runs. Eleven discordant gains and zero losses give a two-sided exact paired p-value below 0.001. Apply the threshold once to the preregistered cohort. Record all comparisons when screening multiple candidates and apply the evaluator's preregistered multiplicity rules before attesting. The Coordinator rejects reused candidate execution receipts within the project. A synthetic result or a completed screen alone cannot pass staging.

Stage via an administrator-authenticated `POST /api/cluster/projects/{project}/learning/runtime-policies`. The request has three fields.

| Field | Value |
| --- | --- |
| `experiment_id` | ID of the full registered study. Relay copies the pinned model digest, revision and strategy variants from it. |
| `scope` | `path` (`worker` or `conversation`), integer `family` (1–10, using the reasoning family numbers), `language` (`he` or `en`), `context_tokens`, `max_tokens`, `timeout_seconds`, and `hardware` with exact `os`, `arch`, `cpu_cores`, `ram_mib` and `vram_mib`. |
| `evidence` | `source` set to `protected_real_tasks`, five distinct lowercase SHA-256 hex digests in `dataset_digest`, `evaluator_digest`, `preregistration_digest`, `baseline_digest` and `candidate_digest`, then `pairs`, `gains`, `regressions`, `security_losses` and `unanswered`. |

Staging creates a pending proposal. Review the resulting `id`, `review_digest`, evidence, scope and previous policy in **Continuous Learning** or via `GET` on the same route. Approve via the screen or `POST .../runtime-policies/{id}/approve` with the reviewed digest in `{"review_digest":"…"}`. A new active policy for an existing scope must have evaluated that scope's active candidate as its baseline. Policies for independent scopes can be active together. Runtime policies retain up to 48 proposals per project. The cap includes rolled-back policy history.

To stage from the terminal, put the three request fields in `protected-policy-receipt.json` and use your Coordinator URL, project and administrator credential.

```sh
runtime_policies_url='https://your-coordinator.example/api/cluster/projects/example/learning/runtime-policies'
runtime_review_file="$(mktemp)"
curl --fail-with-body --silent --show-error \
  --header "Authorization: Bearer ${RELAY_CONTROL_ADMIN_TOKEN:?Set your administrator credential}" \
  --header 'Content-Type: application/json' \
  --data-binary @protected-policy-receipt.json \
  --output "$runtime_review_file" "$runtime_policies_url"
jq '{id, review_digest, scope, baseline, candidate, evidence, previous, state}' "$runtime_review_file"
```

After reviewing the proposal against the protected evaluator's records, approve that exact record.

```sh
runtime_policy_id="$(jq -er .id "$runtime_review_file")"
jq -ec '{review_digest}' "$runtime_review_file" | curl --fail-with-body --silent --show-error \
  --header "Authorization: Bearer ${RELAY_CONTROL_ADMIN_TOKEN:?Set your administrator credential}" \
  --header 'Content-Type: application/json' \
  --data-binary @- "$runtime_policies_url/$runtime_policy_id/approve"
```

## Run and inspect a tagged task

- For a distributed `workflow` with `payload.mode="dynamic"`, set `requirements.benchmark_family` and `requirements.language` to the approved scope. The Worker needs its normal workflow grant, local workflow consent and `RELAY_WORKER_CONTEXT_TOKENS` configured to the tested context. The Coordinator selects a model through the ordinary model router and compares that selection to the policy's pin. A Worker with no compatible context announcement cannot receive a runtime assignment. A Worker rechecks its clean revision, host and model before applying the strategy.
- For local chat linked to the shared PostgreSQL project, submit a standard conversation message with `mode="dynamic"`, `strength="medium"`, `runtime_family` and `runtime_language`. The local service must run the same clean Relay revision and have a single admissible local Ollama model, a resource-aware context limit and strict model response identity. Use `MODEL_HARDWARE_MODE`, `MODEL_CONTEXT_TOKENS` and `MODEL_LOCAL_REQUIRE_RESPONSE_MODEL=1` as appropriate to the verified scope. The selected model stays pinned for the run. Local runtime lookup can fall back to its configured default on a Coordinator failure.

Use the distributed task detail endpoint to inspect `result.execution.runtime_policy` with the applied policy ID, version and `applied`. In local conversation events, inspect `runtime.policy` and the saved graph. An applied trace records that the selected controls entered planning. Inspect the actual plan or execution mode for any ordinary planner fallback. Existing untagged tasks use ordinary routing, and mismatched workloads do so as well.

Use **Rollback** or `POST .../runtime-policies/{id}/rollback` with the active policy's review digest. New work in that scope uses the previous policy if compatible, or the configured default. An issued Worker lease keeps its attempt snapshot. A local run that resumes a saved policy-bound graph revalidates the policy and model binding before executing the graph again. Restore holds previously active and pending runtime policies pending fresh operator review.

Use the reviewed record for the policy you intend to roll back.

```sh
runtime_policy_id="$(jq -er .id "$runtime_review_file")"
jq -ec '{review_digest}' "$runtime_review_file" | curl --fail-with-body --silent --show-error \
  --header "Authorization: Bearer ${RELAY_CONTROL_ADMIN_TOKEN:?Set your administrator credential}" \
  --header 'Content-Type: application/json' \
  --data-binary @- "$runtime_policies_url/$runtime_policy_id/rollback"
```

## Integration checks

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_runtime_policy
```

The tests use real PostgreSQL transactions, normal Worker and local conversation execution, and a scripted model transport. They verify that policy approval changes the graph, rollback changes it back, and incompatible hosts or tasks fall back. They also exercise evidence denial, authorization and a forged trace. These fixtures exercise behavior and approval boundaries. No production policy or representative quality gain is supplied by this test suite.
