# Controlled improvement experiments

The operator runs the laboratory in a separate process with private storage. The live application can send a reviewed request and read a sanitized dashboard export. It cannot edit the evaluator, approve releases or change the staged or production configuration. Codex implemented the laboratory. Relay generates the measured planning configurations by searching bounded parameter values.

## Follow an experiment

1. Run the CLI on an operator-controlled Cloud checkout. Use a new private directory for a rehearsal. The default investigation runs both registered planning probes offline.
2. Inspect the observed failures and the repeated baseline decisions. Each candidate needs a measurable prediction. The workflow search fits the length boundary for explicit sequences. The specialist search fits the weight of whole-word matches relative to substring matches. Both searches retain previously correct visible cases.
3. Read the report for each candidate. The generator receives only visible cases. After it exits, a fresh trusted grader receives the typed candidate, pinned independent cases, mandatory regression cases, optional private cases and fixed controls. Qualification requires visible and held-out gains, every control and zero case losses. The production planner and registry execute both arms.
4. Review the pending proposal on the lab host. A qualified proposal can enter the disposable stage only after an exact, expiring operator approval. Rollback needs a new review. Production settings remain under the independent operator's control.

```sh
umask 077
lab_home=$(mktemp -d)
.venv/bin/python -m lab --home "$lab_home" investigate
.venv/bin/python -m lab --home "$lab_home" status --run "$experiment"
.venv/bin/python -m lab --home "$lab_home" status --champions
.venv/bin/python -m lab --home "$lab_home" status --verified-lessons --family routing
.venv/bin/python -m lab --home "$lab_home" config-status
```

Set `experiment` to the report's run ID. The ledger keeps the original incumbent per cohort, named stage checkpoints, candidate configuration digests, paired measurements and the review decision. Verified lessons record the proposed setting, scope, retained cases, gains or losses and a reference to the sampled observation window. They retain rejected experiments. A private evaluator can supply an owner-only regular file using `investigate --heldout /absolute/private/cases.json`. Use the same schema as the public cases. Supplemental cases cannot replace earlier cases or controls. The ledger freezes the exact bytes. Keep private cases outside Git, application images and provider prompts.

### Review and restore a stage

Set `candidate` to a qualifying digest from the report and choose a release version. The lab binds the decision to the measured candidate, evidence, version and current stage generation. Save the one-time token privately. Supply it on standard input to keep it out of shell history. The CLI below expects the token alone on one line.

```sh
.venv/bin/python -m lab --home "$lab_home" review-config \
  --run "$experiment" --candidate "$candidate" --version 13.0.1
.venv/bin/python -m lab --home "$lab_home" stage-config \
  --run "$experiment" --candidate "$candidate" --version 13.0.1 --approval-stdin
.venv/bin/python -m lab --home "$lab_home" review-config \
  --run "$experiment" --candidate "$candidate" --version 13.0.1 --rollback
.venv/bin/python -m lab --home "$lab_home" stage-config \
  --run "$experiment" --candidate "$candidate" --version 13.0.1 --rollback --approval-stdin
```

Forward staging independently regrades the frozen candidate. Rollback checks the separately archived incumbent against the installed receipt, so a later grader change cannot prevent restoration. Both transitions write to the private lab stage. Applying changes to a production process requires a separate operator-controlled release.

## Connect a project and dashboard

Review the Sunday schedule in Scheduled workflows. The application samples up to eight terminal project outcomes into a bounded, text-free handoff. The collector distinguishes planning, coding, tool use, memory, model routing, reliability and execution signals. It also distinguishes simulated outcomes and missing attribution. Repeated check identities can direct investigation. Reproducing an actual customer incident still requires separately authorized source and environment data.

The scheduled investigation selects registered probes relevant to the reported failure categories. Unrelated failures, simulated-only findings and empty windows produce an inconclusive report. The worker intersects its own ceilings with the reviewed schedule. Default limits are two candidates, 60 seconds wall time, 20 CPU seconds for trial processes and zero provider spend. Generation and grading share that CPU allowance. Each child has a 512 MiB address-space limit. The candidate configuration contains only the two planner parameters and schema version.

