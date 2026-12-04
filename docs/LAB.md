# Relay engineering laboratory

The lab is a host-side CLI with its own storage, process lifecycle and approved configuration. Relay's application only writes typed maintenance intents when the administrator enables a private outbox and reviews a schedule. The candidate receives bounded synthetic inputs in a networkless OCI job. Scoring, expected answers, fixture versions, baseline history, release evidence and credentials stay in their owning control plane.

Use the general investigation command for evidence-fitted configurations, private staging, project observations and protected regression controls. [Phase 13 operator guide](GENERAL_IMPROVEMENT.md)

## Run the retrieval experiment

Set up the existing Relay Python environment and an already provisioned execution image. Choose a full trusted Git commit and keep the lab directory separate from live Relay data. Use the same reviewed base, image and dataset for a repeatable comparison.

```sh
umask 077
lab_home="$PWD/output/relay-lab"
reviewed_base="$(git rev-parse HEAD)"
image_id=sha256:REPLACE_WITH_THE_FULL_PREINSTALLED_IMAGE_ID
.venv/bin/python -m lab --home "$lab_home" pilot \
  --repository "$PWD" --base "$reviewed_base" --image "$image_id"
.venv/bin/python -m lab --home "$lab_home" status --champions
.venv/bin/python -m lab --home "$lab_home" status --learnings
```

The initial recipe addresses Hebrew vowel marks splitting words in legacy note retrieval. It selects the recipe from the visible evaluation split, applies it in private Git source, and measures the pinned incumbent and frozen candidate on the same held-out cases. The hosted evaluator receives document rankings and compares them with protected expectations. The default dataset includes Hebrew, English, retrieval, software, research, tool-use and security cases. The control checks run against trusted application entry points. Scored claims and citation checks apply to the declared fixtures.

The output contains the candidate patch, independent evaluation JSON, source and patch digests, a review report and `PR.md`. The PR text is a local artifact for an operator to use during review. Source under the original checkout stays untouched. The incumbent record stays fixed for its exact cohort and base. A later run records comparisons with the stored incumbent and its own challenger. Reports label missing, simulated and observed results separately.

