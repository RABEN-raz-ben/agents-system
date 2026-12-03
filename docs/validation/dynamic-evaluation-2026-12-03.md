# Dynamic Evaluation checkpoint · 2026-12-03

Implementation `35def7d035515d63c5f5f23227ffe8b064a07380` on `codex/dynamic-evaluation`. Work started from clean local `8901534405ae19eecc085508e2b921df5f7a635f`, which includes the local browser fix over the connector-verified upstream `8d1409aca77c4cf98821de53c05772d6d9f7f173`. Codex authored the implementation and the artifact control programs. The independent deterministic graders scored the model output on a clean revision. Validation ran on Darwin arm64 with Python 3.12.12 and disposable app and lab state.

| Evidence | Observation |
| --- | --- |
| Unit and ordinary integration | 224 unit cases, 221 passed and 3 OCI opt-in skips. Of 709 integration cases, 685 passed, 11 failed and 13 errored. The 24 failure/error test IDs exactly matched the 895-test baseline under the same local permissions. Several existing gates require Linux worker supervision, kernel limits or a qualified runtime. |
| Synthetic evaluator controls | Standard seed `receipt-standard` on the clean commit created 30 unique cases. All 20 structured-case controls passed. 10 artifact cases were blocked with no configured OCI image. The local PR command on a memory path produced 8 cases across 6 categories, with 5 passed controls and 3 blocked artifacts. |
| Transport fixtures | The live research tests passed with fixture HTTP bodies. They check support for the asserted release, source conflicts, drift, authorization paths and uncertainty. The endpoint selection code used no real public source in these tests. |
| Enforcing OCI | The focused 38-case suite passed when enabled with image `sha256:ff7a6d42c70ff81d4eb55a6f4ffa5853de4013e6bd9ebd583da096b656d3cd61`. Three tests exercised OCI. They proved app save and reload with real Chromium/SQLite, a working authored repository repair and rejection of the original bug, and paginated HTTP with denied access to a private controller. |
| Local browser | Chrome 158.0.8127.89 and Playwright CLI 0.1.25 passed `--flow dynamic-evaluation` on the clean commit. The browser changed the profile, showed outcomes, denied non-admin projection and queued a reviewed workflow. The real offline worker consumed its one-way disk receipt and ran 30 controls cases with zero model calls. The old combined `--flow laboratory` stopped at its pre-existing Linux `RLIMIT_AS` requirement. |
| Protected holdout | Deterministic controls verified commitment matching, outside-checkout scope, owner-only permissions and public packet projection. Qualification with an externally authored unseen cohort and separately administered contestant environment remains open. |

## Real local model

Ollama identified `qwen2.5:7b` as `sha256:845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e` before and after each run. No external spending. Every row below came from the clean implementation and is independent of the authored control evidence.

| Queue | Configuration | Fully passed | Calls | Tokens | Wall seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Family 5, seed `relay-real-20261203` | Gateway directly | 0/6 | 6 | 2,099 | 8.42 |
| Same queue | Relay Direct | 0/6 | 6 | 2,698 | 9.34 |
| Family 12, seed `artifact-real-20261203` | Gateway, OCI verification configured | 0/6 | 6 | 3,167 | 17.68 |

The first comparison had six comparable pairs and zero gains or regressions in full task success. Both arms had a 95% Wilson interval of 0–39.0%. Correctness of the decision fields averaged 1.00 for the direct model and 0.67 for Relay Direct. Both averaged zero on the complete per-vendor assessment. The artifact model replies were rejected at file submission intake in all six cases. The real OCI authored controls establish that the artifact verifier can accept a valid submission and reject an unrepaired starter. The real model sample establishes failure at the submission boundary. It provides no observation of its generated code running inside OCI.

The next candidate to investigate is conformance to the public output contract. Measure presence and completeness of all required records, and validate a file submission before execution. Compare the change on the recorded queue, a fresh seeded queue, and a protected novel task structure. Preserve the existing grading criteria.

## Resume

[Commands for Mac and Linux servers](../DYNAMIC_EVALUATION.md) · [Existing Codex delivery protocol](../CODEX_COMPARISON.md)

- Run the existing integration, full browser and Compose lanes on a qualified unprivileged Linux environment with the documented prerequisites. The hosted CI workflow is configured and has no run for this local-only branch.
- Run protected comparison with an independently held cohort and explicit one-time evaluator policy. Run the narrow live release lane only with approval to fetch the named sources.
- Run separately reviewed real-model comparisons for specialist, multi-agent and automatic mode, and sample the remaining artifact families with independent runtime observations. An authorized Codex comparison and production self-improvement outcomes remain open.
