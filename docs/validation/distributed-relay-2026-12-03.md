# Distributed Relay checkpoint · 2026-12-03

Tested implementation `ecb8883ab44f819e726948faf42248f0b7ec1c9e`. The branch starts from local Dynamic Evaluation evidence `51ae5bd799960048cc6751670a9ba4ebb13091da` and includes `35def7d`, the Dynamic Evaluation implementation. GitHub main was verified separately at `8d1409aca77c4cf98821de53c05772d6d9f7f173`. No external database credentials or existing Relay user state were used. Codex authored the implementation. Tests used fresh synthetic projects, local Relay SQLite directories, and SCRAM-authenticated PostgreSQL 17.12 on macOS arm64 with Python 3.12.12.

| Gate | Observed result |
| --- | --- |
| Unit | 244 passed of 247. Three existing OCI gates skipped without opt-in. |
| Integration | 690 passed of 726. Twelve prerequisite skips, 11 failures and 13 errors. The 24 failing test IDs matched the locally established base exactly. Linux worker supervision and Lab resource-enforcement prerequisites remain outside this Mac run. |
| PostgreSQL and targeted tests | 40 passed with two disposable PostgreSQL databases. Covered contention, project isolation, capability routing, per-project token reservations, stale lease rejection, cancellation, safe retry, policy changes, key rotation, evaluation replay and reviewed-proposal generation. |
| Two independent Worker processes | Both simultaneously reached distinct scripted loopback model endpoints with exact model pins. Project-scoped verified context was supplied. Foreign and unverified notes were withheld. Both ran Dynamic Evaluation controls, and the published synthetic receipts required administrator review. |
| Killed Worker | On the clean implementation, the first real Worker process was killed during a scripted provider call. A second process leased and completed the same task after expiry and retry backoff. The Coordinator recorded two attempts, one accepted result, and 17.396 s to recovery. One synthetic provider call reached each process. |
| Outage and sync | A disposable Coordinator was restarted against an unreachable local database port. Shared readiness returned 503, a local SQLite project remained readable, and two pending receipts stayed in the local outbox. Reconnecting to the actual test PostgreSQL produced exactly two published receipts after duplicate submission. |
| Encrypted migration | GnuPG signed and encrypted a PostgreSQL archive. Verification rejected a wrong signer. Restore to a separate database preserved project knowledge and fenced the formerly active lease. Restored Workers started paused. A second restore attempt into the populated shared namespace was rejected. |
| Browser | Chrome 158.0.8127.89 and Playwright CLI 0.1.25 exercised the real PostgreSQL-backed API from Hebrew mobile. Enrollment, heartbeat, hardware display, enqueue/cancel, pause, grant modification and key rotation passed. The old worker token was denied. |
| One real installed model | On the clean implementation the Coordinator leased one arithmetic prompt to a Worker CLI using local `qwen2.5:7b`. PostgreSQL accepted the result and the expected answer `18` matched. One call, 61 tokens, 1.226 s end to end, $0 external cost. The loopback model digest was checked before and after and matched `sha256:845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. This establishes one real model path on one Mac. |

The existing offline workflow is configured to run the disposable PostgreSQL process, shared-memory and backup suites. The local branch has no hosted workflow receipt. [Reproduction and operational commands](../DISTRIBUTED_RELAY.md)

## Outstanding acceptance

- Exercise real independent physical hosts with distinct model providers and mixed system/hardware profiles. The activated worker adapter supports installed local Ollama models. A paid or external provider needs a separately reviewed budget enforcement and authorization path.
- Connect to the actual Render database under the operator's approved identity and verified TLS. Run a readiness and synthetic smoke test after provisioning. All storage tests here used temporary local PostgreSQL.
- The worker runs structured Dynamic Evaluation. The local trusted Laboratory retains executable OCI and protected-holdout gates. Coordinator diagnosis creates reviewed, bounded hypotheses and supports replay. Qualification and installation of a code candidate remain actions in the existing operator-controlled Laboratory and Git workflows.
- The existing Linux-only application/isolated-Lab gates and hosted CI still need their qualified environments.
