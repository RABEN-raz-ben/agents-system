# Continuous Learning validation · 2026-12-03

The verified upstream baseline was `cdfa29c6d8745613212e36e11e0cf872de22b822`. The implementation is `b726bf0d92996a0ab2a46bdd9f47fceed74a9d19`. Codex authored the changes and ran the verification. The Relay Coordinator applied the registered scoring rules. Test databases, credentials and project inputs were disposable.

## Complete synthetic studies

Two enrolled Worker identities completed 30 development pairs, 30 fresh pairs and six regression pairs through the production queue on PostgreSQL. Test contestants deliberately supplied wrong baseline answers on the broad cohorts and exact candidate answers. The score of 0/30 vs. 30/30 in both cohorts and 6/6 vs. 6/6 in controls exercised the automatic research-promotion gate. The next study used the selected compatible research variant. An operator rollback restored the original incumbent. A separate complete synthetic study with one Worker stopped for manual review even with automatic promotion enabled. The exact administrator approval then selected the research candidate.

A separate paired test introduced a real scorer-observed loss and rejected the candidate before the remaining cases ran. Defenses were exercised for a forged grade, wrong digest, excess tokens, bypassing enqueue policy, stale policy generation, a duplicate receipt, a wrong Worker identity, lease expiry and reissue, restart from durable state, absent model inventory, insufficient quota, host pressure and retirement. The queue offered an interactive job before a ready learning job. The tests identify synthetic answers and transport fixtures explicitly.

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_cluster_learning tests.test_learning_worker
```

## Installed-model paired smoke

The clean implementation ran one registered development pair using `qwen2.5:7b` in a Mac arm64 environment with Python 3.12.12. The real Worker, host and loopback Ollama inventory, model identity, inference, lease processing, structured grading and PostgreSQL persistence were exercised. Coordinator HTTP used an in-process ASGI transport. Both arms had an effective 8,192-token context, a 12,000-token reservation and a 60-second lease ceiling. The pinned digest was `sha256:845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. The public batch commitment was `52f8becf027ebdca9a497bf16109f41eaceac77c45f1e2abda0f17e0335be68b`.

| Arm | Actual execution | Exact success | Model calls | Reported tokens | Worker elapsed |
| --- | --- | ---: | ---: | ---: | ---: |
| Baseline | Dynamic | 0/1 | 2 | 1,805 | 4,783 ms |
| Candidate | Raw model | 0/1 | 1 | 601 | 1,440 ms |

The Coordinator retained one paired observation, zero gains and zero regressions. The study did not reach promotion. A prior development smoke on a different case also scored 0/1 in both arms. It used a fixture checkout identity while the source was under development and recorded 4 calls and 2,569 tokens for Dynamic and 1 call and 353 tokens for the raw model. Both probes are negative quality observations from one case each. Order and model residency may affect timing. A full installed-model cohort, two physical Worker hosts, protected external cases and hosted recovery remain open.

## Regression lanes

| Lane | Result |
| --- | --- |
| macOS unit | 294 passed. |
| macOS unit and integration with disposable PostgreSQL | 1,031 passed out of 1,055. The 11 failures and 13 errors matched the same individual tests on a detached `main` baseline, where 1,013 passed out of 1,037. |
| Networkless Linux container | 1,021 passed out of 1,055. Thirty-four cases skipped for missing dependencies such as PostgreSQL and associated tools. The normal runner treats skips as incomplete coverage. |
| Hosted-style browser | Chrome 158.0.8127.89 and Playwright CLI 0.1.25 exercised real policy changes and persistence, role denial, recovery from HTTP 503, and Hebrew mobile in light and dark themes. The experiment history, paired chart and approval payloads used controlled transport data. The test measured the chart width under the strict stylesheet policy. |
| Native cluster browser | The existing enrollment, invitation, key rotation and cancellation flow passed using Chrome and PostgreSQL. |
| Documentation | All ten README diagrams parsed in Mermaid 11.12. Relative links and anchors were checked. The mobile learning capture shows an actual paused disposable project. The baseline Quick Start created and completed a four-node Mock task at zero cost. |

The new paths passed on disposable infrastructure. Production still has its own migration, role-grant, physical-host and sustained-operation gates. [Operator setup and constraints](../CONTINUOUS_LEARNING.md)
