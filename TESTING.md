# Verification

## Phase 7 platform acceptance

The [acceptance matrix](docs/PLATFORM_ACCEPTANCE.md) records the status, evidence boundary and test receipts for scenarios A through H. Reproduce with a verified full local Git baseline, an already built immutable execution image and the selected installed loopback model. Use disposable output and state. The public research scenario sends fixed approved requests. Model, browser, OCI and Mock evidence are distinct.

```sh
.venv/bin/python -m unittest discover -s tests -q
RELAY_TEST_BROKER_SOCKET=1 RELAY_LAB_TEST_IMAGE="$image" RELAY_TEST_PARSER_IMAGE="$image" \
  .venv/bin/python -m unittest discover -s tests -q
.venv/bin/python tests/browser/run.py --workspace-screenshot output/playwright/phase7-workspace-he.png
.venv/bin/python -m scripts.accept_engineering --image "$image" --model qwen2.5:14b \
  --model-url "$local_v1" --output output/phase7/A-static-14b
.venv/bin/python -m scripts.accept_repository --image "$image" \
  --base 6c9e873195c3b39426d99aaabf43c346de698454 --output output/phase7/B
.venv/bin/python -m scripts.accept_research --image "$image" --search --github --output output/phase7/C
.venv/bin/python -m scripts.accept_memory --image "$image" --model-url "$local_v1" \
  --embed-url "$local_embed" --output output/phase7/D
.venv/bin/python -m scripts.accept_automations --model-url "$local_v1" --output output/phase7/E
.venv/bin/python -m scripts.accept_lab --image "$image" \
  --base a5ff3a6baa11295cae1bdbc3987f6412380697bf --output output/phase7/F-final
.venv/bin/python -m scripts.accept_pressure --image "$image" --output output/phase7/pressure.json
.venv/bin/python -m scripts.accept_restore \
  --from-revision b2edecf079ebaea69496ccbb5760e1b3ec5a63d6 --output output/phase7/restore-final
.venv/bin/python -m scripts.evaluate --provider local --model qwen2.5:7b \
  --url "$local_v1" --mode adaptive > output/phase7/direct-vs-multi.json
```

The repository rehearsal imports the actual pinned pre-fix manifest parser into managed Git with a synthetic package and regression test. The pressure harness uses Mock inference to control request timing and separately tests actual networkless OCI cancellation, timeout, output and storage limits. The native restore runs real HTTP against disposable state and simulates only output generation. For exact-image Compose restore, pass `--image` to `scripts.rehearse_restore --run`. [Threat model and focused checks](docs/THREAT_MODEL.md) · [Target commissioning](docs/SERVER_ACCEPTANCE.md)

## Phase 6 laboratory acceptance

The fixture tests cover data and digest validation, withheld expectations, evidence classes, comparisons, outbox scope, interrupted ledger records, fixed metadata feeds, isolated source and release tampering. The workspace opt-in test uses an existing immutable image. The live acceptance exercises the Sunday draft through the normal API, manually triggers it for the rehearsal, hands off to a separate process, compares a real candidate in OCI, and checks fresh stage and rollback copies.

```sh
.venv/bin/python -m unittest discover -s tests -q
RELAY_LAB_TEST_IMAGE=sha256:IMAGE_ID .venv/bin/python -m unittest tests.test_lab_workspace -v
.venv/bin/python -m scripts.accept_lab --output output/lab-acceptance \
  --base FULL_TRUSTED_COMMIT --image sha256:IMAGE_ID
```

The acceptance leaves the original repository source untouched. Use the local receipt, independent evaluation and source patch to review the candidate. Separate real local model and public metadata runs are recorded in the status ledger. [Results](STATUS.md) · [Lab guide](docs/LAB.md)

## Phase 5 automation acceptance

The offline suite covers clock movement, calendar transitions, interval and event deduplication, overlap, restart recovery, checkpointing, cancellation, scope and budget denials, unknown effects and receipt retention. External integration tests use deterministic injected HTTP transport. Saved conversation continuation in the API suite uses the Mock provider and normal conversation scheduler.

