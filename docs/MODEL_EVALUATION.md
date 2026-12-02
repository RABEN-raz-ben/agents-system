# Phase 14 model evaluation

The subsequent [model evidence audit](audits/2026-12-01-model-evidence/REPORT.md) records the schema 3 benchmark, the independent replay of contradictory summaries and the current loopback inventory gate. The measurements below belong to the Phase 14 revision.

**Current real-model quality is BLOCKED.** The Codex Cloud loopback inventory did not confirm an installed `qwen2.5:7b`. The exact-answer benchmark sent no inference requests. During development two bounded CRM attempts reached the configured local route, each recording one uncertain reservation and zero model responses. The final clean CRM gate stopped before either submission because it could not confirm a local-only model identity. The follow-up had no accepted application to extend. Website and repository challenges also require an enforcing OCI engine. No successful model generations, autonomous repairs, model-quality gain or GPU throughput measurement were observed on this revision. [Model gate](validation/phase14/real-model.json) · [Final CRM gate](validation/phase14/crm.json) · [Development attempts](validation/phase14/development-crm.json) · [Website](validation/phase14/website.json) · [Repository](validation/phase14/repository-model.json)

## Reproduce a managed CRM acceptance profile

Profile v1 runs the existing `hebrew-inquiries-v1` two-turn CRM workload. Use a trusted, operator-controlled Ollama instance with an already installed model. The default is `qwen2.5:7b` at `http://127.0.0.1:11434/v1`. The historical four-case benchmark, repository and website gates retain their own pinned cohorts. Model replacement in CRM produces a receipt under the selected name and digest. [Acceptance CLI](../scripts/accept_managed_crm.py) · [Model selection](../scripts/acceptance_profile.py)

From the checkout, select the installed name and the exact loopback endpoint. Use a fresh receipt name each time. The grader needs Node, local Chromium and the Playwright dependencies pinned in [the browser lockfile](../tests/browser/package-lock.json). Put the installed `playwright-cli` on PATH, or pass its local executable with `--cli` to both commands. Select the CLI used by the browser qualification on that host. Accepted model tags use letters, digits, periods, underscores, colons and hyphens, with a 120-character limit.

```bash
relay_model=qwen2.5:7b
relay_endpoint=http://127.0.0.1:11434/v1
relay_cli=playwright-cli
run_dir="$(mktemp -d)"
.venv/bin/python -m scripts.accept_managed_crm --preflight --attempts 1 \
  --model "$relay_model" --endpoint "$relay_endpoint" --cli "$relay_cli" \
  --output "$run_dir/readiness.json"
```

Preflight reads only `GET /api/tags` from the specified literal loopback address, inspects the host and resolves browser package metadata. Exit 0 with `READY` means the prerequisites for an authorized attempt were observed. Exit 2 with `BLOCKED` lists technical prerequisites under `readiness.blockers`. With neither mode flag the historical CLI performs no inference and reports missing opt-in when the prerequisites are available. An invalid selector exits 2 before contacting the endpoint.

| Code | What to check |
|---|---|
| `endpoint_unavailable` | Check the selected port and that this host can reach its own Ollama listener. |
| `model_missing` | A valid inventory has no entry for the exact name. Choose an already installed local tag. |
| `identity_unverified`, `digest_mismatch` | Inspect the runtime, unique local manifest and expected digest. Remote-backed entries, ambiguous JSON and invalid digests cannot authorize a run. |
| `unsupported_platform`, `managed_isolation_unavailable` | Use an unprivileged Linux worker with SQLite STRICT, process identity, pidfds and kernel support for no-new-privileges. |
| `browser_tools_unavailable` | Inspect the four booleans in `readiness.host.browser` and the CLI path. |
| `local_run_requires_opt_in` | After checking model identity and limits, an operator can explicitly authorize local inference. |

After `READY`, review the identity and the budget. Only on an authorized host, run the following against the same service. The command pins the digest from the reviewed receipt. An operator with an independently recorded digest can pass that same `--expected-digest sha256:…` at preflight as well.

```bash
relay_digest="$(.venv/bin/python -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["status"]=="READY"; print(r["model"]["digest"])' "$run_dir/readiness.json")"
.venv/bin/python -m scripts.accept_managed_crm --run-local-model --attempts 1 \
  --model "$relay_model" --endpoint "$relay_endpoint" --expected-digest "$relay_digest" \
  --cli "$relay_cli" --output "$run_dir/acceptance.json"
```

**Budget and acceptance.** One attempt comprises two sequential Hebrew requests. Each turn allows 32,000 accounted tokens, up to two design calls, 4,096 output tokens per call, 75 seconds per model request, a 180-second Relay deadline and a 200-second observation timeout. The local route has zero provider spend and no external fallback. The historical CLI default caps attempts at two. A qualifying result requires both revisions, operator adoption, real API and browser behavior, persistence, reader denial, portable install and migration, and a final check of the same digest. A preflight does not launch the native worker or the browser. The attempt exercises actual enforcement. [Independent grader](../scripts/accept_managed_crm.py) · [Linux worker](../execution/app_runtime.py)

**Trust and failure evidence.** The operator selects a genuine local Ollama service. Its unique non-remote inventory digest is checked before and after successful generation, and the gateway requires an unambiguous matching response name. This proves consistency with that service's inventory. An HTTP service under someone else's control can imitate both interfaces. An injected transport is marked simulated, and replay tests must be reported as transport evidence. The gate pins the initial observation when an expected digest is omitted. Failed receipts identify the stage, confirmed submission if known, accounted usage and uncertain calls as available. `accounted_tokens` includes Relay's reservations or estimates where applicable. `estimated_replies` and `truncated_replies` are null for incomplete historical metadata. A nonempty descriptor requires positive reported or estimated output accounting to qualify. An interrupted observer can leave consumption unknown. The portable reproduction command assumes the pinned CLI is on PATH and requires a fresh output file. Receipts and generated artifacts stay private by default. [Accounting checks](../tests/test_managed_model_proof.py)

