# Continuous learning

[עברית](#operator-he) · [Setup and controls](#setup-and-controls) · [Evaluation and adoption](#evaluation-and-adoption) · [Recovery](#recovery) · [Verification](#verification)

Relay runs background studies for an opted-in shared project. The Coordinator owns scheduling, grading and the release decision. Authorized workers provide bounded local inference. PostgreSQL keeps the queue, study state, receipts and research champion across restarts. A chat session and a resident Vercel job are unnecessary. Scheduling advances on authenticated Worker polls with compatible capacity.

<a id="operator-he"></a>

## הפעלה בעברית

1. מקימים Coordinator ומצרפים Worker מורשה לפרויקט. המחשב צריך שרת Ollama מקומי ומודל מותקן שהותר לעובד, לצד הרשאת `learning` בפרויקט. [חיבור מחשב קיים](DISTRIBUTED_RELAY.md#add-a-computer) · [הגדרת Vercel](VERCEL_CONTROL_PLANE.md)
2. מגדירים בקובץ הפרטי של ה־Worker את `RELAY_WORKER_LEARNING_PROFILE` לערך `balanced` או `dedicated`, ומפעילים את ה־Worker. לניסוי הנוכחי דרושים מודל מותקן וחלון הקשר של 8,192 טוקנים. התקרה של `light` נמוכה מדרישות הניסוי הזה. מדיניות הפרויקט מתחילה במצב מושהה.
3. מנהל Relay פותח **Relay משותפת → למידה רציפה** ובוחר **חידוש למידה**. אפשר לקרוא ולעדכן את אותה מדיניות גם באמצעות `GET` ו־`PATCH` על `/api/cluster/projects/{project}/learning`. בעדכון דרך ה־API שלחו את `policy.generation` ממצב הפרויקט. השאירו `auto_promote` כבוי כדי לשמור על ביקורת לפני קידום מועמד. הדוגמה למטה מפעילה ניסויים בלבד.
4. אפשר לסגור את הדפדפן. כשה־Worker זמין לעבודה ומתאים לדרישות, ה־Coordinator יוצר או מקדם ניסוי. אם אין התאמה או שאין ניסוי כשיר, המערכת ממתינה. עצירה ברמת הפרויקט מתבצעת עם `enabled: false`. אפשר לחזור להפעלה עם `enabled: true` והדור העדכני. במסך הלמידה מופיעים המחשבים, מגבלות ומצב מוכנות, השערות, שלבי הניסוי, תוצאות ומועמדים שהמתינו לביקורת.

קידום אוטומטי, כשהמפעיל מאשר אותו ותנאי ההערכה מתקיימים, חל על אסטרטגיית מחקר מוגבלת של הפרויקט. שינוי של קוד הליבה, כלים, הרשאות ותשתיות ייצור נשאר במסלולי הביקורת והפריסה הקיימים. [מעבדת ההנדסה](LAB.md#generate-a-scoped-software-candidate) · [מודל אבטחה](../SECURITY.md)

## Setup and controls

Use a disposable Coordinator for the first run. Start with a database and scoped Worker credential governed by the normal [cluster migration and enrollment](DISTRIBUTED_RELAY.md#coordinator-setup) procedure. Apply cluster schema 6 with the migration identity and provide the Coordinator role access to the new learning tables before starting the application. A participating Worker needs the `learning` task grant for its project and a clean checkout of the study revision. The Worker never receives a database credential.

Set `RELAY_WORKER_LEARNING_PROFILE=balanced` in the Worker's private environment and start the Worker as usual. A machine allocated to research can use `dedicated`. `off` is the default setting and disables participation. The current study needs more resources than `light` permits. The configured profile, enrollment limits, model inventory and current resources all affect eligibility. The scheduler uses the reported revision and the exact installed local model identity when pinning a study. A worker can be enrolled for ordinary shared tasks without participating in learning. [Worker setup and limits](DISTRIBUTED_RELAY.md#add-a-computer)

| Profile | Worker ceiling per batch | Free RAM floor | Installed model size ceiling | Busy threshold |
| --- | --- | --- | --- | --- |
| `light` | 6,000 tokens, 35 seconds | 2 GiB | 4 GiB | 40% |
| `balanced` | 16,000 tokens, 90 seconds | 3 GiB | 12 GiB | 60% |
| `dedicated` | 32,000 tokens, 150 seconds | 4 GiB | 24 GiB | 85% |

These are admission ceilings and floors, with tighter settings allowed by the Worker and enrollment. Every registered study batch is limited to 12,000 tokens, 60 seconds, a fixed 8,192-token context and one case. The model needs additional headroom for its context and unloaded weights. An entire study has 132 batches before retries, spread over multiple days when needed. Background reservations are bounded by one quarter of the daily project budget and one quarter of the global daily budget. Reservations include retries. At the default 100,000-token project quota, the background share admits two cases per UTC day. A 132-case study therefore requires at least 66 UTC quota days, even with no retries and a continuously available Worker. Foreground tasks are offered first when leases are requested. An active study lease runs until it completes or loses authority. If free RAM is unknown or too low, or reported memory pressure or temperature is high, the Worker waits. On battery, `light` and `balanced` wait. `dedicated` waits below 30%. Load, battery, thermal and GPU checks use measurements the host can report. The process runs one job at a time and applied limits bound requests and admission, while Ollama and the host OS own physical CPU, GPU and energy controls.

With the administrative token already supplied through a private environment, set `RELAY_LEARNING_URL` to the Coordinator origin and `RELAY_LEARNING_PROJECT` to the enrolled project's ID. Use `RELAY_CONTROL_ADMIN_TOKEN` for the standalone control plane or `ADMIN_TOKEN` for the integrated Workbench Coordinator. This requests `enabled: true` and retains manual oversight of the research champion.

```sh
.venv/bin/python - <<'PY'
import os
from urllib.parse import quote

import httpx

origin = os.environ["RELAY_LEARNING_URL"].rstrip("/")
project = quote(os.environ["RELAY_LEARNING_PROJECT"], safe="")
key = os.getenv("RELAY_CONTROL_ADMIN_TOKEN") or os.environ["ADMIN_TOKEN"]
path = f"/api/cluster/projects/{project}/learning"
with httpx.Client(base_url=origin, headers={"Authorization": f"Bearer {key}"},
                  timeout=10, trust_env=False) as client:
    current = client.get(path).raise_for_status().json()
    updated = client.patch(path, json={"generation": current["policy"]["generation"],
                                         "enabled": True,
                                         "auto_promote": False}).raise_for_status()
    print(updated.status_code)
PY
```

Re-read the policy after a concurrent change before retrying an update. For Vercel use the approved HTTPS origin. Use numeric loopback HTTP only with a local disposable Coordinator.

## Evaluation and adoption

| Step | Owner and evidence |
| --- | --- |
| Select a study | The Coordinator checks project policy, compatible Worker capacity, existing work, the study catalogue and prior observations. |
| Generate a candidate | The registered study tries a finite set of typed changes in model routing, single-agent execution, and bounded review with temporary roles. Execution uses loopback Ollama with a pinned digest and code revision. Worker input carries authorized public task material. |
| Compare | The Coordinator scores Baseline and candidate under matching model and resource constraints. The paired cohorts contain 30 development tasks, 30 fresh tasks, and six regression controls. The two arms alternate order across batches and share a Worker identity within each cohort. The Coordinator owns the seeds, grading rules and expected answers. |
| Retain the finding | The study records receipts and the comparison, including invalid, conflicting or regressed outcomes. The evidence is scoped to the cohort, model and revision. |
| Consider promotion | The candidate needs a repeatable improvement in both the development and fresh cohorts with an exact two-sided McNemar p-value at most 0.01 on each, zero paired regressions or security losses, and all six mandatory controls. An incomplete comparison remains inconclusive. With explicit permission an eligible candidate can advance the research champion automatically when different enrolled Workers performed development and fresh evaluation. Other release actions retain their own approval paths. |

This study evaluates strategies while model weights stay fixed. A fresh cohort is separated from candidate generation. Distributed task inputs are public synthetic workloads and the Coordinator retains grading authority. A versioned public benchmark can validate the mechanism. Generalization requires an independently held protected cohort and repeated evidence under representative conditions. [Protected evaluation principles](DYNAMIC_EVALUATION.md#protected-holdout)

For manual review select **Select for research** on a qualifying result. For an API client, `POST /api/cluster/projects/{project}/learning/promote` takes `experiment_id` and the current `generation`. `POST /api/cluster/projects/{project}/learning/rollback` takes the current `generation` and restores the prior selection. To retire a blocked or reviewable experiment, `POST /api/cluster/projects/{project}/learning/retire` takes its `experiment_id` and the current `generation`. It preserves the experiment history. These actions require an administrator.

The Coordinator study, the private Laboratory and repository engineering use different release boundaries. A project research champion can inform later compatible research. The private Laboratory can separately stage an exact reviewed configuration and restore its prior version. Repository changes and newly registered tools require the existing independent authorization. Production applications, model weights and provider permissions remain owned by their respective release paths. [Private configuration release](GENERAL_IMPROVEMENT.md#review-and-restore-a-stage) · [Repository review](REPOSITORY_ENGINEERING.md)

## Recovery

Each Worker claim uses the normal Coordinator lease and attempt fence. Renewals, checkpoints and final receipts must retain authority. The Coordinator can allocate the work again after an expired lease when the retry budget permits. A receipt from a previous lease cannot replace the current result. An assigned cohort remains bound to its Worker identity across attempts to preserve the paired environment. A lost host can delay progress until it returns, the operator retires the experiment, or the study expires after 90 days. Unassigned cohorts can select another compatible Worker. Exhausted attempts yield a terminal batch failure. A graceful Worker shutdown drains the current lease. Forced termination relies on expiry and recovery.

The shared state changes in PostgreSQL transactions. A restarted coordinator resumes from its stored state when workers poll. Pause stops scheduling background work for the project. Set the policy again with the current generation to resume. Rollback restores a prior research champion through the project's versioned release controls. Lessons and audit evidence retain the original study and release decisions. The catalogue deduplicates repeated comparisons and stops generating studies after 24 lifetime experiments in a project. A reviewable result can pause discovery while the operator decides whether it should become the research champion.

Use the existing backup and restore procedure for a failed datastore or binary/schema change. Use fresh credentials after a restore according to the cluster operator guide. [Cluster recovery](DISTRIBUTED_RELAY.md#backup-restore-and-switch-providers) · [Hosted recovery](VERCEL_CONTROL_PLANE.md#גיבוי-מעבר-ושדרוג)

## Verification

Treat transport, inference and quality as separate results. A disposable PostgreSQL run with scripted provider responses can demonstrate worker enrollment, polling, execution, retry and persisted results. A real-model study additionally requires a named installed model, matching digest and observed calls. Promotion and a generalization claim need the independent criteria and relevant cohort size, even if the integration scenario finishes successfully.

The full synthetic study exercised promotion and rollback. A short paired run on the clean implementation used `qwen2.5:7b` and scored 0/1 in both arms. The Dynamic baseline used 1,805 tokens and the raw-model candidate used 601. A protected real-model study remains open. [Revision-bound validation receipt](validation/continuous-learning-2026-12-03.md)

To check the Coordinator UI on disposable PostgreSQL with an installed Chrome or Chromium and the project's browser prerequisites, run the existing `control-plane` flow. The optional [Hebrew mobile capture](screenshots/continuous-learning-mobile-he.png) shows the real interface in the paused state on a disposable project with an empty study history.

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database --migrate \
  .venv/bin/python -m tests.browser.run --flow control-plane --learning-screenshot /tmp/relay-learning-he.png
```

Historical real-model trials provide comparison context for the mechanism. In a six-pair Laboratory pilot, Direct and Adaptive both scored 0/6 full successes. With the same installed `qwen2.5:7b`, Direct scored 0.250 mean correctness using 2,982 tokens, and Adaptive scored 0.083 using 9,191 tokens. A separate artifact repair pilot improved receipt intake from 1/6 to 6/6, and only 2/6 candidate outputs passed independent runtime checks. These are separate dated cohorts and measure different properties. [Strategy pilot](validation/adaptive-workflow-2026-12-03.md#preregistered-six-pair-laboratory-pilot) · [Artifact repair pilot](validation/local-laboratory-release-2026-12-03.md)