```sh
.venv/bin/python -m unittest tests.test_automation_state tests.test_automation_triggers \
  tests.test_automation_webhooks tests.test_automations_api -v
.venv/bin/python -m scripts.accept_automations --output output/automation-local
.venv/bin/python -m scripts.accept_automations --output output/automation-model \
  --model-url http://127.0.0.1:11434/v1 --model qwen2.5:7b
```

The acceptance harness uses normal HTTP, SQLite and the actual background loop. It schedules a one-time host sample and an interval project digest, posts a signed synthetic service failure, kills its disposable server across a due instant, verifies catch-up and verifies that a repeated delivery does not run again. The optional model case requires installed local weights and checks a source value in the generated report. No browser needs to remain open. Chrome also covers review, cancellation controls, signed event deduplication, timed execution and Hebrew and English layouts. Supply `--automation-screenshot` to the Chrome runner to capture the scheduling dashboard. [Observed results](STATUS.md)

## Phase 4 memory acceptance

The offline suite covers isolated input parsing, transport errors, multilingual ranking, scope, revision conflicts, stale sources, SQLite migration and archive recovery. The Chrome runner includes all legacy flows and a real API and SQLite memory flow using Mock generation. Supply `--memory-screenshot output/playwright/phase4-memory.png` when a Hebrew dashboard capture is useful.

```sh
.venv/bin/python -m scripts.benchmark_memory --output output/memory-lexical.json
.venv/bin/python -m scripts.benchmark_memory --url http://127.0.0.1:11434/api/embed \
  --model qwen2.5:7b --output output/memory-hybrid.json
RELAY_TEST_PARSER_IMAGE=sha256:IMAGE_ID .venv/bin/python -m unittest \
  tests.test_memory_ingestion.OCIParserAcceptance -v
.venv/bin/python -m scripts.accept_memory --image sha256:IMAGE_ID \
  --embed-url http://127.0.0.1:11434/api/embed --output output/memory-continuation
```

Use installed weights and an immutable execution image. The PDF test requires Poppler in the image. The continuation harness uses an actual broker and local chat and embedding provider. It seeds an independent project, retrieves the earlier storage decision, preserves a completed design through cancellation and restart, resumes the same run, verifies browser delivery and checks observed workflow and solution records. It saves a JSON receipt without modifying a user workspace. [Results](STATUS.md)

## Phase 3 integration acceptance

Offline tests inject the provider transport for successful responses and remote failures. Separate wire-level fixtures exercise the production HTTP serializer, DNS pinning and forbidden targets. The API tests exercise admin/operator/viewer boundaries, approval expiry and invalidation, replay, redaction, research persistence and independent SDK registration.

The Chrome runner exercises real browser UI and the full local API using fixture egress. Add `--research-screenshot output/playwright/phase3-research.png` to save the Hebrew report view. The research acceptance harness uses production HTTPS for two fixed public Python documents, and can opt in to a fixed credential-free Wikimedia search. With an installed Ollama model and existing immutable OCI image, it exercises real local inference and isolated Chromium. It also tests local form interaction using injected HTML in the real broker. No provider with account credentials is exercised by these commands.

```sh
.venv/bin/python -m scripts.accept_research --output output/research-search --search --github
.venv/bin/python -m scripts.accept_research --output output/research-local \
  --model qwen2.5:7b --require-model --image "sha256:IMAGE_ID"
```

Supply the full installed image ID and a loopback Ollama API with the local model ready. Use `--model-url` if its API differs from `http://127.0.0.1:11434/v1`. Omitting `--require-model` allows the labeled extractive method. The harness records receipt JSON, the cited report and an optional PNG in the requested output directory. [Results](STATUS.md)

## Phase 2 engineering acceptance

