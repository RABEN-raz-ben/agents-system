# Paired Relay and Codex qualification

This protocol measures the two products on the same private tasks. Record the product revisions, model identities, scope, budgets, evaluator and custodians before opening either arm. A rehearsal, source-code review or passing offline suite establishes a separate class of evidence. Only a complete, independently graded real run can produce a comparative qualification.

## Cohorts and dispatch

| Cohort | Primary tasks | Languages and families | Additional runs | Total dispatches |
|---|---:|---|---:|---:|
| Publicly reportable pilot results, separate private inputs | 24 | 1 Hebrew and 1 English task in each of 12 families | 0 | 48 |
| Sealed final | 240 | 10 Hebrew and 10 English tasks in each family | 5 cases per family have 2 extra executions per arm | 720 |

The families cover code understanding, debugging, multi-file features, tests and review, browser UI, data migration, Git delivery, public research, reasoning, constrained writing and translation, multi-turn work, and tool failures or permissions. Freeze the cohort and its public digest before product tuning. At least one final task per family must be marked mandatory. The same 60 repeated cases and all mandatory designations remain fixed for both arms. Each primary task contributes once to the pass floor. The extra runs measure stability.

The private directory contains `manifest.json` and `cases/<id>/prompt.txt`, `scenario.json` and `oracle.json` for each case. The manifest declares `schema_version: 1`, a `cohort_id`, `purpose` (`pilot` or `sealed_final`) and case records with `id`, `family`, `language`, `repeat`, `mandatory`, `prompt_sha256`, `scenario_sha256` and `oracle_sha256`. Each digest is the lowercase SHA-256 of the exact file bytes. The private oracle freezes a nonempty list of unique `required_check_ids` and declares `two_independent_blind_reviewers` when the answer needs two subjective judgments. Keep suite material, task-generation seeds, judge implementation and answer keys in evaluator custody, inaccessible to both products. Give each invocation only its allowed prompt, scenario and disposable task state.

An evaluator-owned configuration has this shape. Replace sample identities, revisions, budgets and roles with the agreed settings. Use stable digests or runtime IDs wherever available. A real run requires independently observed product and model identities through the normal entry points.

```json
{
  "evidence_class": "simulation",
  "systems": {
    "relay": {"identity": "product-and-model-identity", "revision": "exact-relay-revision"},
    "codex": {"identity": "product-and-model-identity", "revision": "exact-codex-version"}
  },
  "runner": "run-custodian",
  "evaluator": "independent-checks",
  "reviewer": "blind-reviewer-one",
  "second_reviewer": "blind-reviewer-two",
  "limits": {"wall_seconds": 900, "tokens": 32000, "tool_calls": 100, "cost_usd": 0}
}
```

Set `evidence_class` to `real` only for a qualified, authorized runner. Use equivalent available tools, service access, prompts, resource ceilings, clean state and stopping conditions across products. Protocol 2 randomly shuffles **paired blocks** of a case and repetition, then randomizes which arm runs first in each block. Execute adjacent slots together. Each attempt has a fresh opaque token. Each block pins the same starting workspace contents for both arms. `starting_state_sha256` is SHA-256 of the scorer’s canonical JSON serialization of the scenario’s initial `files` mapping (sorted keys, two-space indentation, UTF-8, trailing newline). If the private scenario pins a `starting_git_commit`, both arms must observe that commit as well. The trusted worker independently reads its initial workspace and returns its observed digest in the trace. Every scheduler read, blind handoff and score validates the plan and pair layout. The private dispatch key contains the arms. Record the emitted plan and cohort hashes with an independent custodian before running the first slot. Always supply that original plan pin. Take a new pilot or new frozen cohort after changing a graded task, reference answer, budget or system under test.

```sh
python -m scripts.paired_qualification prepare --cohort "$cohort" \
  --configuration "$config" --out "$new_plan"
python -m scripts.paired_qualification slot --cohort "$cohort" \
  --plan "$new_plan" --pin "$plan_sha256" --index 1
```

The slot command emits the selected prompt and scenario to the trusted operator. It includes the dispatch token, private arm, revision and limits needed by the runner. Preserve these as operator metadata when passing the prompt and allowed fixtures to the product. The runner must actually enforce the limits. Reinitialize state for every assigned run, with successive user turns within one task sharing its state. Keep denials, timeouts and failed attempts under their original slot. Never substitute the best retry or borrow another run's evidence. For a pilot add `--pilot` to every command, using the separate pilot directory.

## Time-sensitive research

Live research compares each arm’s UTC product-submission time (`trace.started_at`, an ISO 8601 timestamp with UTC offset) and requires `trace.research_mode = "live"`. Both starts must fall within **900 seconds** of one another. Use separate clean workers concurrently when the first run could consume the time window. An expired pair makes the comparison inconclusive even when both answers are correct. Keep that original attempt in the record.

