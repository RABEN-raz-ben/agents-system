# Adaptive Learning Engine review

Codex authored the changes and ran the checks in the selected Linux Cloud environment. Relay executed normal scheduling, lease transitions, grading, persistence and browser API actions. The synthetic contestant and scripted local-provider transport supplied test responses. The independent structured grader and behavioral verifier supplied evaluation. Protected tasks, real model responses and private data were absent from these fixtures.

## Starting revisions

The workspace was clean on branch `work` at `58598bef9637b50f8f3a8fa286b52098d70884c2`. After fetching, `origin/main` pointed to the same commit. The explicit fetch of `9501848c5a863001d55253b9906e360a19649788` succeeded. Both lines share `99e4c49467b2fab8ff66b2305379cfbb0ec4bdb9`. Main added archive integrity and the duplicate-case-ID checks in Lab. The experiment line added sessions, exploratory selection, profile limits and scoped Runtime policy. Its PR #6 closed without merge. This change keeps main's Lab duplicate-ID protection, adds a compatible opt-in receipt and study plan, and selectively integrates the Runtime policy path with evidence binding, explicit denial and rollback. Project and lease state use the existing pull-driven Coordinator queue.

The supplied six-pair Mac pilot remains operator-reported context. It recorded 0/6 baseline and 1/6 raw-model passes on `qwen2.5:7b`, one call per arm and pair, one paired gain and no loss. Dynamic was requested and the actual modes were two Direct and four Specialist. Reported baseline usage was 3,851 tokens and 17.596 seconds of execution. Candidate usage was 2,498 tokens and 8.393 seconds. The reported exact two-sided McNemar p was 1. The record ended after screening. The full case receipts were unavailable, so this review attributes no root cause or quality benefit to the pilot.

## Verification

| Check | Scope |
| --- | --- |
| Baseline | `python -m scripts.test_offline all --with-postgres` ran 1,058 checks at the starting revision with disposable PostgreSQL 17.12 and zero failures or skips. |
| Offline | `python -m scripts.test_offline all --with-postgres` passed 1,102 checks at schema 9, with 323 unit and 779 integration checks and zero skips. A preliminary run caught the Worker negotiation assertion during integration. The final behavior verifies a legacy-safe first heartbeat and negotiated v2 capability. |
| Lifecycle | `python -m scripts.cluster_test_database python -m unittest -v tests.test_adaptive_learning` covers a full 156-lease synthetic adaptive study, same-input arms, fail-closed receipts, quota and stale leases, recovery, legacy migration, subsequent hypotheses and replay. A negative control tampers with the frozen rule and another supplies duplicate case scores. |
| Model transport | `python -m unittest -v tests.test_learning_worker` runs bounded raw and detached scripted local transport checks. The proposal integration dispatches a separate one-call Gateway fixture and requires operator validation and approval. |
| Browser | `python -m tests.browser.run --flow control-plane` and `--flow cluster` passed with disposable PostgreSQL 16.2 and Chromium 156.0.8078.79. The control plane exercised existing admin and Worker grants, independent learning controls, synthetic diagnosis and policy status, proposal review, and Hebrew mobile RTL in both color schemes. |
| Sandbox transport | Disposable PostgreSQL verified the practical grading path, duplicate completion, foreground progress and cancellation fencing. The scripted broker supplied behavior. Missing isolation produced an unmeasured result. |
| Enforcing OCI | BLOCKED in the selected Cloud machine. Docker 29.9.2 had no preinstalled image and its cgroup driver was `none`. CPU, memory, swap and PID controls were unavailable. The required preflight refused execution. The existing OCI CI lane accepts the same pinned image for the additional repair check. |
| Installed model | BLOCKED in the selected Cloud machine. No authorized suitable loopback Ollama endpoint was available on port 11434. No weights were downloaded and no provider was billed. |

The publication branch has an exact branch-scoped Vercel rule to prevent automatic Preview deployment triggered by Git. The existing GitHub Actions validation workflow continues to use disposable inputs and independent gates. Hosted schema migration, Runtime activation, deployment and merge require separate approval.

The next real-model check is a single capped pair using the [disposable smoke command](../CONTINUOUS_LEARNING.md#one-real-model-diagnostic-pair). It verifies the execution path. Quality qualification requires an independent protected evaluation at the exact model, hardware and task scope.