The offline tests use sandbox, browser or model transport fixtures for deny cases and reproducible failures. The live harness uses an actual local model, the Unix broker, the immutable runtime image, Chromium and a disposable authenticated Relay process. It verifies delivery by re-running independent browser assertions against the downloaded ZIP. The static scenario requires an actual npm build and a working separate-origin preview. The Python scenario checks persistence after a fresh navigation inside the isolated backend. [Commands](docs/ENGINEERING.md) · [Observed results](STATUS.md)

## Offline regression

Run from the release checkout after setup.

```sh
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
docker compose --profile cpu --profile gpu config --quiet
```

The suite uses temporary data and injected HTTP transports. It requires no network, running model server, GPU or paid key. The manual GitHub Actions workflow runs the Python suite on Ubuntu, validates Compose and checks a persisted task digest after replacing its container. Remote CI has not run.

| Coverage | Test modules |
|---|---|
| Scoped role routing, provider errors, fallbacks, time/token/cost budgets, simultaneous reservations | test_models, test_external |
| Fan-out, parent/child evidence, multiline task division, follow-ups, output repair, cancellation, backpressure and restart | test_engine, test_api |
| Scoped retrieval, knowledge changes, workspace access, traversal, links, special files, expiry, changed files and replay | test_memory, test_tools, test_api |
| Project-bound history cursors, export, confirmed terminal deletion and audit | test_history |
| Operator recipes, local CLI triggers and viewer restrictions | test_recipes |
| Manifest/SQLite validation, stopped service, fresh target, UTF-8 workspace and failed restores | test_archive |
| Model quality scoring, parallel loads, local-only endpoints and unavailable telemetry | test_benchmark |
| Private configuration, origin checks, duplicate credentials and error headers | test_setup, test_ingress |
| Adaptive modes, route selection and models with malformed or conflicting output | test_adaptive, test_models |
| Conversation API, event replay, shared admission, restart and checkpoint recovery | test_api, test_conversation_runs |
| Versioned extension and tool dispatch denials | test_extensions, test_tools |

## Repeatable Chrome E2E

With Google Chrome and the Playwright CLI installed, run the following from the checkout. Supply `--cli /path/to/playwright-cli` if the CLI is outside PATH. The audit used CLI 0.1.25.

```sh
.venv/bin/python tests/browser/run.py
```

The runner starts a disposable loopback server with Mock inference, creates ephemeral credentials and storage, and cleans up its own browser session and process. An injected legacy session response checks that serving the new assets from an older process keeps the existing task desk available. The remaining flow uses the actual API. It checks Hebrew RTL sign-in, knowledge creation and pagination, the four-node graph, draft preservation, active cancellation, a delayed receipt during a project switch, running a saved recipe, English layout at 390 pixels and a native file-deletion confirmation. Dismissing the dialog preserves the synthetic file. Accepting it removes that same file through the real API. The conversation scenario creates a saved project and thread, checks live progress through SSE, stops and resumes the same run, views verification and evidence, and reopens the thread to send a follow-up. Pass `--screenshot docs/conversations-he.png` to refresh the synthetic README image.

## Phase 1 model comparison

Use only a trusted private endpoint with the selected weights already installed. The evaluator runs the same six bundled Hebrew/English cases in direct and multi-agent modes. Review its per-case anchors, worker text, usage and verification verdicts separately from operational completion. Mock runs exercise the plumbing and leave quality scores empty. [Measurements and commands](BENCHMARK_GUIDE.md)

A separate native HTTP check used existing Qwen 2.5 7B weights against disposable SQLite. It tested the capability catalog's memory filter, literal arithmetic, typed shared-note retrieval beside a same-title private note, and transcript storage. The crash and storage upgrade rehearsals used Mock and local subprocesses. [Observed results](STATUS.md)

## Installed-service smoke

Start Relay with Mock, default routing and no fallback. The smoke creates a separate synthetic project in that instance and returns a task ID. It checks viewer denial and expects two workers, a depth-two delegate and manager consolidation.