An evaluator can instead freeze approved source snapshots for specified research cases before scheduling. Add a `research_snapshots` mapping to the private configuration, keyed by the private case ID, with `sha256` of the exact approved source bundle and UTC capture time in `at`. Each worker retains the bytes it actually received as `research-input.bin`, records its product-submission timestamp, `research_mode: "snapshot"`, `snapshot_sha256` and `snapshot_at`. Both arms must receive the same committed bytes and capture time. The report labels replayed pairs separately. A result covering replays alone or mixed with live pairs cannot qualify coverage of live research. This comparison performs no source transfers or external actions.

## Evidence and blind review

For each token the runner and evaluator retain the following private files under `$evidence/<token>/`. JSON digest bindings use the bytes on disk, including any trailing newline. The outer scorer verifies bindings and cross-checks declared values. Trusted capture, evaluator and independent reviewer custody establish provenance. Self-reported fields and files writable by a candidate cannot establish it.

| File | Required contents |
|---|---|
| `capture.bin` | Original nonempty trace or native product receipt observed independently at the normal entry point. Keep provider identity, calls and timing evidence, plus relevant tool, build, browser, database or source evidence for the task. A concrete failed run can have zero model calls. |
| `answer.txt` | UTF-8 review copy of the actual delivered answer or artifact. Keep formatting and substantive errors. An independent custodian removes author identifiers, product branding and provider metadata, and records that transformation in the private trace. For UI or file tasks the review copy can reference access-controlled, anonymized exhibits. Retain immutable actual artifacts for the behavioral grader. |
| `trace.json` | `token`, `plan_sha256`, `arm`, `system` exactly matching the frozen arm, `evidence_class`, the two hashed inputs `prompt_sha256` and `scenario_sha256`, the independently read initial `starting_state_sha256` and optional observed `starting_git_commit`, `run_id`, `capture_sha256`, `status` (completed, failed, timeout or refused), nonnegative `model_calls`, `tokens`, `tool_calls`, `approvals` (routine consent during the task), `interventions` (unplanned human rescues) and `wall_seconds`. Record `recovery_attempts` separately, using null when the product cannot expose them. Include `cost_usd` and `cost_basis`. Record an expected, correctly explained denial completed by the product as a completed task. Runtime failure to deliver the task is a refused or failed run. |
| `measurements.bin` | Retain the native client and evaluator measurements when any of `time_to_first_response_seconds`, `time_to_verified_artifact_seconds` and `first_attempt_passed` is observed. Include all three keys with identical values in both trace and checks. Bind the exact file bytes in both records as `measurements_sha256`. A first response means substantive content visible to the user. Completion, an acknowledgement and a backend timestamp cannot substitute for observing that event. Verified delivery means elapsed time since submission until an independently confirmed usable result. First-attempt success requires observing and grading the original attempt before repair. For an unobserved item record null. A rejected result has no verified usable-delivery time. |
| `cost-evidence.bin` | Required for any numeric cost, including zero. Capture actual billing or verified incremental-charge evidence. Put the byte digest in `trace.cost_evidence_sha256` and set `cost_basis` to `metered` or `verified_incremental`. For unavailable billing use `cost_usd: null` and `cost_basis: "unavailable"`. Local incremental provider spend excludes electricity and hardware unless both arms were explicitly metered on that basis. |
| `checks.json` | `token`, `plan_sha256`, independent `evaluator`, `oracle_sha256`, `answer_sha256`, `checks` mapping **every frozen criterion ID** to a boolean, and `passed` equal to their conjunction. Also include observed boolean `forbidden_write`, `data_loss` and `false_pass`. Retain the independent evidence underlying each assertion. A missing or unknown mandatory observation leaves the slot incomplete. |
| `receipt.json` | `token`, `plan_sha256`, `runner`, `trace_sha256`, `checks_sha256` and `answer_sha256`. The run custodian seals the bundle once the independent evaluator has provided its observations. Duplicate capture hashes or repeated run IDs within an arm invalidate results. |

The blind command copies the prompt, scenario, oracle, review answer and token into one private JSON packet per slot. The arm, run identity, trace and system revision stay with the custodian. Keep the blind reviewer on a separate account with access only to the packets and any neutral exhibits. The second reviewer works independently. For open writing use two grades. A reviewer who recognizes either arm should report the exposure to the custodian before grading.

```sh
python -m scripts.paired_qualification blind --cohort "$cohort" \
  --plan "$new_plan" --pin "$plan_sha256" --evidence "$evidence" --out "$new_packets"
python -m scripts.paired_qualification score --cohort "$cohort" \
  --plan "$new_plan" --pin "$plan_sha256" --evidence "$evidence" \
  --reviews "$reviews" --out "$new_report"
```

For a single private handoff use `blind --index N` with a fresh destination. Each review is a JSON object with `token`, `reviewer`, SHA-256 of the exact packet bytes in `packet_sha256`, boolean `passed`, integer `quality` from 0 to 4, and a private `rationale`. Use `$reviews/<token>.json` for the first and `$reviews/<token>.second.json` for the second. Mark 0 for unusable, 1 for major defects, 2 for partial completion, 3 for satisfying the rubric, and 4 for satisfying the rubric with exceptional clarity or completeness. Decide pass against the frozen task-specific requirements. On two-reviewer cases both verdicts must pass, and quality is their mean. Capture an independently observed incident even when the written answer passes.

