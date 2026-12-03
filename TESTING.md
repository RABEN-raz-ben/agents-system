# Verification

## Continuous Learning

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_cluster_learning tests.test_learning_worker
```

The database lane uses real PostgreSQL, Coordinator and queue code with synthetic answers. It exercises a full paired study, restart, promotion and rollback. Separate cases cover deduplication, foreign and expired leases, token admission, policy edits, retirement and a rejected regression. The Worker lane includes an injected local provider transport and checks response identity, isolation and resource admission. [Browser gate and study conditions](docs/CONTINUOUS_LEARNING.md#verification)

## Adaptive conversation and strategy tests

```sh
.venv/bin/python -m unittest -v tests.test_dynamic_workflow tests.test_dynamic_conversation tests.test_strategy_evolution
.venv/bin/python tests/browser/run.py --flow plan --adaptive-plan-screenshot docs/screenshots/adaptive-workflow-he.png
.venv/bin/python tests/browser/run.py --flow dynamic-evaluation
.venv/bin/python -m scripts.test_offline all --with-postgres
```

The integration lane uses disposable PostgreSQL, OpenSSL and GnuPG for cluster enrollment, TLS and encrypted backup/restore. Set `RELAY_TEST_PG_BIN` when `initdb` is outside PATH. The ordinary offline lanes require all assigned tests to run. The separate `oci` receipt requires an enforcing engine and the immutable execution fixture image. The installed-model cluster proof stays a separate opt-in `cluster-model` lane with disposable PostgreSQL, `RELAY_CONTROL_MODEL_PROOF` set to an installed model and zero external spend.

The adaptive conversation fixture runs the real scheduler, SQLite and model transport protocol with scripted responses. The Browser flow uses synthetic events and saved checkpoints. The strategy tests exercise candidate review and private grading paths with synthetic inputs. Model quality and cross-machine generalization have separate gates. [Adaptive comparison and reproduction](docs/validation/adaptive-workflow-2026-12-03.md)

## Chat interface

The chat browser flow covers the Codex error prompt, clipboard and manual-copy fallback, masked request paths, JavaScript errors, rejected promises and cancellation. It also checks the tools directory, inline sign-in errors, the first editable draft, and recovery when a message is saved but its response is lost. The history scenario filters the project picker and checks long English titles in the Hebrew mobile drawer. It switches projects from a tool and returns to the original conversation and draft. Run `.venv/bin/python tests/browser/run.py --flow chat-history` to check that signing out also clears the key, history filter and unsent draft before a second operator opens the same thread.

Run `.venv/bin/python tests/browser/run.py --flow chat-streaming` to verify that a Hebrew fragment appears while the fixture provider is paused. The browser reloads the partial answer, releases the provider, checks the final Markdown in the same bubble, and cancels a second reply.

The streaming flow injects a failed HTTP response followed by malformed events. It checks the masked stream route, the decoding stage, the terminal retry outcome and the standalone repository and reproduction context, then reconnects. The chat flow checks the clipboard and the ordered diagnostic trail when a send is accepted but its response and the next transcript read are lost. The session API test verifies that checkout diagnostics require authentication and support installations without a Git revision.

The `chat-markdown` browser flow covers mouse selection, keyboard activation and emulated touch. It checks persistent passage highlights, reopening a reply directly from its text, the floating editor's placement, editing and removal, an optional general message, draft recovery and the saved transcript. Run `.venv/bin/python tests/browser/run.py --flow chat-markdown` and optionally add `--quote-screenshot docs/chat-quote-he.png` to refresh the Hebrew example.

Run `.venv/bin/python -m unittest tests.test_research_traversal tests.test_research_links` to exercise linked-page budgets, citation provenance, abstention and authorization using disposable data and a fixture transport.

The research link fixtures also check bounded Hebrew query normalization, punctuation in technical names, and literal explanatory passages that retain qualifiers. The provider fixtures cover sanitized Wikimedia errors in HTTP and JSON responses.

Run `.venv/bin/python tests/browser/run.py --flow chat-research` to exercise local Hebrew chat with automatic search enabled, approval boundaries, in-progress indicators, source disclosure and a cited football answer. The flow checks source excerpts on hover, keyboard focus and touch, and verifies that the source link opens in a new tab. It also checks that a challenged news search returns a short reply without source cards and that the result survives reload. It uses Chromium, the real chat API, Mock inference and an offline web transport. The platform flow saves a message, reloads the chat and checks retrieval in a new conversation.

Run `.venv/bin/python -m unittest tests.test_web_intent tests.test_chat_research tests.test_research_evidence` for bilingual local routing under a deliberately over-eager classifier, dated news, Open-Meteo priority for the Gan Yavne rain question, explicit searches, approved follow-ups and provider denial or exhaustion. The chat tests use the production routes, disposable SQLite and synthetic provider responses.

Run `.venv/bin/python tests/browser/run.py --flow chat` for first-send recovery, keyboard navigation, tool search, responsive history, themes and Markdown rendering. The code fixture checks syntax colors, exact Unicode clipboard text, literal HTML and the direction of Python containing Hebrew identifiers. Use `--flow appearance` to check for clipped or overlapping controls and mismatched theme colors in Hebrew and English across eight viewport sizes, including landscape and a shortened phone viewport, in both color schemes. The full runner also exercises task, conversation, integration, memory, scheduling, workspace, repository, development, managed application and skill workflows using disposable state. Use `--flow dashboards` for the console through workspace scenarios.

The appearance flow checks the [RABEN palette](docs/RABEN_BRAND.md) at runtime, including the page and browser chrome on a reload before the app module starts. The chat flow checks project switching from the welcome screen, keyboard access to loaded history and keyboard selection in the tools directory. To refresh the README captures, use `--home-screenshot`, `--home-mobile-screenshot` and `--work-tools-screenshot` with the chat flow. Use `--chat-sources-screenshot`, `--chat-sources-mobile-screenshot` and `--source-preview-screenshot` with the chat-research flow. Each flag accepts an output path.

## Phase 14 Cloud qualification

Use the twelve-scenario matrix for commands and independent pass conditions. The component suites use disposable state. The website fixture also runs real Chromium against the actual static delivery frame. The live website gate grades the bytes returned from Relay independently. Managed application tests exercise private HTTP and actual SQLite with a scripted design. Only an independently graded output from an installed, identified model counts for autonomous delivery.

```sh
python -m tests.website_fixture --cli "$(command -v playwright-cli)" --output output/qualification/website-fixture.json
python -m scripts.benchmark --provider mock --mode tasks --parallel 1 --repeat 1
```

The Cloud OCI capability check must pass before untrusted builds can execute. Ordinary Compose health and volume restore do not establish enforcement. Use held scheduling for recovery and repeat the CLI, storage, private-network and hardware checks on the target. [Acceptance matrix and commands](docs/PHASE14_ACCEPTANCE.md) · [Model evaluation](docs/MODEL_EVALUATION.md) · [Operations](DEPLOYMENT.md)

## Phase 13 controlled improvement

Run the following on a provisioned Cloud checkout. Use a fresh path per receipt. The first gate exercises the production lab CLI and verifies actual planner decisions before staging, after staging and after rollback. The focused test suite includes fixture model/OCI transport for generated software patches and fake public metadata feeds. The browser gate includes the administrator dashboard on real Chromium.

```sh
results=$(mktemp -d)
.venv/bin/python -m scripts.accept_general_lab --output "$results/general.json"
.venv/bin/python -m scripts.validation_evidence improvement-lab --output "$results/lab.json"
.venv/bin/python -m scripts.validation_evidence browser --output "$results/browser.json"
```

To reproduce the historical failures without applying the Phase 13 patch, use a detached checkout of the recorded Phase 12 commit. Run this from the Cloud repository root. Both predictions must agree on each case. The frozen public cohort contains no private project data.

```sh
checkout="$PWD"
base=$(mktemp -d)
git worktree add --detach "$base" 3ba114f862ef49b024fdf68e22fa2d1333305420
(cd "$base" && "$checkout/.venv/bin/python" - "$checkout/lab/fixtures/config-heldout-v1.json" <<'PYTHON'
from collections import Counter
from pathlib import Path
import json, sys
from agents import AgentRegistry
from orchestration.goals import heuristic_mode
counts = Counter()
for case in json.loads(Path(sys.argv[1]).read_bytes())["cases"]:
    def predict():
        registry = AgentRegistry.load()
        if case["family"] == "workflow":
            return heuristic_mode(case["goal"], registry)
        return registry.ranked(case["goal"])[0].id
    answer = predict()
    assert answer == predict()
    counts[(case["family"], answer == case["expected"])] += 1
print(counts)
PYTHON
)
git worktree remove "$base"
```

For live prompt and model-routing qualification use two explicitly approved installed model identities and a literal loopback endpoint. Run the software pilot with an enforcing immutable OCI image and an installed model. Keep failed prerequisites and fixture attribution in separate receipts. Public feed qualification needs separately reviewed exact sources. [Model, stage and scheduler commands](docs/GENERAL_IMPROVEMENT.md) · [Software generation command](docs/LAB.md#generate-a-scoped-software-candidate)

## Phase 12 project skills and recurring workflows

From a provisioned Codex Cloud checkout, create fresh private receipts for the API and browser gates. The API tier uses synthetic role credentials, temporary SQLite databases and injected provider transports. The skills browser flow uses real Chromium, Relay endpoints and reviewed deterministic steps.

```sh
results=$(mktemp -d)
.venv/bin/python -m scripts.validation_evidence project-skills --output "$results/project-skills.json"
.venv/bin/python -m tests.project_retrieval_cohort --output "$results/bilingual.json"
.venv/bin/python tests/browser/run.py --flow skills
```

A passing API tier requires zero skips, errors and failures. The independent scenarios compare skill results to separately created project records, inspect the origin and contents of a derived draft, reject foreign receipts and stale capabilities, and verify that duplicate schedule submissions and a Relay restart preserve the same execution receipt. The GitHub protocol checks use a synthetic repository and assert the reviewed destination, dispatch count and returned branch revision.

The bilingual cohort has 16 cross-language queries evenly distributed across infrastructure, application design, operations and project decisions. The threshold is 12/16 correct records in the top three, including at least 4/8 in each direction. All 16 same-language controls must rank first, both absent topics must return no records and every result must belong to the queried project. The evaluator records the corpus digest, per-direction and per-topic counts, median and p95 request times, and commit. The corpus stays under tests and outside the runtime image.

To reproduce the historical comparison, point the same evaluator at a fresh detached checkout of the Phase 11 implementation. Exit code 1 records its historical failure against the Phase 12 cross-language threshold. The evaluator also checks the original-language controls on that checkout.

```sh
baseline_dir=$(mktemp -d)
git worktree add --detach "$baseline_dir" 55851f3c9df0b1b94eb185963ab26c68832e5f31
PYTHONPATH="$baseline_dir" .venv/bin/python tests/project_retrieval_cohort.py --output "$results/bilingual-baseline.json"
git worktree remove "$baseline_dir"
```

Live GitHub, HTTP, MCP and optional inference checks remain **BLOCKED** without an authorized disposable external destination and scoped credentials or an approved installed local model. To qualify a live read after authorization, configure the disposable project integration for its single destination, inspect the exact operation and parameters, obtain the administrator's approval, and compare the returned revision or value with an independent read. A live write needs explicit authorization for that write and an independently verified receipt from its destination. Keep credentials and provider payloads outside evidence. [Capability gates](docs/PROJECT_SKILLS.md)

## Phase 11 managed applications

Run the infrastructure and browser gates in a fresh Codex Cloud checkout. Use an unprivileged Linux worker with process limits, Unix sockets, loopback HTTP and SQLite 3.37 or newer. For browser checks use the locked Playwright CLI and installed Chromium described below. Each receipt needs a fresh filename.

```sh
results=$(mktemp -d)
.venv/bin/python -m scripts.validation_evidence managed-application --output "$results/managed-application.json"
.venv/bin/python -m scripts.validation_evidence browser --output "$results/browser.json"
```

The managed-application tier exercises SQLite CRUD and additive migrations, including rollback after a failed migration and stable record IDs. It runs real HTTP workers, tests reader and editor permissions, checks process expiry and restart, and installs and migrates a downloaded portable release in disposable state. The Relay conversation tests supply scripted design responses. A pass requires all selected tests to run with zero skips, errors and failures. The receipt contains aggregate counts and the SQLite version.

The eighth browser flow takes an equipment inventory through two scripted design turns, exact administrator review, a real managed application and an additive update. Chromium exercises login, editor CRUD, search, filters, dashboard counts, denial of a reader write and persistence of the original record ID. The focused command saves a private screenshot.

```sh
.venv/bin/python tests/browser/run.py --flow application --application-screenshot "$results/equipment.png"
```

The autonomous CRM gate separately submits the original Hebrew request and a follow-up to Relay. Its supervisor checks the provider identity and calls, exercises live application records and role denials, checks browser behavior at 390 and 1280 pixels, and tests the exported release against fresh storage and a prior installation. The opt-in command permits up to two actual attempts against the specified local model. Keep all outcomes in the receipt. A connection refusal records the attempted model path and its blocker. The preflight command checks the local inventory without submitting a goal. [Managed application criteria](docs/MANAGED_APPLICATIONS.md)

```sh
.venv/bin/python -m scripts.accept_managed_crm --output "$results/crm-preflight.json"
# Run with the approved local model on the selected Cloud host.
.venv/bin/python -m scripts.accept_managed_crm --run-local-model --attempts 2 --output "$results/crm.json"
```

Keep each run's sibling artifact directory private. To check an already running, operator-authorized project, supply its Relay administrator token through the `ADMIN_TOKEN` environment variable and select a fresh private output directory. The preview check obtains project-bound access, signs in as a reader and captures desktop and mobile screenshots of actual project data.

```sh
.venv/bin/python -m scripts.check_application_preview --relay-url http://127.0.0.1:8780 \
  --project "$project" --output "$results/private-preview"
