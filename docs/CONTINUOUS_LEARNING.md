# Continuous learning

[עברית](#operator-he) · [Setup and controls](#setup-and-controls) · [Evaluation and adoption](#evaluation-and-adoption) · [Recovery](#recovery) · [Verification](#verification)

Relay runs background studies for an opted-in shared project. The Coordinator owns scheduling, grading and the research decision. Runtime changes require a separate operator review. Authorized workers provide bounded local inference. PostgreSQL keeps the queue, study state, receipts and research champion across restarts. A chat session and a resident Vercel job are unnecessary. Scheduling advances on authenticated Worker polls with compatible capacity.

<a id="operator-he"></a>

## הפעלה בעברית

1. מקימים Coordinator ומצרפים Worker מורשה לפרויקט. המחשב צריך שרת Ollama מקומי ומודל מותקן שהותר לעובד, לצד הרשאת `learning` בפרויקט. [חיבור מחשב קיים](DISTRIBUTED_RELAY.md#add-a-computer) · [הגדרת Vercel](VERCEL_CONTROL_PLANE.md)
2. מגדירים בקובץ הפרטי של ה־Worker את `RELAY_WORKER_LEARNING_PROFILE` לערך `balanced` או `dedicated`, ומפעילים את ה־Worker. לניסוי הנוכחי דרושים מודל מותקן וחלון הקשר של 8,192 טוקנים. התקרה של `light` נמוכה מדרישות הניסוי הזה. מדיניות הפרויקט מתחילה במצב מושהה.
3. מנהל Relay פותח **Relay משותפת → למידה רציפה** ובוחר **חידוש למידה**. אפשר לקרוא ולעדכן את אותה מדיניות גם באמצעות `GET` ו־`PATCH` על `/api/cluster/projects/{project}/learning`. בעדכון דרך ה־API שלחו את `policy.generation` ממצב הפרויקט. בחרו **מחקר אדפטיבי** כדי לאפשר אבחון מסתגל בפרויקט. השאירו `auto_promote` כבוי לביקורת ידנית של אלוף המחקר.
4. אפשר לסגור את הדפדפן. כשה־Worker זמין לעבודה ומתאים לדרישות, ה־Coordinator יוצר או מקדם ניסוי. אם אין התאמה או שאין ניסוי כשיר, המערכת ממתינה. עצירה ברמת הפרויקט מתבצעת עם `enabled: false`. אפשר לחזור להפעלה עם `enabled: true` והדור העדכני. במסך הלמידה מופיעים המחשבים, מגבלות ומצב מוכנות, השערות, שלבי הניסוי, תוצאות ומועמדים שהמתינו לביקורת.

קידום אוטומטי, כשהמפעיל מאשר אותו ותנאי ההערכה מתקיימים, חל על אסטרטגיית מחקר מוגבלת של הפרויקט. שינוי של קוד הליבה, כלים, הרשאות ותשתיות ייצור נשאר במסלולי הביקורת והפריסה הקיימים. [מעבדת ההנדסה](LAB.md#generate-a-scoped-software-candidate) · [מודל אבטחה](../SECURITY.md)

## Setup and controls

Use a disposable Coordinator for the first run. Start with a database and scoped Worker credential governed by the normal [cluster migration and enrollment](DISTRIBUTED_RELAY.md#coordinator-setup) procedure. Apply the current cluster schema with the migration identity and provide the Coordinator role access to the new learning tables before starting the application. A participating Worker needs the `learning` task grant for its project and a clean checkout of the study revision. The Worker never receives a database credential.

Set `RELAY_WORKER_LEARNING_PROFILE=balanced` in the Worker's private environment and start the Worker as usual. A machine allocated to research can use `dedicated`. `off` is the default setting and disables participation. The current study needs more resources than `light` permits. The configured profile, enrollment limits, model inventory and current resources all affect eligibility. The scheduler uses the reported revision and the exact installed local model identity when pinning a study. A worker can be enrolled for ordinary shared tasks without participating in learning. [Worker setup and limits](DISTRIBUTED_RELAY.md#add-a-computer)

| Profile | Worker ceiling per batch | Free RAM floor | Installed model size ceiling | Busy threshold |
| --- | --- | --- | --- | --- |
| `light` | 6,000 tokens, 35 seconds | 2 GiB | 4 GiB | 40% |
| `balanced` | 16,000 tokens, 90 seconds | 3 GiB | 12 GiB | 60% |
| `dedicated` | 32,000 tokens, 150 seconds | 4 GiB | 24 GiB | 85% |

These are admission ceilings and floors, with tighter settings allowed by the Worker and enrollment. Every registered study batch is limited to 12,000 tokens, 60 seconds, a fixed 8,192-token context and one case. The model needs additional headroom for its context and unloaded weights. A legacy study has 132 batches. An adaptive study uses up to 156, including two six-pair screening cohorts. Both counts exclude retries. Background reservations are bounded by one quarter of the daily project budget and one quarter of the global daily budget. Reservations include retries. At the default 100,000-token project quota, the background share admits two cases per UTC day. At that rate a complete adaptive study requires at least 78 UTC quota days with a continuously available Worker and no retries. Foreground tasks are offered first when leases are requested. An active study lease runs until it completes or loses authority. If free RAM is unknown or too low, or reported memory pressure or temperature is high, the Worker waits. On battery, `light` and `balanced` wait. `dedicated` waits below 30%. Load, battery, thermal and GPU checks use measurements the host can report. The process runs one job at a time and applied limits bound requests and admission, while Ollama and the host OS own physical CPU, GPU and energy controls.

With the administrative token already supplied through a private environment, set `RELAY_LEARNING_URL` to the Coordinator origin and `RELAY_LEARNING_PROJECT` to the enrolled project's ID. Use `RELAY_CONTROL_ADMIN_TOKEN` for the standalone control plane or `ADMIN_TOKEN` for the integrated Workbench Coordinator. Use the example only with an explicitly authorized disposable project and Worker. It opts the project into adaptive research with manual oversight of the champion.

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
                                         "adaptive_enabled": True,
                                         "auto_promote": False}).raise_for_status()
    print(updated.status_code)
PY
```

Re-read the policy after a concurrent change before retrying an update. For Vercel use the approved HTTPS origin. Use numeric loopback HTTP only with a local disposable Coordinator.

## Adaptive study

1. An idle poll can register one bounded comparison. Compatible, Coordinator-graded baseline observations inform the hypothesis and select cases. The scope binds the project, code revision, model digest, hardware class, profile, rubric version and fixed token, context and time limits. Family and language define difficulty strata. Policy `changed_paths` optionally adds bounded repository-relative paths as selection hints. Unmeasured families get dedicated slots. A stratum starts at medium and needs three unique complete observations at its current level. At least 80% success can raise difficulty. At most 25% can lower it. Each adjustment moves one level.
2. The diagnostic cohort contains six pairs with a pinned selection. A separate six-pair reference cohort uses the fixed `relay-learning-reference-v1` seed. Both are exploratory measurements. Any measured regression or security loss vetoes the screen. Unanswered arms or zero gains across both screens end the experiment inconclusively. Screening can add a case proposal when the baseline misses an observed requirement.
3. The adaptive plan freezes 30 development pairs, 30 fresh pairs and six regression controls at registration. The two confirmation cohorts must both pass exact two-sided McNemar at `0.01/24`. The divisor covers the existing lifetime budget of 24 project studies. The Coordinator computes an inferential p-value only for a complete confirmation cohort and never qualifies a partial study. All six controls must pass, with zero regressions, security losses or unanswered cases across required measurements. The two arms see the same public input, rubric and pinned resources on the same Worker within each cohort. The arm order alternates. A different compatible Worker for development and fresh is required for automatic research promotion.
4. The project records a terminal decision and waits five minutes before choosing another adaptive study. The finite comparison catalog and duplicate checks stop repeated candidates. If observations primarily indicate execution blockers, resolve the conditions before another study. A reviewable result waits for the operator. The compatible research champion can become a future incumbent. Runtime policies use a separate API and approval. [Runtime policy scope and protected attestation](RUNTIME_POLICY.md)

The enabling PATCH is additive. Existing configurations retain their legacy behavior. To pause the whole project, set `enabled: false`. To pause an in-progress adaptive study while preserving its registration, set `adaptive_enabled: false`. Restore the opt-in with the current `generation` to resume. An already leased task can settle on its current lease. Retire the study to cancel queued work and fence active leases. A fresh or migrated project has adaptive research disabled. Upgraded Workers negotiate receipt support and can still run legacy batches. Older Workers can finish v1 batches and cannot lease v2 work. Old scores retain an unknown diagnosis.

An administrator can read `GET /api/cluster/projects/{project}/learning/registration/{experiment_id}` to retrieve the original synthetic registration. It binds the seeds, slot order, approved descriptors, versions, candidate, scope and decision rule. Score commitments detect drift, and a cohort assignment remains pinned across restart. Replay in a disposable environment at the recorded revision with `relay_cluster.learning_protocol.stages(plan, stage)`. Keep the grader's regenerated oracle inside the evaluation process. Worker prompts contain only public cases. The reference seed is intentionally reused. Development, fresh, controls and diagnostics are disjoint within a registration.

### Receipts and case proposals

The database retains sanitized outcomes, grader reason codes and rubric dimensions. A grade for a missing field records the observed mismatch. Model reasoning and underlying causes remain unknown. Coordinator timing measures creation to receipt, latest lease to receipt, and the elapsed period before that lease. The last interval includes both waiting and any earlier attempts. Worker execution time uses the per-run monotonic meter. Provider-measured usage, estimated charges, uncertain calls and the Coordinator quota reserved across attempts remain distinct. Missing arms stay visible in planned and completed counts.

`GET/POST /api/cluster/projects/{project}/learning/proposals` lists or creates closed data descriptors. The administrator posts to `/{id}/validate`, `/{id}/approve` or `/{id}/reject` to review. A supported document-history variation must pass independent known-good, broken, semantic and cosmetic controls. Approved descriptors can fill a diagnostic slot and retain their existing family identity. New compositions without a registered verifier cannot be approved. The optional administrator `/{id}/assist` endpoint schedules one pinned local Gateway attempt of at most 1,024 tokens and 20 seconds. The prompt contains a public descriptor vocabulary and a gap category. That receipt can create an unapproved proposal. An unavailable model leaves the deterministic proposal flow available.

The practical diagnosis can include family 12, a synthetic Python repair, when the Coordinator has a preinstalled image and an enforcing Docker broker. The candidate gets the public files. Trusted code verifies the submitted file against hidden trial behavior in an isolated runtime. [Artifact admission, output requirements and reproduction](LEARNING_REPAIR.md)

**Synthetic example.** The baseline returns valid JSON with a required decision missing. The Coordinator keeps `missing_fields` and the rubric dimensions and discards the answer. A later scoped hypothesis tests a bounded strategy change and prioritizes similar cases while preserving exploration. If the easier diagnostic shows a gain but the frozen fresh cohort does not qualify, the recorded decision stays inconclusive. The research history keeps the observation for subsequent selection.

For manual review select **Select for research** on a qualifying result. For an API client, `POST /api/cluster/projects/{project}/learning/promote` takes `experiment_id` and the current `generation`. `POST /api/cluster/projects/{project}/learning/rollback` takes the current `generation` and restores the prior selection. To retire a blocked or reviewable experiment, `POST /api/cluster/projects/{project}/learning/retire` takes its `experiment_id` and the current `generation`. It preserves the experiment history. These actions require an administrator.

The Coordinator study, the private Laboratory and repository engineering use different release boundaries. A project research champion can inform later compatible research. The private Laboratory can separately stage an exact reviewed configuration and restore its prior version. Repository changes and newly registered tools require the existing independent authorization. Production applications, model weights and provider permissions remain owned by their respective release paths. [Private configuration release](GENERAL_IMPROVEMENT.md#review-and-restore-a-stage) · [Repository review](REPOSITORY_ENGINEERING.md)

## Recovery

Each Worker claim uses the normal Coordinator lease and attempt fence. Renewals, checkpoints and final receipts must retain authority. The Coordinator can allocate the work again after an expired lease when the retry budget permits. A receipt from a previous lease cannot replace the current result. An assigned cohort remains bound to its Worker identity across attempts to preserve the paired environment. A lost host can delay progress until it returns, the operator retires the experiment, or the study expires after 90 days. Unassigned cohorts can select another compatible Worker. Exhausted attempts yield a terminal batch failure. A graceful Worker shutdown drains the current lease. Forced termination relies on expiry and recovery.

The shared state changes in PostgreSQL transactions. A restarted coordinator resumes from its stored state when workers poll. Pause stops scheduling background work for the project. Set the policy again with the current generation to resume. Rollback restores a prior research champion through the project's versioned release controls. Lessons and audit evidence retain the original study and release decisions. The catalogue deduplicates repeated comparisons and stops generating studies after 24 lifetime experiments in a project. A reviewable result can pause discovery while the operator decides whether it should become the research champion.

Use the existing backup and restore procedure for a failed datastore or binary/schema change. Use fresh credentials after a restore according to the cluster operator guide. [Cluster recovery](DISTRIBUTED_RELAY.md#backup-restore-and-switch-providers) · [Hosted recovery](VERCEL_CONTROL_PLANE.md#גיבוי-מעבר-ושדרוג)

## Verification

Treat transport, inference and quality as separate results. A disposable PostgreSQL run with scripted provider responses can demonstrate worker enrollment, polling, execution, retry and persisted results. A real-model study additionally requires a named installed model, matching digest and observed calls. Promotion and a generalization claim need the independent criteria and relevant cohort size, even if the integration scenario finishes successfully.

The full synthetic study exercised promotion and rollback. A short paired run on the clean implementation used `qwen2.5:7b` and scored 0/1 in both arms. The Dynamic baseline used 1,805 tokens and the raw-model candidate used 601. A protected real-model study remains open. [Revision-bound validation receipt](validation/continuous-learning-2026-12-03.md)

To check the Coordinator UI on disposable PostgreSQL with an installed Chrome or Chromium and the project's browser prerequisites, run the existing `control-plane` flow. The optional [Hebrew mobile capture](screenshots/continuous-learning-mobile-he.png) shows the personal learning panel waiting for quota on a disposable project with synthetic paired scores.

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database --migrate \
  .venv/bin/python -m tests.browser.run --flow control-plane --learning-screenshot /tmp/relay-learning-he.png
```

Historical real-model trials provide comparison context for the mechanism. In a six-pair Laboratory pilot, Direct and Adaptive both scored 0/6 full successes. With the same installed `qwen2.5:7b`, Direct scored 0.250 mean correctness using 2,982 tokens, and Adaptive scored 0.083 using 9,191 tokens. A separate artifact repair pilot improved receipt intake from 1/6 to 6/6, and only 2/6 candidate outputs passed independent runtime checks. These are separate dated cohorts and measure different properties. [Strategy pilot](validation/adaptive-workflow-2026-12-03.md#preregistered-six-pair-laboratory-pilot) · [Artifact repair pilot](validation/local-laboratory-release-2026-12-03.md)

## One real-model diagnostic pair

From a clean checkout on a machine explicitly available for development, use an already installed Ollama model and disposable PostgreSQL. The command verifies the model digest and Worker gates, enqueues one pair, scores it through the Coordinator and prints only the sanitized observations. It stops after two leases or the first unavailable or incomplete arm, with 24,000 total reserved tokens, 60 seconds per arm, a 150-second outer timeout, no retry and zero external inference. One pair checks transport and measurement. Quality qualification remains a separate gate.

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.learning_smoke --model qwen2.5:7b
```

## Standalone local learning

Use a clean checkout of `main` for a private Coordinator, PostgreSQL database, and
one learning-only Worker on the same machine. This is separate from the hosted
Coordinator and does not join an existing project. It does not inherit hosted
database URLs, model-provider keys, or Worker credentials. All three local
endpoints are loopback. The Worker uses an already installed Ollama model; the
launcher does not download weights or turn on learning. Use an ordinary user,
not root or sudo.

- **Mac:** install Python 3.12, Ollama and PostgreSQL server tools including
  `pg_config` (e.g. PostgreSQL 17). The wrapper also recognizes Homebrew
  `postgresql@17` and the version 17 macOS installer path.
- **Windows:** run the launcher inside Ubuntu on WSL2. Install the PostgreSQL
  server, Python 3.12 with venv and Ollama inside WSL. Keep the checkout and
  database on the Linux filesystem. Put the PostgreSQL bin directory on PATH.
- **Linux:** use the same Python, Ollama and PostgreSQL prerequisites. An
  already-installed model must meet the selected profile and the 8,192-token
  learning context requirement. Start with `balanced`; the existing readiness
  checks still apply.

```sh
git clone https://github.com/razmazlih/agents-system.git relay-learning
cd relay-learning
python3.12 -m venv .data/learning-venv
.data/learning-venv/bin/python -m pip install -r requirements-cluster.txt
ollama list
./scripts/learning --model qwen2.5:7b
```

The tag in the example is only illustrative. Use the exact tag already installed and allowed on this machine. Use
`--no-browser` if the launcher should only print the local URL. Open
`http://127.0.0.1:8790` and enter the access key from the private file
`.data/relay-learning-main/admin.key`. Select project `learning-local` and
enable the desired learning policy yourself in the normal learning panel.
The process does not bypass quotas or model admission. Use Ctrl+C to stop the
local services; state remains in `.data/relay-learning-main/`.

This path leaves any previous experiment's `.data/learning/` directory alone.
Do not point it at the older database or a shared database. Back up the
new directory privately while the launcher is stopped before updating Relay
or PostgreSQL. For the hosted Mac Worker and its browser controls, continue
with the separate setup below.

## Personal learning controls on Mac

On a Coordinator configured for personal learning, open **Learning → My learning**
for the designated project as an administrator. Use **Turn on** to start or resume
the existing study. **Turn off** stops new leases and lets the current attempt
finish. The card distinguishes a sleeping or disconnected Mac, a draining Worker,
a daily quota wait and active work. It shows completed pairs, graded observations
and the model's measured token usage.

The personal quota meter distinguishes reservations since the last manual reset,
total reservations today and the shared daily allowance. **Reset personal quota**
refreshes the learning-only project allowance for the current UTC day. The shared
learning cap and the normal queue's token limits still apply. The operation leaves
prior receipts and reservations in the quota history and uses a snapshot check to
reject stale or duplicate requests. The next automatic reset is at midnight UTC.

### One-time setup

1. Apply the Coordinator schema upgrade with the migration identity. Grant the runtime
   role the permissions listed in the [hosted control-plane guide](VERCEL_CONTROL_PLANE.md).
   Configure `RELAY_PERSONAL_LEARNING_PROJECT` and `RELAY_PERSONAL_LEARNING_WORKER_ID`
   for the one authorized project and Worker. The Worker must have exactly one
   project membership, the `learning` grant and one execution slot.
2. On the Mac, use a clean release checkout and the existing Worker token file
   with permissions `0600`. Use the origin configured for that credential.
   The installer copies a pinned release and its dependencies into a private
   directory under `~/Library/Application Support/Relay`. It installs a user
   LaunchAgent that checks the site every minute while the Mac is awake and
   the user is logged in. Ollama must already serve the approved local model
   at `127.0.0.1:11434`.
3. If the project already has an active study, pass its full pinned Git SHA with
   `--study-revision`. This runs the study with its original Worker code while
   the controller uses the new release. Stop any earlier manually started
   Worker process for this identity before loading the managed controller.
   Run the setup command with the authorized origin, ID and private token file:

   ```sh
   .venv/bin/python -m scripts.install_personal_learning \
     --origin "$RELAY_COORDINATOR_ORIGIN" \
     --worker-id "$RELAY_PERSONAL_LEARNING_WORKER_ID" \
     --token-file "$RELAY_WORKER_TOKEN_FILE"
   ```

The browser control sends an instruction to the Coordinator. The Mac checks
that instruction using its narrow Worker token and starts the subprocess only
when the scoped project permits it. A timeout or denial closes the claim loop
and lets an accepted task drain. The Mac keeps the token in private local
configuration. Controller logs are kept in the same private directory.