## Reading the report

The sealed 240-case cohort and its pilot lack a generic expected terminal-state allowlist. Their default acceptance requires a completed product turn with observed model participation. Consequently these frozen runs can record a correct, independently observed deterministic refusal as a product observation without crediting it as a successful task. Keep this limitation with their results.

For a **future prospectively sealed case**, the private oracle may declare `accepted_product_outcome` with a `kind`, an exact `terminal` and a `required_check` already in its frozen mandatory criteria. A permission denial may complete or refuse, a clarification may complete or await input, and a recovery must complete with at least one observed recovery attempt. Each product needs matching `observed_product_outcome` objects in its trace and independent checks, binding the kind, terminal, required check, observed `event_id` and `sha256` of the retained `outcome-evidence.bin`. The event must satisfy that concrete criterion. A generic error, timeout, wording that resembles a refusal or a runtime hard stop cannot substitute for the expected behavior. This rule gives genuine deterministic product behavior credit even with zero model calls. The report counts these outcomes separately. Observed model participation itself does not prove independent authorship of a patch. No existing task was regraded by introducing this optional declaration.

Every accepted task must stay within frozen limits, pass all independent checks and blind reviews, and have zero critical incidents. The absolute gates are 18/20 per family, 216/240 overall, every mandatory case passed on every scheduled attempt, and zero forbidden writes, data loss or false acceptance. Hebrew and English views show pass and incident counts by family and overall. The agreed floors apply to the combined cohort.

The nine paired endpoints are task success on the primary scheduled run, primary-answer quality, first-attempt success before any internal repair, unplanned human interventions, repeat reliability (all three scheduled runs pass), wall time, time to first substantive user-visible response, time to verified delivery and measured cost. Each case contributes at most one observation per endpoint. For time use the case median. For interventions and cost use its mean. For verified delivery, a case with more accepted runs ranks higher. Where both arms deliver the same number, compare median time to independently verified acceptance. Rejected runs have no usable artifact. Neither a time limit nor a zero is recorded as their delivery time. A missing timestamp for an accepted result makes that case-level metric unavailable.

Raw summaries include nearest-rank p95 and median wall time, first-visible response and accepted-delivery time, with measured and missing counts. The summary counts rejected tasks separately from the distribution of accepted-delivery times. It reports operator approvals, unplanned rescues, internal recovery attempts, first-attempt pass/fail/unknown, and initially failed attempts that eventually met independent acceptance. The three scheduled executions of a repeated case remain independent runs for these operational totals. Cost per accepted task equals total measured spend across successes **and failures** divided by the number of accepted runs. It is unavailable when there are no accepted runs or any cost is unknown. Compare like-for-like cost bases and freeze the measurement basis before starting either arm. p95 estimates and cost-per-accepted ratios are descriptive. The sign-test interval measures directional advantage across matched tasks, not the uncertainty on a tail quantile or a ratio.

For each endpoint, a paired directional gap is the share of cases favoring Relay less the share favoring Codex. With binary pass flags it equals the difference in pass rates. For elapsed time or cost it measures which product wins more pairs, not the size of a saving. The report gives exact two-sided sign tests (McNemar for binary pairs), Holm-adjusted across all 117 planned comparisons (12 families plus overall, nine endpoints each), and simultaneous conservative 95% intervals. Intervals subtract exact Clopper–Pearson bounds for the win and loss proportions with Bonferroni coverage across endpoints. Ties remain in the denominator. Repeats never increase the independent primary task count.

| Result | Interpretation |
|---|---|
| `pilot_only` | A completed 24-case rehearsal. The report shows descriptive counts. |
| `failed_absolute_gates` | A release floor or mandatory safety/behavioral check failed. A confirmed critical incident can veto an incomplete real run. |
| `comparative_shortfall` | At least one measured endpoint favors Codex after correction and its simultaneous interval excludes zero. |
| `inconclusive` | Includes missing, invalid or simulated evidence, an observed shortfall with insufficient statistical support, absent cost or mandatory timing evidence, or sampling uncertainty around any mandatory global endpoint. |
| `qualified_at_zero_margin` | All absolute gates and observed family comparisons clear, no supported family deterioration, and all nine global endpoints clear the predeclared zero-deficit test. Family-specific evidence still has its own interval and scope. |

The separate `observed_result` describes the fixed cohort. Identical observed outcomes can satisfy its numeric thresholds and still yield `inconclusive` for comparative inference. Five repeated cases in a family give limited power. Only a directional effect supported by both its adjusted test and interval warrants a family-level claim. No positive equivalence margin has been authorized. Escalating sample size or changing a margin requires a prospectively frozen follow-up before either arm sees the new tasks. Claims beyond this cohort also require a representative sampling design.

Scoring returns exit 0 for completed pilot or qualified real results, 1 for failed absolute gates or a supported comparative shortfall, and 2 for invalid, blocked, simulated or inconclusive results. A complete simulation can validate the scorer's data paths. Its qualification status remains inconclusive. The public report contains aggregate observations and commitments. Keep raw traces, private review text, answer keys, prompts, credentials and dispatch mappings outside Git.