```

## Phase 10 development environments

Use the approved public Bottle wheel fixture and synthetic projects in the selected Codex Cloud environment. Each invocation needs a fresh output filename. Obtain the immutable execution `image` ID with the execution image build below. The runtime gate checks the daemon before any project install or application code runs.

```sh
results=$(mktemp -d)
.venv/bin/python -m scripts.test_offline all
.venv/bin/python -m scripts.accept_development acquisition --allow-wheel-download --output "$results/acquisition.json"
# Select the trusted Cloud registry proxy explicitly when required.
.venv/bin/python -m scripts.accept_development acquisition --cloud-registry-proxy --allow-wheel-download --output "$results/proxied-acquisition.json"
.venv/bin/python -m scripts.accept_development runtime --image "$image" --cloud-registry-proxy --allow-wheel-download --output "$results/runtime.json"
```

The acquisition gate uses real HTTP, a Unix broker and an independent wheel metadata check. The runtime gate additionally requires two fresh rounds of build, test, lint and isolated browser observations, plus independent checks of the downloaded archives. The browser UI tier uses synthetic registry bytes and simulated project commands. [Acceptance criteria](docs/DEVELOPMENT_ENVIRONMENTS.md)

## Phase 9 repository engineering

Run the existing offline, browser, app-container and OCI tiers, then collect the repository-specific receipts below. Use a fresh output directory per execution. The fixture uses HTTP, SQLite, a Unix socket and managed source files. Its scripted provider and sandbox supply deterministic decisions and check results. The historical report fixture derives its parser branch from Relay's own pre-fix source.

```sh
results=$(mktemp -d)
.venv/bin/python -m scripts.validation_evidence repository-fixture --output "$results/workflow.json"
.venv/bin/python -m scripts.accept_repository_model --image "$image" --output "$results/model-preflight.json"
# With approved local weights and an enforcing Cloud broker, use a fresh filename.
.venv/bin/python -m scripts.accept_repository_model --image "$image" --run-local-model --output "$results/model.json"
```

Set `image` to the immutable execution image ID from the OCI build below. The live gate requires original tests, independently graded invoice repair, a subsequent coordinated discount feature and the historical report-fence regression. It requires actual local provider provenance, a stable model digest and zero external spend. Its default invocation only checks prerequisites. [Acceptance criteria and historical source](docs/REPOSITORY_ENGINEERING.md)

## Local Linux validation on macOS

The managed preview tests exercise Linux pidfds, process identity and kernel-enforced worker restrictions. The isolated evaluator also needs an enforceable virtual address-space limit. Run the complete offline suite as a non-root user on Linux. On macOS, use Docker Desktop with a locally prepared Linux validation image containing Python 3.12, the dependencies in `requirements.txt`, Git, Docker CLI with Compose, Poppler and standard shell utilities including tar and sha256sum. Node is used by optional browser-tool probes. The image must permit UID 65532 to create temporary files and run child processes.

From the checkout, run `./scripts/test_offline_linux IMAGE` with the tag or ID of that local image. The launcher copies the current contents of Git-tracked files, including staged new files. Stage a new fixture before running it. The container uses private temporary storage, loopback networking and no host Docker socket. The exit status covers both offline lanes, including unexpected skips. Browser, OCI and real-model checks have their own commands below.

## Phase 8 Cloud validation

Use a fresh feature checkout in the remote Codex Cloud environment. With Python 3.12 available, `./scripts/setup` installs the hashed dependencies and initializes disposable settings. A provisioned checkout can reuse its matching venv. Run from the repository root. The offline baseline requires Git, Unix sockets, the Compose CLI, `sha256sum` and Poppler's `pdftotext` for the integration cases that exercise those tools.

```sh
.venv/bin/python -m pip check
.venv/bin/python -m scripts.check_validation_inputs
.venv/bin/python -m scripts.test_offline all
mkdir -p output/validation
.venv/bin/python -m scripts.validation_evidence unit --output output/validation/unit.json
.venv/bin/python -m scripts.validation_evidence integration --output output/validation/integration.json
.venv/bin/python -m scripts.validation_evidence container --output output/validation/container.json
.venv/bin/python -m scripts.validation_evidence browser --output output/validation/browser.json
```

The suite inventory assigns each discovered unittest to one lane. `all` runs unit and integration. Named lanes require zero skips. Three tests that need an immutable execution image have a separate OCI gate. The container command builds only the app and rehearses Mock persistence on a disposable Compose project. It requires a local Docker daemon, Compose and access to the pinned build inputs. The browser command uses the locked CLI setup in the browser section below. Run the following checks independently.

```sh
# Use an approved Cloud Docker daemon with enforced resource limits.
docker --host=unix:///var/run/docker.sock build \
  --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt \
  --iidfile /tmp/relay-execution-iid -f infrastructure/Execution.Dockerfile .
