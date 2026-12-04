# Continuous Learning 2.0 validation

The starting revision was `99e4c49467b2fab8ff66b2305379cfbb0ec4bdb9`. GitHub main and the local starting checkout matched. The [main checks](https://github.com/razmazlih/agents-system/actions/runs/47197717965) had succeeded, and GitHub reported no open pull requests. Vercel deployment metadata reported Ready at that revision. The hosted database schema, runtime grants and upgrade remain a separate release check. Codex authored and ran these tests. Relay's registered Coordinator grader scored the learning cases. Protected runtime evaluation remains the responsibility of an independent evaluator.

## Baseline and change

| Baseline source inspection | 2.0 implementation |
| --- | --- |
| 132 attempts, one case each, at ceilings of 12,000 tokens and 60 seconds. | 12 exploratory attempts, with separate samples and frozen early gates. Strong candidates can continue through all 132 established attempts. Balanced screening caps are 6,000 tokens and 35 seconds. |
| One quarter of both project and cluster daily token allowances. Two attempts per day and at least 66 quota days at a 100,000-token project ceiling. | Same allowances. Four Balanced screening attempts per quota day and three full-stage attempts. At this example quota a six-pair screen takes at least three quota days, and a passing study takes at least 47. |
| Five declared candidates and a 24-study lifetime cap. | Bounded strategy variants ranked using compatible grades, observed failures and overhead. 24 starts per 30 days, 96 retained studies per session-managed project. Hardware, model and revision participate in deduplication. |
| Research Champion changed subsequent experiments. | A second approval path admits a scoped Dynamic strategy for tagged normal Worker jobs and local Dynamic conversations. Research selection remains independent. |
| Resource snapshot without a native activity gate. The light profile could not fit a 12,000-token/60-second batch. | Mac native idle timer and supported Linux desktop idle hints, plus local host veto and cooldown. Eco has a separate 4,500-token, 30-second, 4,096-context screen. |
| Earlier installed-model pairs were inconclusive. | Neither fixed policy transitions nor an exploratory smoke qualify a real quality gain. Runtime activation requires separately attested evidence from protected representative tasks. |
| Cluster schema 6, project enrollment and Worker opt-in. | Additive schema 7–8 migration. Session claims require the updated learning heartbeat, existing grant and local consent. |

At equal counts of twelve reserved attempts, the legacy ceiling is 144,000 tokens and the Balanced screening ceiling is 72,000. Their sum of lease ceilings is 720 versus 420 seconds. These are reservation and deadline comparisons. They do not measure inference throughput or physical resource use.

## Verification boundaries

The macOS unit lane passed all 306 tests. The broad integration lane passed 745 of 769 tests. Its 11 failures and 13 errors matched the same named tests on the clean macOS main checkout. The focused PostgreSQL, learning, Worker and runtime-policy set passed all 58 after the final recovery guard. The baseline CI receipt applies to main only.

- Disposable PostgreSQL and registered synthetic answers exercised Start defaults, idle blocking, the time budget across polls and Coordinator recreation, Pause and Resume, terminal Stop, continuation under a new session, stale lease fencing, concurrent claims, token reservation and an upgrade seeded with a v6 experiment.
- Fixture evaluation validates exact cohort disjointness, an early regression veto, a promising-but-ineligible incomplete study, Eco screening and history-influenced strategy ranking. It provides no model-quality evidence.
- The runtime tests use PostgreSQL and scripted model transport through the normal Worker and conversation paths. An approved policy changes the observed Dynamic graph from two agents to one. Rollback restores the original graph, and a separate check exercises restoration of the previous active policy. Wrong scope, pending status and insufficient or regressing evidence are rejected by the activation path.
- Chrome 158 and Playwright CLI 0.1.25 exercised the real Coordinator and disposable PostgreSQL with a synthetic contestant. The flow ran a lease while the learning page was closed, reloaded its result and used Start, Pause, Resume and Stop. It also covered Hebrew RTL, English LTR, mobile, and light and dark themes. The mobile screenshot uses disposable fixture data.
- The native Ollama transport probe used the already installed `qwen2.5:7b`. One bounded response completed in 0.871 seconds, including model load. Another capped stream was closed before completion after a first token arrived at 0.08 seconds. The host GPU reading was 22% before and 59% 1.56 seconds after close. That counter had no process attribution. Immediate CPU/GPU cessation and memory release remain inconclusive. The model left residency after the 30-second keep-alive. No model or service was forcibly stopped.

The archived [legacy real-model results](continuous-learning-2026-12-03.md) are the historical comparison. A sustained old/new timing comparison on the same task inputs, a protected real-task study, two physical Workers, host-attributed memory and GPU utilization, and foreground latency under sustained learning remain separate acceptance gates. Development used a disposable local Coordinator and no live migration, permission update or deployment.

[Learning operations](../CONTINUOUS_LEARNING.md) · [Runtime approval, rollback and trust](../RUNTIME_POLICY.md)

## Local budget and pacing rehearsal

On 2026-12-04, the local Mac Worker reported 1,870 tokens for four model checks. Their 24,000 reserved tokens left 1,000 of the 25,000-token shared learning allowance, so the session waited with almost all of its 15-minute active budget available.

The same local session resumed with an explicit allowance for `learning-local`, `mac-learning` and the installed `qwen2.5:7b`. The Coordinator included the original 24,000 reservations when enabling the local allowance. At the comparison checkpoint PostgreSQL retained eight graded checks, compared with four before the change. The Worker reported 3,910 tokens in total. The shortest observed rest between the new checks was 23.1 seconds, above the configured six-second minimum. The Coordinator also reported GPU-busy and recovery waits. Four original and four additional real model answers failed their checks. The rehearsal verified continued execution and pacing, with the 15-minute active budget still open.
