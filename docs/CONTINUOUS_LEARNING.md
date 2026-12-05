# Continuous learning

[עברית](#operator-he) · [Setup and controls](#setup-and-controls) · [Evaluation and adoption](#evaluation-and-adoption) · [Recovery](#recovery) · [Verification](#verification)

Relay runs background studies for an opted-in shared project. The Coordinator owns scheduling, grading and research selection. Authorized Workers run bounded local inference. PostgreSQL keeps the queue, session and experiment state, and receipts. Vercel serves short requests, and authenticated Worker polls advance the study after the browser closes.

<a id="operator-he"></a>

## הפעלה בעברית

להתקנה עצמאית על מחשב חדש ראו [למידה מקומית בלי Codex](../README.md#local-learning-setup). השלבים כאן חלים גם כשמצרפים Worker ל־Coordinator קיים.

1. מקימים Coordinator ומצרפים Worker בעל הרשאת `learning` בפרויקט. ב־Worker מגדירים `RELAY_WORKER_LEARNING_PROFILE` ואת המודלים המקומיים המותרים. המודל נבחר מתוך אלה שה־Worker דיווח עליהם כמותקנים ומתאימים. [חיבור מחשב](DISTRIBUTED_RELAY.md#add-a-computer) · [הגדרת Vercel](VERCEL_CONTROL_PLANE.md)
2. במסך **Relay משותפת**, כרטיס **למידה רציפה** מופיע בראש הפרויקט למנהלים. בוחרים **חסכוני**, **מאוזן** או **ביצועים**, ולוחצים **התחלת למידה**. ברירת המחדל היא 15 דקות עבודה, רמה מאוזנת, עבודה גם כשהמחשב בשימוש וחידוש אוטומטי. בחירת מחשב ומשך נמצאת תחת **אפשרויות נוספות**. כרטיס פעיל מציג תוצאות וסיבה להמתנה. אפשר לסגור את הדפדפן לאחר שמופיע המחזור. מסך **אשכול מחשוב** מכיל את פרטי המחקר והמדיניות.
3. זמן המתנה מוצג בנפרד מזמן עבודה. **השהיה** עוצרת את שיגור העבודות עד **חידוש** מפורש. **סיום** סוגר את המחזור. עבודה שכבר החלה יכולה להסתיים או להיעצר בגבול הבטוח שלה. מחזור חדש באותו פרופיל ובאותם תנאי חוסר פעילות יכול להמשיך ניסוי חלקי עם Worker תואם. תוקף מחזור הוא עד 24 שעות מתחילתו.
4. בתוצאות מופיעים המבחנים שהושלמו, השוואה מזווגת בין האסטרטגיות והחלטה אם להרחיב, לפסול או להעביר לביקורת. תוצאת סינון היא ראיה ראשונית. **בחירה למחקר** משפיעה על ניסויים עתידיים תואמים. מדיניות ביצוע למשימות רגילות דורשת מסלול ראיות ואישור נפרד.

## Setup and controls

Use the normal [cluster migration and enrollment](DISTRIBUTED_RELAY.md#coordinator-setup) process with a disposable Coordinator for the first run. Back up the existing database, apply cluster schema 8 using the migration identity, and explicitly grant the runtime role access to the required new tables. For session tables, grant `SELECT`, `INSERT` and `UPDATE` on `learning_sessions` and `learning_session_attempts`. Session history trimming also requires `DELETE` on `learning_sessions`. Configure [Coordinator role access](VERCEL_CONTROL_PLANE.md) and keep the migration credential separate from the runtime and Worker credentials.

A participating Worker needs a `learning` enrollment grant, matching revision, compatible installed Ollama model, and local `RELAY_WORKER_LEARNING_PROFILE` consent. Worker consent defaults to `off`. A session can request resources at or below that local ceiling. Older Workers keep access to applicable legacy workloads and cannot claim a session job. Existing legacy project settings and historical studies are preserved. Once a project starts a session, new session work requires an active session.

| Profile shown in Relay | Worker setting | Screening reservation per attempt | Full evaluation reservation | Target context |
| --- | --- | ---: | ---: | ---: |
| Eco | `light` | 4,500 tokens, 30 seconds | Screening only | 4,096 |
| Balanced | `balanced` | 6,000 tokens, 35 seconds | 8,000 tokens, 45 seconds | 8,192 |
| Performance | `dedicated` | 8,000 tokens, 45 seconds | 10,000 tokens, 55 seconds | 8,192 |

Admission also depends on local memory, model weights and context headroom, reported power and thermal conditions, workload, and the Worker's enrollment limits. Idle Only reads the macOS IOHIDSystem idle duration or a supported local Linux graphical session's logind idle hint. Manually started sessions allow user activity by default. When Idle Only is selected, the Worker requires 90 seconds of idle time and waits if the idle signal is unavailable. The Worker uses a 15-second recovery cooldown. Only readiness and reason codes go to the Coordinator. Set `RELAY_WORKER_LEARNING_IDLE_ONLY=1` to enforce Idle Only on that Worker for every lease.

Each learning Worker makes at most one inference request at a time. When the Worker drains, it stops subsequent model calls and allows the bounded work already in flight to finish. A timeout or a lost lease triggers a cooldown. Inference goes to the approved local model and the learning path carries a zero-dollar external budget. Ollama's physical resource release after a disconnected request requires separate verification.

Use 15 minutes, 30 minutes, one hour, three hours, or a custom duration. The API accepts a duration between 60 and 28,800 seconds. `POST /api/cluster/projects/{project}/learning/sessions` takes the current `policy.generation`; its request defaults are equivalent to the body below. Explicit Worker selection uses `worker` with a project Worker ID. `GET /api/cluster/projects/{project}/learning` returns the current projection and history.

```json
{
  "generation": 0,
  "duration_seconds": 900,
  "profile": "balanced",
  "idle_only": false,
  "auto_resume": true,
  "worker": null
}
```

`POST /api/cluster/projects/{project}/learning/sessions/{session_id}` takes `{"action":"pause"}`, `{"action":"resume"}`, or `{"action":"stop"}`. The current policy generation is required for Start and research policy updates. Re-read it after a conflicting update. Use the approved HTTPS origin for a hosted Coordinator.

### Time and quota accounting

The Coordinator charges time spent preparing a scheduled batch and reserves time for each leased attempt. It settles a known attempt from the elapsed interval on the Coordinator clock when an authoritative receipt arrives. A lost or uncertain attempt retains its time reservation. A session ends when its remaining active budget is too small for the next bounded work unit or when its wall-clock expiry is reached. Wait time does not consume the active budget. The scheduler currently keeps one experiment and one open session per project, with compatible Workers able to contribute different cohorts. Active time includes prep work and leased time. The Worker compute counter tracks the leased portion and can include the full allowance of an uncertain attempt.

Learning retains one quarter of the daily project and cluster allowances and also consumes the ordinary project, cluster and Worker reservations. All quota operations at lease admission are atomic. Retries consume a new token reservation. A temporarily interrupted 2.0 batch can keep its step across more interruptions, with a ceiling of twelve leases for that step. Worker-reported usage is recorded for diagnosis, with the full reservation remaining charged because each Worker reports its own usage. Workers poll and complete foreground work ahead of learning. An in-flight learning batch has a bounded time ceiling and can enter drain state.

At the existing 100,000-token daily project quota, the 25,000-token learning share permits two legacy attempts per UTC quota day. Balanced screening fits four attempts a day at 6,000 tokens each, and full evaluation fits three a day at 8,000 tokens each. A six-pair screen thus takes at least three quota days, and a passing study through all stages takes at least 47 quota days under those assumptions, compared with at least 66 for the legacy 132 attempts. These are bounds from reservation limits, assuming no retries and no tighter cap. Twelve comparable attempts at the legacy cap reserve 144,000 tokens; the twelve Balanced screening attempts reserve 72,000. Neither calculation measures consumption or wall-clock model speed.

### Dedicated local learning

An isolated, loopback-only Coordinator can reserve a separate daily allowance for a named project, Worker and model. This option requires all five settings below, a numeric loopback PostgreSQL address, and `RELAY_CLUSTER_LOCAL_DEV=1`. Bind the Coordinator to loopback. Shared, hosted and paid inference routes use their existing limits. Normal tasks keep priority and their own quotas. Every learning lease still consumes its full reservation, including uncertain attempts. Existing background reservations count toward the dedicated daily ceiling when switching modes.

```sh
RELAY_LOCAL_LEARNING_PROJECT=learning-local
RELAY_LOCAL_LEARNING_WORKER=mac-learning
RELAY_LOCAL_LEARNING_MODEL=qwen2.5:7b
RELAY_LOCAL_LEARNING_DAILY_TOKENS=4000000
RELAY_LOCAL_LEARNING_REST_SECONDS=6
```

The Worker rests between checks, including across session boundaries, and keeps its local hardware veto and one-call limit. Rest periods count as waiting. The active budget may span longer than the selected wall time. A dedicated session closes with its unused active time intact once its configured model has exhausted the available hypotheses. Hardware and quota waits remain distinct from this terminal outcome.

## Evaluation and adoption

| Stage | Evidence and next decision |
| --- | --- |
| Selection | The Coordinator uses prior scope-matched paired misses, incomplete execution, token and duration counts to propose bounded changes to the incumbent and order other typed strategy alternatives. It skips repeated baseline/candidate comparisons. Session-managed research admits up to 24 new experiments in a rolling 30-day window and retains a hard cap of 96 experiments per project, including legacy records. Reaching the cap stops new experiments and preserves evidence. The legacy scheduling path retains its original 24-experiment lifetime cap. |
| Exploratory | Six preregistered paired cases from a small, disjoint synthetic cohort. A paired loss or security regression rejects the candidate as soon as a pair is graded. A complete screen with a gain can proceed in Balanced or Performance, and a screen with no gain or incomplete measurements ends inconclusive. Eco retains the exploratory result and can motivate a separately registered larger-profile study. |
| Development | Thirty new paired cases. Fresh evaluation begins only after the candidate clears the existing quality threshold on development. |
| Fresh | Thirty new paired cases. Where compatible enrolled Workers are available, the Coordinator can assign this complete cohort to another Worker. Both arms within a cohort share the same pinned Worker, model digest, revision and resource limits. |
| Regression controls | Six required controls. A candidate needs all six controls, completed measurements, zero paired regressions and security losses, and independently qualifying development and fresh results. |
| Research decision | Qualifying results are reviewable. The existing opt-in automatic Research Champion selection retains its independent-Worker requirement. |

The development and fresh thresholds remain an exact two-sided McNemar p-value at most 0.01 in each cohort, with a gain in both. An intermediate comparison can stop spending early. It does not authorize promotion. The exploratory selection, development and fresh commitments are fixed before the first lease and use distinct input hashes. The confirmatory p-values are judged at fixed full cohort sizes. Repeated looks are used for vetoes and futility. These guarantees describe the registered synthetic experiment. Independent protected cases and representative production tasks supply different evidence. [Protected evaluation principles](DYNAMIC_EVALUATION.md#protected-holdout)

Model weights stay fixed. The Worker receives public synthetic input, and the Coordinator retains the grader and answer keys. The study records sanitized result receipts, hypothesis, rejection or inconclusive reason, and scope. Research Champion can become the incumbent in later compatible research. Use **Select for research** or `POST .../learning/promote` with `experiment_id` and `generation`. `POST .../learning/rollback` restores the previous research selection. `POST .../learning/retire` retires a blocked or reviewable experiment and preserves its history. The session scheduler researches strategy changes. Private Laboratory workflows cover additional configuration and model research. [Laboratory methods](GENERAL_IMPROVEMENT.md)

Regular tasks apply an exact, compatible policy only after independent evidence is staged and an administrator approves the reviewed version. The ordinary task's runtime trace records which approved policy it used. Rollback takes effect for subsequent matches. [Runtime evidence, approval, trace and rollback](RUNTIME_POLICY.md)

## Recovery

A Coordinator restart reads PostgreSQL state. A Worker restart follows the normal lease fence. The queue can allocate a retry after expiry when its bounded attempt policy permits it. Receipts from stale leases cannot replace current or completed work. A cohort stays pinned across attempts to preserve comparability. A lost host can delay the experiment until it returns, the operator retires the experiment, or the 90-day experiment expiry is reached. An unassigned cohort can use another compatible Worker. Use new sessions with compatible profile and idle policy to continue partial experiments.

Take a backup before a binary/schema upgrade. To undo an upgrade at the deployment boundary, stop scheduling, back up current state, and use the known-compatible binary and its matching pre-upgrade backup in the approved recovery procedure. This path may lose post-backup writes, so retain the upgraded snapshot for review. Rotate credentials and reauthorize workers before resuming a restored Coordinator. [Cluster recovery](DISTRIBUTED_RELAY.md#backup-restore-and-switch-providers) · [Hosted recovery](VERCEL_CONTROL_PLANE.md#גיבוי-מעבר-ושדרוג)

## Verification

The offline evaluation tests use scripted scores to exercise early rejection, evidence thresholds, and the original full-cohort promotion criteria. Disposable PostgreSQL tests exercise persisted coordinator state and lease behavior. Run the relevant lanes with:

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_cluster_learning tests.test_learning_worker tests.test_learning_funnel
```

To verify the Coordinator UI with disposable PostgreSQL and an installed Chrome or Chromium, run the existing browser flow. The `--learning-screenshot` option captures the Hebrew mobile page.

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database --migrate \
  .venv/bin/python -m tests.browser.run --flow control-plane --learning-screenshot /tmp/relay-learning-he.png
```

The [2.0 validation receipt](validation/continuous-learning-2.md) records the new paths. The [legacy validation receipt](validation/continuous-learning-2026-12-03.md) documents a real installed-model smoke on `qwen2.5:7b`. Both variants scored 0/1, with 1,805 reported tokens for the Dynamic baseline and 601 for the raw model. It provides historical context for the budget change. A comparison of model quality or foreground workload performance requires measured paired executions on the new path. Independently protected and sustained production evaluation remain separate release gates.
