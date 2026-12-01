# Phase 14 model evaluation

The subsequent [model evidence audit](audits/2026-12-01-model-evidence/REPORT.md) records the schema 3 benchmark, the independent replay of contradictory summaries and the current loopback inventory gate. The measurements below belong to the Phase 14 revision.

**Current real-model quality is BLOCKED.** The Codex Cloud loopback inventory did not confirm an installed `qwen2.5:7b`. The exact-answer benchmark sent no inference requests. During development two bounded CRM attempts reached the configured local route, each recording one uncertain reservation and zero model responses. The final clean CRM gate stopped before either submission because it could not confirm a local-only model identity. The follow-up had no accepted application to extend. Website and repository challenges also require an enforcing OCI engine. No successful model generations, autonomous repairs, model-quality gain or GPU throughput measurement were observed on this revision. [Model gate](validation/phase14/real-model.json) · [Final CRM gate](validation/phase14/crm.json) · [Development attempts](validation/phase14/development-crm.json) · [Website](validation/phase14/website.json) · [Repository](validation/phase14/repository-model.json)

## What changed since the baseline

On the original Phase 13 revision the benchmark selected a local model by name and did not insist on a matching response field. The current local benchmark rejects missing or mismatched response model names. The quality gate also requires the same unique non-remote installed digest before and after generation, real transport, positive call counts, exact outputs for all four named cases, zero uncertain calls and zero spend. Injected transports can test scoring. Their reports are ineligible for local-model acceptance. A direct benchmark records response-name checks; the evidence wrapper supplies the inventory digest checks. [Baseline observations](validation/phase14/baseline.json) · [Control tests](validation/phase14/integration.json)

The simulated task benchmark exercises admission, planning, two registered workers, synthesis and accounting. Mock returns no numerical quality score. The deterministic improvement lab measures routing decisions and can reject a regressing configuration. Those results describe software behavior. Historical performance on another machine, model or revision cannot establish current quality. [Mock workload](validation/phase14/mock-benchmark.json) · [Lab outcome](validation/phase14/project-readiness.json) · [Prior hardware results](../HARDWARE_REQUIREMENTS.md)

## On the private server

1. Record the reviewed Git SHA, inference runtime and container digest, GPU/driver, CPU/RAM, free disk, model name, exact installed digest, license and resource budget. Keep inference private and external fallback disabled.
2. Exercise the four-case public exact-answer gate, the two-turn independent CRM grader, the standalone website grader, repository regression grader and cross-conversation recall. Preserve every failure, timeout, refusal and intervention. Separate generated output, independent checks and operator adoption.
3. Measure cold and warm latency, p50/p95, tokens per second, peak RAM/VRAM, GPU placement and errors at fixed concurrency. Repeat on the same build and inputs before comparing alternative models. Predeclare workload and thresholds before the comparison.
4. Rehearse replacement and rollback using existing local model identities. Record prior and new model digests and restored behavior. A download, paid provider run or production configuration change requires separate operator authorization.

[Replay commands](PHASE14_ACCEPTANCE.md#reproduce) · [Model administration](../MODEL_COMPATIBILITY.md) · [Server measurement](SERVER_ACCEPTANCE.md)