| Component | Deployment and scope |
|---|---|
| Workbench and API | The native Python 3.12 launcher is documented for macOS. The current phase tested the API on Linux. The existing server guide also describes access to a loopback UI via an approved SSH tunnel. |
| Inference | The gate reads Ollama on the same host as Relay. A Mac or Linux host needs a separately verified local installation. Changing runtimes or selecting a paid provider requires a different qualification. |
| Managed applications | The CRM grader, Relay and the unprivileged managed-apps-only broker run together on Linux. An isolated Linux environment on Apple Silicon must pass the same preflight and behavioral checks. |
| Untrusted project code | Repository and website challenges require the separate broker, an installed immutable OCI image and enforcing limits. Native Linux and Docker Desktop have to pass their respective OCI gate. CRM has no dependency on that engine. |
| Browser | CRM needs local Chromium, Node and the pinned Playwright packages on its grading host. Desktop and mobile viewports in Chromium do not qualify a physical Mac. |

[Deployment topologies](SERVER_ACCEPTANCE.md) · [Managed applications](MANAGED_APPLICATIONS.md) · [OCI engineering gate](ENGINEERING.md)

## What changed since the baseline

On the original Phase 13 revision the benchmark selected a local model by name and did not insist on a matching response field. The current local benchmark rejects missing or mismatched response model names. The quality gate also requires the same unique non-remote installed digest before and after generation, real transport, positive call counts, exact outputs for all four named cases, zero uncertain calls and zero spend. Injected transports can test scoring. Their reports are ineligible for local-model acceptance. A direct benchmark records response-name checks; the evidence wrapper supplies the inventory digest checks. [Baseline observations](validation/phase14/baseline.json) · [Control tests](validation/phase14/integration.json)

The simulated task benchmark exercises admission, planning, two registered workers, synthesis and accounting. Mock returns no numerical quality score. The deterministic improvement lab measures routing decisions and can reject a regressing configuration. Those results describe software behavior. Historical performance on another machine, model or revision cannot establish current quality. [Mock workload](validation/phase14/mock-benchmark.json) · [Lab outcome](validation/phase14/project-readiness.json) · [Prior hardware results](../HARDWARE_REQUIREMENTS.md)

## On the private server

1. Record the reviewed Git SHA, inference runtime and container digest, GPU/driver, CPU/RAM, free disk, model name, exact installed digest, license and resource budget. Keep inference private and external fallback disabled.
2. Exercise the four-case public exact-answer gate, the two-turn independent CRM grader, the standalone website grader, repository regression grader and cross-conversation recall. Preserve every failure, timeout, refusal and intervention. Separate generated output, independent checks and operator adoption.
3. Measure cold and warm latency, p50/p95, tokens per second, peak RAM/VRAM, GPU placement and errors at fixed concurrency. Repeat on the same build and inputs before comparing alternative models. Predeclare workload and thresholds before the comparison.
4. Rehearse replacement and rollback using existing local model identities. Record prior and new model digests and restored behavior. A download, paid provider run or production configuration change requires separate operator authorization.

[Replay commands](PHASE14_ACCEPTANCE.md#reproduce) · [Model administration](../MODEL_COMPATIBILITY.md) · [Server measurement](SERVER_ACCEPTANCE.md)

## Qualify delivery with one identified local model

From a clean feature checkout, use the same local model identity across the website, repository and CRM challenges. Set `relay_image` to the installed immutable execution image, `relay_model` to the local model tag and `relay_endpoint` to its literal loopback URL. Keep the result directories private. For registered checks of Relay's own repository, build the optional `relay-checks` target in `infrastructure/Execution.Dockerfile`. It includes Git and the project's locked Python dependencies. Acquire the resulting image ID locally when registering the check. An image build establishes tool availability. On the unchanged upstream revision, a packaging rehearsal with the pinned tree and read-only container passed 139 unit tests. The integration lane's 633 cases produced three failures, three errors and one skip. Git hook, installer and tool-shim tests require executable files in their temporary directories, and the image lacks the Compose CLI used by one case. Keep the normal Cloud integration suite as a separate gate. The resource-enforced broker job still requires a qualifying engine.

```bash
.venv/bin/python -m scripts.qualify_delivery --model "$relay_model" --endpoint "$relay_endpoint" \
    --image "$relay_image" --cli playwright-cli --output /tmp/relay-delivery-preflight
```

The default checks inventory, OCI and browser prerequisites without submitting model requests. Read each lane receipt and the summary. The CRM can run on its managed Linux worker even if the website and repository lanes are blocked. After a ready observation, use a fresh private directory and the reviewed digest for an authorized local attempt.

```bash
.venv/bin/python -m scripts.qualify_delivery --model "$relay_model" --endpoint "$relay_endpoint" \
    --expected-digest "$relay_digest" --image "$relay_image" --cli playwright-cli \
    --run-local-model --output /tmp/relay-delivery-live
```

The website and CRM get one attempt each. The repository gate runs its fixed initial repair, subsequent change and historical repair. Each lane retains its receipt. The summary requires every lane to verify on one clean revision and pins the model again before reporting success. The original standalone CLIs and their default model selection remain available.