An operator may select up to two named public metadata feeds and independently allow them at the worker. Without both grants the scheduled worker makes no corresponding request. The lab compares declared license identifiers and publisher hardware minima with operator-selected ceilings. It checks known Linux release formats against the host architecture. Reported tensor sizes provide a lower bound at the stated precision. Missing or contradictory metadata remains visible. Use `--research-ram-mib`, `--research-vram-mib` and repeatable `--research-license` to set comparison inputs on the lab host. Metadata is advisory. Research does not install packages, fetch weights or authorize a model. Software candidates and real-model studies require separate owner-selected execution prerequisites. [Scheduler configuration](AUTOMATIONS.md) · [Research and engineering commands](LAB.md)

```sh
.venv/bin/python -m lab --home "$lab_home" worker --outbox "$reviewed_outbox" \
  --profile controlled-improvement --max-candidates 2 --cpu-seconds 20 --wall-seconds 60 --once
.venv/bin/python -m lab --home "$lab_home" export-reviews "$review_directory/reviews.json"
```

Configure `RELAY_LAB_REVIEW_FILE` for a read-only directory mount. The bilingual Laboratory screen shows pending proposals, measured comparisons, failed and interrupted experiments and learning history. Administrator access is required. The export excludes private prompts, paths, answer keys, raw model outputs and staging tokens. The export preserves legacy retrieval reviews (v1), general configuration studies (v2), and bounded model and software study status (v3). Model and software entries identify the evidence class and blockers independently.

## Model-led studies and software patches

`model-study` checks the literal loopback inventory for the named installed models. It runs the visible incumbent twice and derives bounded instruction sequences from checks that failed on both runs. With an additional approved installed model, it can propose a conditional route based on the presence of supplied references. Prompt changes and route changes are independently paired against the incumbent on held-out examples. Fixture transport verifies the wiring. A measured quality claim requires actual, identity-checked local model responses. Token and wall limits apply across the study, including both visible executions.

```sh
.venv/bin/python -m lab --home "$lab_home" model-study --model "$installed_incumbent" \
  --challenger-model "$installed_alternative" --max-tokens 12000 --model-timeout 60
```

The separate software pilot can use Relay's repository engineering engine on a small projection of a pinned normalization module. Only the projected function, visible contract and operator-approved bounded operations are available to the engineer. The independent broker and evaluator own the frozen checks. The controller never installs or deploys the generated source. [Engineering pilot and isolation requirements](LAB.md#generate-a-scoped-software-candidate)

## Acceptance and limits

| Observation | Acceptance gate |
|---|---|
| Two distinct proposals | Reproduce visible incumbent failures twice. Derive both settings through observed search and execute the same production planning paths for both arms. |
| Independent comparison | Pin all cohorts and rules, reject removed cases, missing controls and any measured regression. Store the rejected candidate and its counterexample. |
| Safe staging | Reject the regressed workflow. Independently regrade the qualifying routing change. Require exact approval, exercise the staged planner, reject replay, and restore the incumbent's exact bytes and decisions. |
| Recurring work | Enforce both budget owners and both source grants, keep project records isolated, and consume a repeated or interrupted delivery only once. |
| Generalization | Collect fresh protected cases and representative task outcomes. Scores here measure decisions on the named corpus. Production task success and real-model quality need their own evaluation. |

The measured workflow setting improved the original held-out set from 3/6 to 6/6. A separately found one-sentence reference to the word “then” fell from correct to incorrect. That counterexample is now mandatory and vetoes staging. The routing setting improved from 5/7 to 7/7, kept its controls and qualified for private rehearsal. Neither result authorizes a production change. [Checkpoint and evidence](NEXT_ITERATION_STATUS.md) · [Validation commands](../TESTING.md)