.venv/bin/python -m scripts.validation_evidence oci --image "$(cat /tmp/relay-execution-iid)" \
  --output output/validation/oci.json

# Read-only check for an already installed local qwen2.5:7b. No download.
.venv/bin/python -m scripts.validation_evidence real-model --output output/validation/model-preflight.json
# On an authorized Cloud loopback server with the matching local weights, run the four-case task gate.
.venv/bin/python -m scripts.validation_evidence real-model --run-local-model --output output/validation/model.json
```

The receipt command returns 0 for VERIFIED, 1 for FAILED and 2 for BLOCKED. Preserve a failed or blocked receipt under its own run directory before retrying. The real-model gate requires all four task answers to match, actual local calls and zero external spend. This workload measures exact answers on public fixtures. Other autonomy claims have their own end-to-end criteria. [Contract](docs/NEXT_ITERATION_CONTRACT.md) · [Latest receipts](docs/NEXT_ITERATION_STATUS.md) · [Capability-specific gates](docs/VALIDATION_BACKLOG.md)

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

### Per-commit checks

`./scripts/setup` installs repository-local `post-commit` and `post-merge` hooks. To enable them in an already configured checkout, run `.venv/bin/python -m scripts.commit_checks --install`. With an existing hook or a custom hooks directory, add `.venv/bin/python -m scripts.commit_checks` to the existing post-commit hook and to post-merge for non-squash merges. Run setup in each worktree that needs a Python environment.

The hook uses the checkout's Python dependencies and tests the recorded SHA in a temporary clone, including after a partial commit. It runs unit and integration checks on Linux and the unit lane on macOS. The terminal reports each lane, commit and test count. A failure leaves the commit available for inspection. To reproduce it, check out the reported SHA and run `.venv/bin/python -m scripts.test_offline unit` or `.venv/bin/python -m scripts.test_offline integration`. Updating the dependency lock requires running setup again.

GitHub Actions runs both offline lanes on Linux for intermediate commits in a branch push. The tip receives unit, integration, browser, Compose restore, tracked-input and host installer checks. Pull requests exercise the proposed merge. Each intermediate revision uses its own checkout and dependencies, with up to four groups in parallel. The Actions run retains per-revision receipts for 14 days. If the push payload is incomplete, CI uses the Git range between the old and new tips. A range above 4,096 revisions or an incomplete first push without a previous tip requires smaller batches. [Validation workflow](.github/workflows/checks.yml)

Run from the release checkout after setup.

```sh
.venv/bin/python -m pip check
.venv/bin/python -m scripts.test_offline all
docker compose --profile cpu --profile gpu config --quiet
```

The discovery suite uses temporary data and injected HTTP transports. It requires no running model server, GPU or paid key.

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

Run `.venv/bin/python -m tests.browser.mac_login --cli /path/to/playwright-cli` for Mac quick sign-in. The fixture uses a disposable Relay, two isolated Chrome profiles and synthetic credentials. It checks pairing, persistence after quitting Chrome, one-click operator access, manual viewer access, forgetting the browser and rejection of a used invitation.

Use `--flow console` to exercise the task desk, including its delegation ceiling, cancellation and follow-up. The chat and plan scenarios check strength selection, retry persistence and the team shown on each turn.

Use `--flow integrations` to check that a newly created project appears as the active project in the chat sidebar. The scenario continues through role-scoped approval, the saved research report, and the exact fixture transport call sequence. It uses the same checks in a fresh standalone run and in the full suite.

In Codex Cloud, use an installed Google Chrome or Chromium, Node 20 or later and the locked Python environment. Install the integrity-locked Playwright CLI and its two dependencies into a disposable directory, then run the eleven browser flows.

```sh
browser_tools=$(mktemp -d)
cp tests/browser/package.json tests/browser/package-lock.json "$browser_tools/"
npm ci --prefix "$browser_tools" --cache "$browser_tools/cache" --ignore-scripts --no-audit --no-fund
PATH="$browser_tools/node_modules/.bin:$PATH" .venv/bin/python -m scripts.validation_evidence browser --output output/validation/browser.json
```

The direct command is `.venv/bin/python tests/browser/run.py`. Use `--cli` or `--browser-executable` for executables outside PATH. A missing CLI or browser yields exit 2 before the fixture starts. For the receipt to pass, the appearance, chat, console, integrations, memory, automations, workspace, repository, development environment, managed application skills and laboratory scenarios must all succeed. The repository scenario uses the real API, SQLite and Unix broker transport with a scripted model transport and simulated sandbox test results. Run it alone with `--flow repository`. The development flow checks project inspection, dependency approval, download integrity and build and failure receipts through the real API and private broker. It uses a synthetic test catalog, injected registry transport and scripted sandbox results. Select it with `--flow development`.

A failed browser receipt can include `last_scenario` for the last JavaScript scenario started and `browser_failure` for an allowlisted failed stage and its scenario when known. The integrations flow distinguishes the JavaScript scenario, the saved-report check, the transport ledger, and the browser transition to chat research. Receipts contain only fixed identifiers from these diagnostics.

The runner starts a disposable loopback server with Mock inference, creates ephemeral credentials and storage, and cleans up its own browser session and process. An injected legacy session response checks that serving the new assets from an older process keeps the existing task desk available. The remaining flow uses the actual API. It checks Hebrew RTL sign-in, knowledge creation and pagination, the two assigned specialists and their manager, draft preservation, active cancellation, a delayed receipt during a project switch, running a saved recipe, English layout at 390 pixels and a native file-deletion confirmation. Dismissing the dialog preserves the synthetic file. Accepting it removes that same file through the real API. The conversation scenario creates a saved project and thread, checks live progress through SSE, stops and resumes the same run, views verification and evidence, and reopens the thread to send a follow-up. Use `--mobile-screenshot docs/chat-mobile-he.png` for the 390px layout, `--code-screenshot docs/chat-code-he.png` for the synthetic Python example, `--home-screenshot docs/chat-home-he.png` for the welcome screen and `--screenshot docs/conversations-he.png` for a completed synthetic conversation.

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

## Dynamic Evaluation

The dynamic evaluator's tests run in the existing offline lanes. Use `python tests/browser/run.py --flow dynamic-evaluation` for the new admin UI and reviewed workflow. Set `RELAY_DYNAMIC_TEST_IMAGE` for the explicitly approved OCI probes. [Reproduction and coverage](docs/DYNAMIC_EVALUATION.md#files-and-verification)

## Distributed Relay

The shared coordinator tests use disposable PostgreSQL via `python -m scripts.cluster_test_database`, including independent worker processes, sync recovery and encrypted backup restore. [Exact commands](docs/DISTRIBUTED_RELAY.md#test-entry-points)

## Shared RABEN Relay

The disposable PostgreSQL lane includes two full Relay companion applications, v1-to-v2 schema upgrade, hostname-verified TLS and invitation/credential isolation. [RABEN enrollment](docs/RABEN_SHARED_RELAY.md)
