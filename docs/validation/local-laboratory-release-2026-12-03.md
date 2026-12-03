# Local Laboratory release validation · 2026-12-03

Codex authored the artifact prompt and Gateway changes. Relay executed the local Laboratory runs. The existing deterministic graders scored all outcomes with synthetic task inputs in a disposable ledger. The code-repair probes executed the submitted files inside the preinstalled OCI image. The base checkout was `200d1f5` with concurrent feature changes. The candidate's Laboratory changes were uncommitted at execution.

## Artifact intake and executable repairs

The recorded family 12 seed `artifact-real-20261203` recreated six cases across Hebrew, English and three difficulty levels. Both arms used the raw Gateway, installed `qwen2.5:7b`, Docker Desktop 29.5.3 and image `sha256:ff7a6d42c70ff81d4eb55a6f4ffa5853de4013e6bd9ebd583da096b656d3cd61`. The model digest matched before and after each arm. Each arm used one case at a time, at most 85 seconds and 24,000 tokens, with 18 seconds and 4,000 tokens per case.

| Artifact generation | Admitted to OCI | Full passes | Model calls | Tokens | Wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | 1/6 | 0/6 | 6 | 4,112 | 34.34 s |
| Exact output paths and Gateway JSON mode | 6/6 | 2/6 | 6 | 2,733 | 12.81 s |

The baseline produced three replies that began with prose or code and two Markdown-fenced maps that also copied an uneditable test driver. The valid submission failed the runtime rubric. The new prompt named the exact editable path and the Gateway requested JSON. All six replies passed the unchanged intake checks. Independent runtime probes passed the two English easy and medium repairs. The other four failed behavior. The paired score had two gains, zero regressions and exact McNemar p = 0.5. This small comparison establishes a reproducible intake improvement on the measured queue. It leaves broader repair quality open.

The transport and bilingual output contract regression checks failed on the initial implementation and passed after the change. In the focused artifact, Dynamic Evaluation and strategy suites, 27 checks passed and three opt-in OCI unit cases were skipped. The measured model run separately executed the actual OCI probes. [Regression checks](../../tests/test_dynamic_artifacts.py)

## Five-strategy paired run

The fresh seed `relay-production-bilingual-20261203` selected six structured cases from families 1, 2, 3, 6, 21 and 29. The queue contained three Hebrew and three English cases and two cases of each difficulty. It tests bounded allocation, source reconciliation, planning, controlled research, synthetic conversation records and checkpoint recovery. The Laboratory replayed the exact queue on each arm. Every arm used the same verified installed `qwen2.5:7b` digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. Limits were one active case at a time, 95 seconds and 65,000 tokens per arm, and 18 seconds and 14,000 tokens per case. Arm order was fixed. There was zero external spend, and no manual correction entered the evaluation.

| Requested mode | Observed mode | Full passes | Mean correctness | Model calls | Tokens | Wall time |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Gateway | Model | 0/6 | 0.000 | 6 | 3,185 | 7.88 s |
| Relay Direct | Direct in six cases | 0/6 | 0.067 | 6 | 3,811 | 9.79 s |
| Fixed Workflow | Fixed in five completed cases and one timeout | 0/6 | 0.000 | 37 | 34,894 | 72.46 s |
| Adaptive Workflow | Adaptive in six cases | 0/6 | 0.000 | 15 | 12,793 | 28.38 s |
| Auto | Direct in six cases | 0/6 | 0.000 | 6 | 3,821 | 6.20 s |

Mean correctness counts rows for which the independent grader reported that dimension. Adaptive had one complete checkpoint list despite other misses in that case. All six pairs remained scored for full success, with zero gains and regressions in each comparison against Relay Direct. The adaptive arm used 3.36 times the tokens and 2.90 times the wall time of Direct. This result supports keeping the existing automatic path for comparable tasks. No runtime strategy settings were changed. The ordered pilot does not establish a speed advantage for Auto over raw Gateway or explicit Direct.

Peak host RAM across these strategy arms was 38,953 MiB of 65,536 MiB, and the maximum observed one-minute load at arm end was 3.43. Swap usage remained 0 MiB at every arm boundary. System CPU busy averaged 11.4% to 21.7% by arm. The highest Laboratory client peak RSS was 57.62 MiB. GPU telemetry was disabled in this run.

These measurements cover the local evaluator. Real browsing, actual cross-chat recall, model-failure recovery and the hosted Worker path require their own receipts. [Laboratory controls and commands](../DYNAMIC_EVALUATION.md)