The tokenizer experiment builds fresh test indexes. Existing pointed notes can have legacy terms stored in SQLite. A production rollout needs a separate, reviewed reindex of those notes, a staged data check and rollback evidence. The candidate targets the legacy lexical path. [Python regular-expression behavior](https://docs.python.org/3.12/library/re.html) · [Unicode Hebrew chart](https://www.unicode.org/charts/PDF/U0590.pdf)

### Generate a scoped software candidate

On a qualified Codex Cloud host, use the same pinned Git base and immutable execution image with an explicitly selected, already installed loopback model. The operator controls these settings. The command uses a zero-cost model budget.

```sh
.venv/bin/python -m lab --home "$lab_home" pilot \
  --repository "$PWD" --base "$reviewed_base" --image "$image_id" \
  --engineering-model "$installed_model" --engineering-tokens 12000
```

For a reproduced memory-normalization failure, Relay's repository controller receives one synthetic module and a public behavioral contract. It can inspect the module, propose exact edits and request the fixed tests. The lab permits one pure function over text with bounded string transformations and character filters. The local broker freezes the public tests and runs them in its network-disabled OCI sandbox. The engineer has no route to the checkout, protected evaluation inputs, scoring code, credentials or release approval.

The lab verifies the model digest before and after generation. Trusted code binds the result to the verified source revision, grafts the function into the pinned tokenizer and verifies that the surrounding syntax tree matches the reviewed module. Independent checks measure the generated candidate against the baseline. Review the local patch, `PR.md` and the report's `generation` object for provenance, resource limits, calls, public test counts and digests. A deterministic model or simulated sandbox can exercise the integration without qualifying a patch or updating the incumbent or learning history. Missing model identity or sandbox isolation blocks real generation.

## Run model comparisons and maintenance

Supply an already installed local model and optional challenger model, prompt or agent profile. Each arm has an independent bounded local budget. Measured latency and token use are recorded in the report. RAM and optional GPU counters describe the observed host, and unavailable counters remain explicit.

```sh
.venv/bin/python -m lab --home "$lab_home" evaluate \
  --model qwen2.5:7b --prompt compact \
  --challenger-prompt grounded --challenger-agent-profile evidence_reviewer
.venv/bin/python -m lab --home "$lab_home" controls
.venv/bin/python -m lab --home "$lab_home" sources
```

The source catalog shows fixed public metadata destinations. Review them before adding a matching `--allow-source` to a monitor run. The model monitor records release metadata, declared licenses, hardware information when supplied and publisher-provided evaluation evidence. The dependency monitor collects a bounded advisory inventory for selected Relay dependencies. Changes are compared with the previous captured snapshot. Metadata availability and compatibility are separate observations. Provisioning, fine-tuning and paid inference require an operator decision outside this lab.

```sh
.venv/bin/python -m lab --home "$lab_home" monitor \
  --profile model-discovery --allow-source hf-qwen-embeddings
.venv/bin/python -m lab --home "$lab_home" monitor \
  --profile dependency-advisories --allow-source github-relay-dependencies
```

## Configure reviewed background work

1. Create an absolute, local owner-only outbox directory with mode 0700. Set `RELAY_LAB_OUTBOX` on the Relay service and restart it. Use a separate lab home. On a container deployment, opt into the narrow outbox mount with an owner-reviewed local override.
2. Open **Scheduled workflows** and enter “Every Sunday, examine your recent failures and prepare a measured improvement and draft pull request.” Review the Sunday calendar, time zone, lab profile and pinned outbox. An administrator activates the definition.
3. Start a separate lab worker with only the profiles you authorize. Its process owns the selected repository, base commit, dataset and OCI image. The schedule only selects the registered profile and sends bounded counts of known failure codes.
4. Inspect the workflow receipt for its request ID. Use the lab's `status --requests` or `status --run` to locate the experiment and review. Stop the lab worker independently of Relay's automation switch when existing lab work must stop.

```sh
outbox=/absolute/private/path/lab-outbox
.venv/bin/python -m lab --home "$lab_home" worker --outbox "$outbox" \
  --profile improvement --repository "$PWD" --base "$reviewed_base" --image "$image_id"
```

Add `--once` to consume one pending intent for a local check. Other registered profiles are `model-evaluation`, `model-discovery`, `dependency-advisories` and `code-quality`. They use the same fixed lab authorization flags as direct commands. In-flight interrupted requests remain visible and are held for review. A request older than one day expires at dispatch. Repeated delivery uses the same ledger identity. [Scheduling controls](AUTOMATIONS.md)

## Show completed experiments in the workspace

Create a private review directory separate from the lab ledger and outbox. When ready to share the most recent completed software evaluations with the Relay administrator, export the fixed summary from the trusted lab process.

```sh
.venv/bin/python -m lab --home "$lab_home" export-reviews /absolute/private/lab-summary/reviews.json
```

Set `RELAY_LAB_REVIEW_FILE` to the corresponding absolute path in the Relay service. Give Relay read-only access to the summary directory, with the file readable by the service identity or group. For a container, use a reviewed read-only **directory** mount so atomic replacements are visible. The summary contains experiment IDs, recipe names, verdicts and aggregate scores. It carries no authority to approve, run or deploy a candidate. Re-export after new runs. Inspect the complete evidence with `status --run EXPERIMENT_ID` on the trusted lab host.

## Review, stage and roll back

Give `pilot` or the dedicated worker an optional stopped rehearsal state via `--rehearse-state /absolute/path` and a `--release-version`. Use disposable or independently verified data for rehearsals. An independently qualified candidate can produce a release directory containing verified baseline and migrated staged archives, migration evidence, the source patch and their hashes. Inspect the report, compare the attached evaluation digest, and check rollback before approving any materialization.

```sh
.venv/bin/python -m lab --home "$lab_home" review-install "$release" "$fresh_stage"
.venv/bin/python -m lab --home "$lab_home" install "$release" "$fresh_stage" --approval "$reviewed_digest"
.venv/bin/python -m lab --home "$lab_home" review-install "$release" "$fresh_rollback" --rollback
```

The review binds a fresh destination, release version, archived state and patch digest. A consumed approval is recorded. The installer places reviewed state and the source patch in the fresh destination and holds automation where the schema supports it. The rollback mode materializes the verified incumbent state into a fresh directory. An operator owns source review, staging startup, any index rebuild and final service cutover. Source publication and production activation remain separate human actions. [Backup and recovery](../BACKUP_AND_RECOVERY.md) · [Operational cutover](../MIGRATION_GUIDE.md)

## Dynamic Evaluation

The Dynamic Evaluation Engine adds thirty seeded families, independent grading, and paired comparison to the same private ledger. [Run, reproduce, and extend an evaluation](DYNAMIC_EVALUATION.md).

### Engineering skill revision in controlled investigations

The private configuration comparison records the `controlled-self-improvement` package version and digest in its inputs and result. Staging rechecks this binding. After a package change, repeat the comparison before staging a new candidate. The existing rollback path restores the previously approved configuration. Historical comparisons created before package pinning retain their original evidence contract.

A missing tool produces a readiness investigation. It cannot by itself justify a routing experiment. The optional local proposal adviser reads the selected package instructions through the model gateway and has the operator's configured time and token ceiling. Its output is advisory. The registered evaluator and review flow still decide whether the candidate is eligible for staging.