```sh
.venv/bin/python -m scripts.smoke
# Restart the installation or restore its archive into a fresh installation.
# Substitute the task and result_sha256 printed by the first command.
.venv/bin/python -m scripts.smoke --verify-task TASK_ID --result-sha256 ORIGINAL_DIGEST
```

Supply --port for a different loopback port. The smoke reads credentials locally from the environment or .env. Repeat the archive restore drill in DEPLOYMENT.md on separate storage before cutover.

## Independent audit measurements

89/89 unit and integration tests passed on macOS and in the Linux ARM64 app image. The Python offline suite covered 89.55% of executable statements and 78.38% of branches. Browser, container and real-model E2E results, including the failed manager answers and the limits of the assessment, are in the [audit report](AUDIT_REPORT.md).

```sh
.venv/bin/python -m scripts.benchmark --provider local --model qwen2.5:7b --mode tasks --parallel 1,2 --require-exact
```

Run this with a trusted local inference server and installed weights. The default benchmark exit status checks operational completion. The optional flag additionally requires an exact answer on every local fixture and rejects Mock. Keep the JSON with per-case errors, expected and observed answers when comparing runs.

## Original release measurements on the development machine

- Chrome exercised Hebrew login, shared document creation, task submission, live progress, completed hierarchy, task recipe creation, operations and English navigation. A 390-pixel viewport fit without horizontal scrolling. The README screenshot uses synthetic data.
- Docker built the pinned app image, admitted a connection on the host's loopback port, passed the deployment smoke and retained the same completed task ID and result after container replacement. A separate pair of named volumes exercised the documented offline migration and non-root ownership. An initial internal-only app network prevented host access; the app now also uses a dedicated console bridge.
- The default path ran using Mock on CPU. Separate local Qwen 7B native tests used the existing on-disk weights with Metal acceleration. The four-role smoke used four real calls, 1,574 provider tokens and zero provider cost in 10.19 seconds.
- Direct and end-to-end benchmarks each exercised the same four public fixtures at concurrency one and two. The final run yielded 8/8 exact direct answers and 5/8 exact manager summaries. Four test questions cannot establish general model quality. Earlier end-to-end results differed; raw successes and timing details are in HARDWARE_REQUIREMENTS.md.
- External costs/approvals were exercised only with an injected transport. Hardware-specific NVIDIA execution, the target server and tailnet reachability require deployment-side validation.

```sh
.venv/bin/python -m scripts.benchmark --provider mock --mode tasks --parallel 1,2
.venv/bin/python -m scripts.benchmark --provider local --model qwen2.5:7b --mode model --parallel 1,2
.venv/bin/python -m scripts.benchmark --provider local --model qwen2.5:7b --mode tasks --parallel 1,2
```

Run the local benchmarks on the machine hosting the model. On NVIDIA hardware add --gpu for utilization and VRAM samples. For comparing candidates, record quantization, context, model digest, runtime and drivers, then evaluate representative Hebrew/English work with a human-scored rubric.

## Physical-server acceptance tools

- `./scripts/server-install --dry-run --profile mock` prints the Ubuntu deployment plan.
- `.venv/bin/python -m scripts.rehearse_restore --run` builds the local app, verifies a synthetic task and file on two independent volumes, exercises rollback and removes its randomly named test projects. Requires a local Docker daemon and package registry access for a cold build.
- `.venv/bin/python -m scripts.check_server` samples a running private server without submitting work. `--inference` verifies a real local model path.
- Run host telemetry, queue/load tests and bilingual comparisons according to the [benchmark guide](BENCHMARK_GUIDE.md). [Current test results](STATUS.md)

## Development-cycle follow-up

The regression suite covers scheduler readiness after failed state publication, mounted API authentication, external destination metadata, interruption during Compose restore, and strict parsing of fenced reports. Run the full suite before updating the transfer bundle. The current suite and isolated Docker and Chrome results are recorded in [STATUS.md](STATUS.md).
