# Status

The personal learning control change adds browser power and quota controls plus a Mac LaunchAgent installer. Disposable PostgreSQL verified scope, pause during a lease, paired receipts, reset races and daily rollover. Chromium covered the Hebrew mobile panel and the control requests. A disposable macOS LaunchAgent exercised start, graceful drain and shutdown against a local fixture. The existing hosted study can keep its original Worker revision. The native macOS offline run passed 1,083 of 1,107 tests. All 24 failures and errors reproduced by test ID on the clean base. A final focused run passed the new Coordinator coverage. Hosted migration and Mac cutover are pending. [Operator setup](docs/CONTINUOUS_LEARNING.md#personal-learning-controls-on-mac)

## Adaptive Learning Engine · 2026-12-05

The review branch adds project opt-in, replayable diagnostic selection, sanitized paired receipts, approved case proposals and scoped Runtime review. A disposable PostgreSQL study completed its full synthetic path. Chromium verified the existing dashboard, and the repair lane's scripted sandbox transport verified the receipt and lease fences. Enforcing OCI and installed-model quality remain open. [Cloud validation](docs/validation/adaptive-learning-2026-12-05.md) · [Operator guide](docs/CONTINUOUS_LEARNING.md)

## Continuous Learning · 2026-12-03

The feature branch adds an opt-in PostgreSQL research lane with Coordinator grading, lease recovery, paired comparisons, policy-controlled promotion and rollback of the project's research champion. The Compute Cluster dashboard shows progress and policy in Hebrew and English. The disposable synthetic workflow exercised promotion and a regression veto. A clean `qwen2.5:7b` smoke returned 0/1 in both arms, with no research promotion. Full real-model and two-physical-host qualification remain open. [Configuration](docs/CONTINUOUS_LEARNING.md) · [Validation](docs/validation/continuous-learning-2026-12-03.md)

## Adaptive workload planning · 2026-12-03

Relay has a versioned conversation graph with temporary roles, parallel and conditional work, a bounded repair path and durable checkpoints. The Laboratory can compare strategy variants and authorized Workers can share reviewed evidence through the Coordinator. One real-model smoke cohort is recorded separately from the fixture tests. [Operator guide and boundaries](docs/ADAPTIVE_WORKFLOW.md) · [Validation checkpoint](docs/validation/adaptive-workflow-2026-12-03.md)

## Vercel control plane · 2026-12-03

The shared frontend and Coordinator run on Vercel. The hosted application connects to Render PostgreSQL schema 5 with a capped runtime role. An Apple Silicon Worker authenticated over HTTPS and completed a Direct workflow on installed Ollama `qwen2.5:7b`. Chrome verified the correct result after reload on Hebrew mobile. A second physical Worker and sustained hosted operation remain to be qualified. [Open Relay](https://agents-system-xi.vercel.app) · [Hosted evidence](docs/validation/hosted-relay-release-2026-12-03.md) · [Setup](docs/VERCEL_CONTROL_PLANE.md)

## RABEN chat layout · 2026-12-03

The Hebrew and English welcome screens place the composer directly below the heading, with starter prompts underneath and project switching in the composer toolbar. History search opens from the keyboard and filters the titles already loaded for the active project. The tools directory opens from the header, and expanded research answers show source cards in two columns when there is room, or one column on phones. Each card has its own excerpt preview when an excerpt is available. Chrome checked the layout in 416 combinations of view, language, viewport and theme. The interaction scenarios use disposable storage and Mock inference or fixture responses. [Browser scenarios](TESTING.md#chat-interface)

## Conversation verification retry · 2026-12-03

When a conversation answer fails only the language check, Relay retries with the user's request and the conversation context that fits the local route. The retry leaves out the rejected answer and checks the new response under the same language rules. A regression fixture exercises a 4,096-token Ollama route, preserves the recent turn and verifies that the stronger local model receives the retry.

## Relay chat controls · 2026-12-03

The chat sidebar displays the active project and truncates long conversation titles. The tools directory is available from the chat header and sidebar. Research excerpts open inside the source disclosure. Message actions appear below the message on hover, keyboard focus or touch activation. Chrome checked the Hebrew drawer at 472 × 904, desktop keyboard navigation, touch emulation, project memory, progressive replies and saved research citations with disposable data and synthetic providers. The networkless Linux suite passed 879 unit and integration tests. [Browser scenarios](TESTING.md#chat-interface)

## Local Codex browser annotations · 2026-12-03

The native Relay console at `127.0.0.1:8780` serves the stylesheet policy needed by the Codex annotation overlay. HTTP checks verified the policy on the running console and the strict policy with a non-loopback Host header. All 879 offline tests passed on Linux, and Chrome passed the Markdown and quoted-reply flow. The operator selected the access-key field on the local sign-in page in the Codex desktop app and saved a comment that arrived in the Codex chat. [Cursor issue](https://github.com/openai/codex/issues/36222)

## Adaptive inference · 2026-12-03

On the local M3 Max, Relay detected 64 GiB of unified memory and selected T3 Balanced. An isolated conversation went through the authenticated API and streamed a real `qwen2.5:7b` response containing the expected word. Ollama 0.40.19 reported the model entirely on the GPU with a context of 4,096 tokens. The probe used synthetic input and a disposable database. The existing Relay database was unchanged by the private configuration update.

The networkless Linux unit and integration lanes passed 851 tests in the existing local validation image. The final focused run passed 80 tests, including the owner CLI local-first handoff in MockTransport and Metal detection when the profiler omits its Metal field. The native macOS full lane reported 24 failures or errors in Linux-dependent and platform-sensitive checks. Live free cloud, real Linux GPU inference, other local models, browser and load qualification remain open. [Configuration, model tiers and validation](docs/ADAPTIVE_HARDWARE.md)

A local Relay run with `qwen2.5:7b` assigned “Tactile Description Writer” and “Audio Cue Creator” for a fictional museum exhibit. Both workers returned contributions and the manager synthesized them. The run ended with `needs_review`. The description added details beyond the brief. In a separate task-engine run on the local 7B model, the investigator found a Fahrenheit reading and a Celsius conservation limit. It assigned the child the conversion and margin calculation. The child computed a 2°C exceedance and coined `TempConv-68F20C-2Cmrg`. The manager repeated both in its own synthesis. The final 14B trial also propagated the child’s result, but the child calculated 0.89°C and the manager repeated the error. [Local delegation runs](docs/validation/child-delegation.json)

## Chat research

The expanded source list shows each site's domain and page title. Hover, keyboard focus and the adjacent preview control reveal the available excerpt. The source link opens in a new tab. Chrome verified those interactions, citation mapping and reload on `b019bd2` using synthetic sources. [Browser scenarios](TESTING.md#chat-interface)

Codex authored the local routing fix from `01eb5c1`, which already includes the Gan Yavne rain route in `22fbdae`. In Codex Cloud, 191 unit and 696 integration tests passed. Disposable chat API tests exercise Hebrew and English local turns against a deliberately over-eager classifier, approval-scoped news and weather, and follow-ups that carry only the prior public query. They check relevant dated evidence, partial findings and exhausted searches. Chromium 156 passed the chat research and streaming flows with Mock inference and fixture web responses. Live providers and real-model behavior on this revision remain open gates. [Commands and fixture scope](TESTING.md)

Two earlier research experiments recorded live public discovery and manually reviewed excerpts. They used disposable state and no inference gateway. Their results describe the experimental revisions. [General discovery results](docs/validation/general-search-2026-12-02.json) · [Hebrew query results](docs/validation/hebrew-search-2026-12-02.json)

Five live chat research questions passed on the same local Qwen 3.6 27B revision. Each answer has exact passages from two independently reviewed publishers. Relay used 2–12 page attempts per question. All 838 offline tests and the Chrome chat research flow passed. The broader development and transfer benchmarks remain open. [Five-question results](docs/validation/live-independent-research-2026-12-02.json)

Adaptive chat research was exercised with an installed Qwen 2.5 7B planner. It chose two sources for a version lookup and eight for a five-provider comparison. Offline HTTP fixtures verified continuation past three pages, independent price corroboration, and a partial result for a single publisher. Chrome verified that six fixture sources, including the fifth and sixth inline citations, survived reload. Live multi-publisher answer quality remains an open gate. [Research setup](docs/INTEGRATIONS.md#web-and-cited-research)

A December 2 Hebrew rain query for Gan Yavne received a DuckDuckGo challenge and cited three Wikipedia articles. After correcting weather routing, the same question through the research executor used live DuckDuckGo and Open-Meteo, returning a cited model estimate for completed local hours. The verification used no inference gateway and returned an excerpt with a partial-evidence notice.


## Coding qualification candidate · 2026-12-02

The Cloud baseline was upstream main at `de87cab3fdb224621c66b174c0fb78b73ec73be8`. Its 772 offline tests, Chromium workflows and Compose restore passed. Qualification development adds pinned checkout and scoped editing, reviewable GitHub delivery, research corrections and a paired evaluator. The Cloud did not confirm a local Ollama model or delegated cgroup enforcement. The signed-in Codex CLI's public synthetic connectivity probe received HTTP 403 from the Cloud egress policy. Real delivery and comparative acceptance remain open. [Model gates](docs/MODEL_EVALUATION.md) · [Comparison protocol](docs/CODEX_COMPARISON.md)

On clean revision `7f568a930ad0c8ea2c30f61eb2806ea1c97106ff`, 149 unit and 663 integration tests passed with zero skips. All 18 Chromium scenarios, Compose restore, cold restore and the safety, restart, resource-limit and migration checks passed. The website fixture checked the delivered iframe and export at two viewport widths. One earlier pre-commit integration attempt reported an error that did not recur on the clean revision. The separate upstream packaging rehearsal recorded three failures, three errors and one skip. The model and provider trials remain open. [Sanitized results and failed attempts](docs/validation/coding-qualification-2026-12-02.json)

| תחום | מה נבדק | מה עדיין דרוש להחלפת Codex |
|---|---|---|
| עבודה במאגר | אינדקס מקומי התאים לכל 648 קובצי גרסת הבסיס ב־Git. תרחישים עם ספק מתוסרט עברו דרך שיחה, עריכת Python ו־JS/TS בתחומים הרשומים, בדיקה, אישור וחזרה מהשינוי. | תיקון עצמאי של בעיה חדשה עם מודל מזוהה והרצת בדיקות המקור בסביבת OCI שאוכפת מגבלות משאבים. |
| אתר ויישום מנוהל | Chromium ו־API מקומי בדקו אתר בשני רוחבי מסך. ביישום רשומות נבדקו שתי גרסאות, כולל הרשאות, שמירת נתונים ומיגרציה. היצירה השתמשה בתשובות מתוסרטות. | יצירה ומסירה דרך אותן נקודות כניסה עם המודל המקומי המאושר. |
| מחקר והמשכיות | בדיקות מבוקרות כיסו שיוך ראיות, תיקון אילוץ והמשך שיחה. נבדקה שמירת תמליל אחרי החלפת תהליך שרת. | שליפת מקורות ציבוריים דרך Relay ודירוג עצמאי של תשובות חיות. |
| מסירה ל־GitHub | הרשאות, אימות עץ הקומיט, התאוששות מתשובה שאבדה ומניעת כתיבה כפולה עברו מול תעבורה מבוקרת. מחיקת ענף זמני עם בדיקת SHA נבחנה בשרת Git מקומי. | מסירה דרך Relay לענף הזמני שאושר, אימות טיוטת PR בפועל וניקוי של אותו ענף בלבד. |
| השוואה מול Codex | הוכנו פיילוט נפרד ו־240 משימות חתומות. 26 בדיקות של המעריך עברו. מספר ההרצות ההשוואתיות בפועל הוא אפס. | השלמת 48 הרצות הפיילוט ו־720 הרצות ההכרעה, עם תצפיות עצמאיות, נתוני זמן ועלות ודירוג עיוור. |

## Per-commit regression checks · 2026-12-02

On `97a017c`, all 139 unit and 633 integration tests passed in Cloud and on GitHub, with zero skips. The previous suite had 736 tests. The two-commit push also ran both offline lanes on the intermediate revision. Hosted Chrome, Compose restore and host installation checks passed on the tip. In Cloud, Chromium checked a role switch in a saved chat with a private unsent draft. Research and model responses used fixtures. [Verified revisions and receipts](docs/validation/per-commit-2026-12-02.json) · [Reproduction](TESTING.md#per-commit-checks)

## Cloud system verification · 2026-12-02

The local Relay server passed authenticated HTTP, delegated task execution with Mock and content verification after restart. On `dd0bee0`, all 132 unit tests, 604 integration tests, 18 Chromium journeys and the Compose restore passed. The verification repairs cover the citation-limit control and the documented schema-v5 migration. Local model inference, live public research and resource-enforced OCI execution remain open. [Test results and remaining gates](docs/validation/system-qa-2026-12-02.json)

The grounded research freeze `dd8672f` passed 132 unit checks, 603 integration checks, Chromium chat and Compose restore. Three paired chat diagnostics went from 1/3 to 3/3. The Cloud checkout used the Mock provider. Relay’s approved HTTPS reads failed, leaving the live answer-quality gate open. [Research results](docs/RESEARCH_CHECKPOINT.md)

## Following sources in public research · 2026-12-02

The isolated Linux offline suite passed all 110 unit tests and 578 integration tests. A chat API fixture reached a publication two links beyond the search result, retained its digest and parent URL, and cited the publication in the reopened chat. Chrome verified the Hebrew project permission, mobile citations and retrieval from chat history using fixture egress. Existing standing grants require an explicit change to enable linked reads. [Research setup](docs/INTEGRATIONS.md#web-and-cited-research)

Two local Qwen 3.6 27B runs asked which comedy show inspired the name of the Python programming language. With a fixed initial result pointing to the live Python FAQ index, Relay followed the link to the General Python FAQ, quoted the naming passage, and answered *Monty Python’s Flying Circus*. In a separate run starting with a live DuckDuckGo query, Relay searched Wikipedia, read a longer article and followed external references. It returned excerpts with an insufficient-evidence notice. Those runs used disposable project state. Coverage across questions and languages remains unmeasured. [Passage in the official FAQ](https://docs.python.org/3/faq/general.html#why-is-it-called-python) · [Reproducible API fixtures](tests/test_research_traversal.py)

## Managed CRM model qualification

The CRM gate accepts an explicit local Ollama profile and reports readiness independently of generation. On the Cloud Linux host the process controls and pinned browser dependencies passed. The configured Ollama endpoint was unavailable. The real-model CRM gate remains **BLOCKED**. [Operator procedure](docs/MODEL_EVALUATION.md#reproduce-a-managed-crm-acceptance-profile) · [Checkpoint and receipts](docs/NEXT_ITERATION_STATUS.md)

## Complete manager answers and trustworthy model receipts · 2026-12-01

Codex Cloud verified implementation `811e4f32ccbbb71497ca8b53bc4d08a1585bac55` on disposable state. All 636 offline tests and the full Chromium browser gate passed. Two groups of four contradictory manager summaries went from eight false exact grades to zero, with four valid answers still accepted. The provider was scripted. The current local model and enforcing OCI qualification gates remain blocked. [Audit, browser scope and receipts](docs/audits/2026-12-01-model-evidence/REPORT.md)

## Workbench error reports · 2026-12-01

Chromium exercised the Hebrew copyable Codex prompt, clipboard denial, network and server errors, failed chat runs and draft recovery using a disposable Relay instance and fixture responses. [Browser checks](TESTING.md#chat-interface)

## Message memory and current information · 2026-12-01

All 627 offline unit and integration tests passed in an unprivileged Linux container with networking disabled. The macOS run encountered platform-specific failures in managed workers and recovery paths. Local Qwen 3.6 27B recalled the saved Hebrew name in a new chat and produced a cited Hebrew answer over a synthetic match report. In a separate live chat check on 2026-12-01, DuckDuckGo returned no results and the built-in profile obtained Barcelona’s last completed match from ESPN. Chrome exercised project consent, citations and saved state with fixture transport. A live read for the Hebrew Codex alternatives question returned three official project documents and an extractive reply with three citations. Chrome exercised the same prompt with fixture transport. Offline API tests cover Hebrew Wikipedia recovery from an empty result and an HTTP 202 challenge. With a simulated DuckDuckGo challenge and live Hebrew Wikipedia, the production adapter also retrieved and cited the bird migration article. Broader live search coverage remains open.

## Combined chat and platform release · 2026-12-01

The chat-first branch integrates the five mainline updates through `27166ec`. On the combined source, 614 Linux unit and integration tests passed on disposable state. Chrome exercised chat, platform workspace and automations with synthetic data. The local service passed authenticated readiness with database schema 10.

## Chat interface · 2026-12-01

Chrome verified progressive Hebrew text, reload, final Markdown and cancellation against a paused provider fixture. In a separate direct chat through the local conversation API, Qwen 3.6 27B produced 66 fragments. The first was available at 1.0 seconds while the run was active, and the completed transcript matched the concatenated fragments at 3.4 seconds.

Chrome verified returning from another project's tools to the original draft, inline sign-in errors, answer-first reading order and recovery after a lost send receipt. The local Linux offline lanes passed 84 unit and 450 integration tests. The browser used Mock inference, synthetic accounts and disposable project data. Physical phone keyboard behavior still needs a device check. [Browser scenarios](TESTING.md#chat-interface)

The composer now offers Quick, Light, Medium, Deep and High. Quick uses a direct response for ordinary automatic chat. The four higher levels allow up to one, two, three and four sub-agents respectively. The earlier three-level release’s local Linux offline lanes passed 84 unit and 438 integration tests, including API dispatch at each ceiling and recovery of saved strength. In one Hebrew automatic conversation, local Qwen 2.5 7B ran the analyst, quality reviewer and manager in three calls (905 tokens). Its median of 2, 4 and 6 was correct. Its final Hebrew answer repeated text and missed the one-sentence requirement. Verification returned `needs_review`. [Interface and routing](README.md#what-you-can-do)

Automatic chat requests a public source check for changing facts. An administrator can enable automatic keyless searches in project Integrations. Pasted public links and project-configured Web profiles require an inline administrator decision. Chrome verified that a Hebrew question reached a cited answer with two previously unconfigured hosts without a review click. Its transport used fixtures. The test also reopened the source cards after reloading the chat. A separate run with the installed Qwen 2.5 7B produced a cited Hebrew answer from the fixture. A live Ashdod weather query initially received HTTP 202 from DuckDuckGo. With the Open-Meteo fallback, the same Hebrew question returned a timestamped temperature and daily range on 2026-12-01. [Research setup](docs/INTEGRATIONS.md#web-and-cited-research)

The web console opens a project conversation for operators and administrators. The sidebar, composer and work-tool pages adapt to viewport size, reading direction and device appearance. Model answers use locally bundled Markdown and syntax highlighting. The local Linux ARM64 offline gates passed 80 unit and 409 integration tests on disposable state. Chrome checked 416 combinations of screen, language, appearance and viewport from 320 to 1920 pixels. The browser scenarios use Mock inference or scripted transport fixtures. All eleven browser scenarios completed on Linux Chromium. The managed-application scenario used an actual private worker. The frontend and browser harness are recorded at `352f130`. Physical phone and software-keyboard validation remains open. [Browser scenarios](TESTING.md#chat-interface)

## שלב 15 · ביקורת קבלה · 1 בדצמבר 2026

בגרסת `bb65d1bcbf06a3899ec8a99f1a86d236e667f985` נבדקו 56 קריטריונים. 38 עברו, אחד נכשל ו־17 חסומים. המוכנות המשוקללת היא 65.03 מתוך 100. באותו מקור עברו 558 בדיקות אופליין ו־11 מסעות דפדפן. הביקורת מצאה טענה שסתרה מקור בדוח מחקר וכן קבלת מודל שגויה מקלט פגום. שימוש מתאים כיום הוא ניסוי פרטי בפיקוח. תוצאות העבר נשמרו להלן. [דוח מלא](docs/audits/2026-12-01-bb65d1b/FINAL_AUDIT_REPORT.md) · [כרטיס קבלה](docs/audits/2026-12-01-bb65d1b/CAPABILITY_SCORECARD.md) · [ממצאים והמשך](docs/audits/2026-12-01-bb65d1b/FINDINGS_AND_NEXT_STEPS.md)

## Phase 14 · Platform integration and deployment readiness

The Cloud audit covers twelve independent scenarios, the bilingual operating workspace and a private deployment rehearsal. The new workspace accepts goals directly, exposes project source and execution results, and retrieves operator-promoted conversation memory. Fresh and restored installations hold recurring execution for authorization. Current checkout acceptance for real inference, constrained code execution and the physical server requires additional qualification. [Detailed matrix](docs/PHASE14_ACCEPTANCE.md) · [Checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Operations](DEPLOYMENT.md)

## Phase 13 · Controlled improvement laboratory · 2026-12-01

Relay generated two typed challengers after repeated failures in its actual planning paths. The workflow challenger failed a mandatory case and was rejected. The routing challenger improved from 5/7 to 7/7 on independently authored cases and passed private stage and rollback checks. Real model-led quality, software patch generation with live inference, and target-host performance remain open. [Phase checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Operator guide](docs/GENERAL_IMPROVEMENT.md)

## Phase 12 · Skills, integrations and project intelligence · 2026-12-01

Relay gained reviewed skills with bilingual discovery, reusable execution receipts, scoped recurring workflows, durable external-action retry protection and source-bound project memory. Independent Cloud tests used real SQLite and browser interaction with synthetic credentials and fixture provider responses. Live account and real-model gates remain open. [Phase checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Using skills](docs/PROJECT_SKILLS.md)

## Phase 11 · Managed full-stack applications · 2026-12-01

The private broker can run approved data applications on unprivileged Linux, preserve their SQLite records across restart and schema updates, and export an offline release. A Hebrew equipment workflow exercised the working service and browser with scripted design replies. The separate CRM request reached the configured local model route in Cloud and received no model reply. Autonomous CRM creation and its follow-up remain BLOCKED. [Checkpoint and receipts](docs/NEXT_ITERATION_STATUS.md) · [Managed application guide](docs/MANAGED_APPLICATIONS.md)

## Phase 10 · Secure development environments · 2026-12-01

Relay now inspects project profiles and can acquire a reviewed, content-addressed wheel through an administrator approval. A Cloud rehearsal fetched the real Bottle package and independently checked its identity, size, digest and cache reuse. Actual offline installation, build and serving of the generated fixture require an enforcing Cloud OCI engine. [Checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Development environments](docs/DEVELOPMENT_ENVIRONMENTS.md)

## Phase 9 · Iterative repository engineering · 2026-12-01

The Cloud review branch adds a repository conversation mode for bounded Python projects. Codex implemented the controller, broker checks and adoption journal. Deterministic tests exercise model decisions and command outcomes through the real API and broker transport. Autonomous model repair and feature quality remain blocked on an installed approved model and enforcing Cloud OCI runtime. [Latest checkpoint and receipts](docs/NEXT_ITERATION_STATUS.md) · [Operator guide](docs/REPOSITORY_ENGINEERING.md)

## Phase 8 · Engineering foundation · 2026-12-01

Codex established the baseline on the matching GitHub main revision, configured CI for pushes and pull requests and separated the verification tiers. The clean-base native scheduler and schema rollback rehearsals passed using synthetic data and Mock inference. The Cloud checkpoint contains the tested revisions, per-tier results, remaining prerequisites and Phase 9 handoff. [Cloud checkpoint](docs/NEXT_ITERATION_STATUS.md) · [Validation backlog](docs/VALIDATION_BACKLOG.md)

## Phase 7 · Integrated workspace and independent acceptance · 2026-12-01

The macOS ARM64 development host and local Linux ARM64 OCI engine passed the scenario evidence recorded in the matrix. Real local inference built and independently verified a static website, while initial small-model and dynamic attempts exposed quality limits. The audited repository patch passed a real before/after regression. Live research, process recovery, timed schedules, isolated lab review, native restore and a shorter Compose volume restore ran on disposable data. [Acceptance matrix](docs/PLATFORM_ACCEPTANCE.md) · [Independent audit](AUDIT_REPORT.md)

The audit patched broker disconnect admission, build input checking, source inventory, archive durability and affected installer pins. Exact local image measurements apply to the documented digests. Rootless target execution, Ubuntu/NVIDIA model load, sustained hardware measurements, second-device access, independent backup media and live integration account paths are open. [Threat model](docs/THREAT_MODEL.md) · [Server acceptance](docs/SERVER_ACCEPTANCE.md)

## Phase 6 · Controlled improvement laboratory · 2026-12-01

| Area | Observed evidence |
|---|---|
| Complete reviewed experiment | Relay interpreted a Sunday workflow in `Asia/Jerusalem`. The administrator reviewed it and the harness ran it manually for the rehearsal. A separate process consumed exactly one typed intent, reproduced the legacy Hebrew tokenization weakness and generated a patch in a private Git worktree. It produced a scored report, learning record and local PR draft. The original checkout's retrieval file remained byte-identical. |
| Independent held-out software comparison | Both arms completed all nine retrieval cases in a real networkless Linux ARM64 OCI image. The pinned incumbent scored 4/9 and the candidate scored 9/9, with five gains and no regressions on the matched cohort. Six additional trusted software, tool-use and security controls passed. A repeat preserved the incumbent and reproduced both scores. The selected fix came from the visible split. Expected held-out values remained outside the candidate job. |
| Release rehearsal | Verified a stopped v5 archive, migrated a disposable staging copy to v6, applied exact approvals to fresh stage and rollback destinations, confirmed state preservation and held automation in the stage. The rollback copy remained schema v5. No live service cutover was part of the experiment. |
| Actual model comparison | Installed Qwen 2.5 7B completed and answered 4/4 held-out cases correctly in both the compact/general and grounded/evidence-reviewer profiles. Reported usage was 371 and 452 tokens respectively, with no flagged fixture contradictions and zero provider cost. The sample did not establish a quality gain. Host telemetry was aggregate and should not be attributed to one arm. |
| Actual public metadata | The opt-in Hugging Face Qwen and BAAI metadata feeds and GitHub dependency advisory feed each returned eight bounded records. The lab captured declared data and labeled unknown compatibility. No weights were downloaded and no project data was sent. |
| Regression | All 301 tests passed with the three OCI opt-in tests enabled. Chrome passed the earlier workflows and the new lab schedule review. |

The pilot qualifies the isolated retrieval patch for review on its fixture cohort. Existing pointed notes may need a separately reviewed lexical reindex because their stored terms predate the tokenizer change. The lab currently implements one reviewed software recipe. Other hypotheses remain proposals. Target-host staging startup, production index migration and live activation remain separate gates. [Lab guide](docs/LAB.md) · [Acceptance commands](TESTING.md)

## Phase 5 · Durable scheduling and background workflows · 2026-12-01

| Area | Observed evidence |
|---|---|
| Native background execution | A disposable Uvicorn process fired a one-time local health sample and a 30-second interval workflow. The interval used project activity and the local model catalog, ran its matching condition and skipped its nonmatching condition. No browser was open. |
| Signed events and restart | A signed synthetic service failure ran a local project inspection. The harness killed Relay across a later due instant. The restarted process caught up from SQLite. Replaying the signed delivery returned the original run ID and did not dispatch again. The global switch denied a new manual run. |
| Real scheduled inference | Installed Qwen 2.5 7B on loopback Ollama summarized a scheduled project receipt and returned its exact identifier. The one call used 155 tokens and zero provider cost. The separate saved conversation continuation test used Mock inference and preserved the same plan and run ID. |
| Browser and offline safety | Chrome passed the prior workflows and the new Hebrew and English dashboard, including approval review, local step receipts, scoped controls, signed deduplication and a timer firing off the dashboard. Offline tests covered DST, clock rollback, overlap, budgets, retries, checkpoint recovery, cancellation, scope drift, uncertain outcomes, and v5-to-v6 upgrade and restore. |

The offline suite passed 274 tests with two prior opt-in OCI tests skipped. Dependency consistency, JavaScript syntax, Compose configuration and Git whitespace checks passed. Notifications are in-app. Live external provider reads, a deployed monitoring sender, production host timing and long-term retention remain acceptance gates. The current model catalog action reads local Relay configuration. [Operator guide](docs/AUTOMATIONS.md) · [Verification commands](TESTING.md)

## Phase 4 · Persistent memory and project intelligence · 2026-12-01

| Area | Observed evidence |
|---|---|
| Real local continuation | On a disposable Field Notes project, Ollama 0.4.0 with installed Qwen 2.5 7B retrieved the recorded storage key and returned it exactly. A competing record from another project was excluded. Building on the existing managed source, Relay checkpointed the design, cancelled, restarted against the same database and resumed the same run ID. The original design took one attempt and was reused. Isolated Chromium passed at 390 and 1280 px. Relay saved observed workflow and solution records from the verified delivery. |
| Isolated document parsing | Real Unix-socket and networkless Linux ARM64 OCI tests extracted Hebrew DOCX and English PDF text and persisted digested untrusted records through the authenticated API. The tested image used the previously reviewed local base plus signed Debian Poppler packages. The previous image failed closed for PDF. |
| Bilingual browser console | Google Chrome passed legacy, integration and Phase 4 flows. The memory scenario tested project scope, provenance, conflict resolution, stale and revision status, approved preferences, Markdown ingestion, run attribution, export, deletion and Hebrew and English mobile layouts. Generation used Mock. |
| Persistence and indexes | Upgraded v4 integration state to v5, backed up and restored memory records and compaction extracts, and rejected cross-project reads. Managed-source tests exercised digest-based updates, stale and restored files, indexed path deletion and removal of superseded vectors. |

On the 16-query synthetic benchmark, lexical retrieval and both installed hybrid models ranked all six English and all six Hebrew matches first in same-language queries. All three missed the expected result in the top three for each of the four cross-language queries. MRR@3 was 0.750 in each run. Median query latency was 0.37 ms for lexical, 103.83 ms for Qwen 7B hybrid and 181.26 ms for Qwen 14B hybrid. Reranking did not change recall on this fixture. Both model paths used actual embeddings. This result supports keeping lexical as the default while qualifying a dedicated multilingual model on a larger representative set.

The offline run passed 243 tests with two opt-in OCI cases skipped. Both OCI cases passed separately. Dependency consistency, JavaScript syntax, Compose configuration and Git whitespace checks passed. PDF supports text layers and DOCX supports the main body. The tested broker image was `sha256:5b3c280e9b7ef415007c3117f640ab465caa1ff68c35f58fcd298c8cd9d9139e`. Rootless target-host acceptance and a cold build of the updated image remain open. [Verification commands](TESTING.md) · [Operator guide](docs/KNOWLEDGE.md) · [Debian Poppler security tracker](https://security-tracker.debian.org/tracker/source-package/poppler)

## Phase 3 · Integrations, browser and research · 2026-12-01

| Area | Observed evidence |
|---|---|
| Live public research and local inference | Relay fetched two approved Python documentation pages from separate public hosts over its pinned HTTPS transport. Installed Qwen 2.5 7B produced a claim with an exact PEP 343 quotation. Both sources had recorded digests and the report was saved to the requested project's private library. The other test project had no document. A separate prompt exercised the extractive fallback when model claims failed validation. |
| Live public provider reads | Wikimedia returned three allowed results for a fixed public Python query. GitHub returned metadata for `python/cpython`. Both requests used the production HTTPS path without credentials. The full search-to-document path also passed with deterministic external responses. |
| Real isolated Chromium | The Linux ARM64 OCI broker replayed both retrieved documents and passed navigation, text and responsive assertions at 390 and 1280 px. It returned a PNG from the short-lived delivery origin. In a separate injected-HTML case, Chromium filled a local form, clicked its inert submit control and followed a staged link. The upstream transport only received GETs. |
| Real Chrome and fixture egress | The console test passed legacy task and engineering flows, profile editing, state changes and confirmed removal, credential rotation, exact approval and denial, redacted receipts, persisted citations and Hebrew and English mobile rendering. |
| Offline and compatibility | All 216 tests passed, including API, SDK, vault, browser sanitizer, SSRF and MCP fixtures. A v3 database with an engineering conversation retained its strategy after upgrading to v4. The existing v1/v2 and archive tests still passed. JavaScript syntax, dependency consistency, Compose configuration and Git whitespace checks passed. |

Brave, credentialed GitHub writes, production endpoints and public MCP server sessions were exercised only through fixtures or remain pending live qualification. The browser profile supports static snapshots of public pages. Dynamic or authenticated sessions remain an open product and security gate. Host-specific deployment, target credential restore and approval history retention also remain open. [Integration guide](docs/INTEGRATIONS.md) · [Acceptance commands](TESTING.md)

## Phase 2 · Secure software engineering · 2026-12-01

| Area | Observed evidence |
|---|---|
| Real model, static delivery | Qwen 2.5 7B generated Field Notes from a natural-language requirement. Relay observed a real npm failure because the draft lacked `package.json`, used its stderr for correction, and completed the offline build. It verified two JavaScript files, ran the built project in Chromium at 390 and 1280 pixels, and independently re-tested the downloaded ZIP. Native Chrome also entered a note in the actual published opaque-iframe preview. The run used five model calls, 7,320 tokens, 67.71 s of execution and $0 provider cost. The browser assertions covered note entry and layout. Secondary copy and UI behavior still need review. |
| Real OCI, synthetic source | Docker Desktop running Linux ARM64 verified network denial, nonroot UID, no engine socket, read-only root and bounded CPU, memory, PIDs, scratch, output and time. Actual Python and Node commands, unittest/compilation profiles, npm build/test/offline install, ESLint, TypeScript and offline pip wheel installation were exercised in the disposable runtime. Rootless Linux remains a target-host gate. |
| Real browser, synthetic backends | Chromium exercised static, Python/SQLite and Node fixtures at both widths. The dynamic server ran as UID 65533 and the browser as UID 65532. The source was read-only to the backend, which could write its own scratch database and was denied the browser's private evidence. A failing backend produced a bounded untrusted traceback while the browser withheld a success receipt. |
| Real model, SQLite gate open | The final Qwen 7B attempt compiled and started a generated Python app. Chromium reached both widths, but note persistence failed with a generated handler error. The corrections switched to the wrong port and then used a threaded server that exhausted the sandbox process limit. Relay blocked delivery. Earlier 7B and 14B attempts exposed additional source and runtime errors. The independently authored SQLite runtime fixture passed. |
| Compatibility | Native Git tests exercised import, symbol search, revision checks, commits and isolated worktrees. The Chrome regression passed the existing Hebrew and English task and conversation workflows using Mock inference. V2 conversation rows remain readable after the additive v3 migration. |

The native offline suite passed 180 tests. JavaScript syntax, dependency consistency and Compose configuration validation passed. The patched Linux ARM64 execution image was tested as `sha256:1016fa748bf10ec359ea21a73748ec358ec3cadd51890d876246f07fccbae25f`. The OCI process list contained zero remaining Relay sandboxes after the runs. The broker is opt-in and uses an independently backed-up private source store. Verified source downloads and static previews are scoped to local delivery. Owner-approved network fetching is currently limited to pinned Python wheels and was exercised with an injected HTTP transport. Open field gates include live rootless Linux acceptance, target image advisory review, broker recovery and approval-bound candidate adoption. [Setup and command reference](docs/ENGINEERING.md) · [Roadmap](ROADMAP.md)

## Phase 1 · Personal orchestration · 2026-12-01

| Area | Evidence |
|---|---|
| Conversations and orchestration | Projects, transcripts, workflow plans, replies and exact worker evidence persist in SQLite. Direct, specialist, parallel and staged execution use the same bounded scheduler capacity as legacy tasks and recipes. Auto favors direct for self-contained goals. |
| Browser and HTTP | Isolated Chrome passed Hebrew RTL and English mobile, reopening saved projects and conversations, authenticated SSE, workflow dependencies, cancellation and same-ID resume, attributed evidence and follow-ups. The same regression covered the existing task desk, recipes and file approvals. Mock drove the browser scenarios. |
| Hard restart and restore | A real `SIGKILL` interrupted a Mock workflow after its first checkpoint. The restart preserved that checkpoint, charged one uncertain model call, and resumed the same run. The interrupted step took its second attempt. A native v2 archive and restore preserved the exact run and transcript records. |
| Native upgrade and rollback | A stopped v1 backup from `5670329` was imported into separate storage. Startup moved it to v2 and returned the exact historical task, shared workspace file and knowledge record. Restarting `5670329` with its original v1 storage returned the same task. |
| Real local HTTP | Ollama 0.4.0 and existing Qwen 2.5 7B weights returned 15 for the exact arithmetic check, then reproduced a phrase from the correct shared note with a successful receipt. A same-title private note was excluded. A configured memory ceiling filtered out the larger catalog candidate. Four turns persisted. The direct and specialist runs took 3.05 s and 8.10 s respectively and used 1,744 model tokens at zero provider cost. |
| Direct versus delegated | In the final Qwen 7B SQLite run, direct completed 6/6 and hit 15/16 anchors in 17.87 s. Forced delegation completed 5/6 and hit 10/16 in 109.82 s. A delegated English case hit the budget guard, and one Hebrew answer passed the original internal checks with two missing benchmark anchors. Overall verification now calls for review when the checks include model judgment or anchor comparison. [Comparison with both installed models](BENCHMARK_GUIDE.md) |
| Boundaries | Model tools can read scoped shared project notes through versioned calls and receipts. Private notes, file writes and shell access remain outside model dispatch. Conversation streams require an operator or admin key. |

The final change passed 148 offline tests on macOS, JavaScript syntax checks, `pip check` and Compose configuration validation. The Docker daemon was stopped, so this phase's container runtime and target deployment remain open. The remaining acceptance work includes human-reviewed Hebrew/English answer quality, NVIDIA and vLLM inference, physical recovery, independent backup media, tailnet policy and deployment-specific advisory triage. Future work includes execution isolation, durable scheduling and conversation retention controls. [Phase 1 tests](TESTING.md) · [Roadmap](ROADMAP.md) · [Task ledger](TASKS.md)

## Development cycle · 2026-11-30

| Status | Component | Evidence |
|---|---|---|
| TESTED | API authentication and external endpoint metadata | Anonymous reads through a mounted ASGI app receive 401, a viewer is authenticated and public liveness stays reachable. The authenticated session description contains the provider origin. The exact destination remains in the owner approval flow, and the configured path is hidden from the settings representation. |
| TESTED | Report parsing and bilingual comparison | Whole JSON reports in common Markdown fences now parse consistently. Duplicate fields and prose outside the report are rejected. Two local synthesis candidates were measured on six bilingual fixtures per model. Prompt-only and JSON-mode candidates reduced 7B completion from 5/6 to 3/6 and 2/6 respectively. The quality acceptance gate remains open. [Per-model results](BENCHMARK_GUIDE.md) |
| TESTED | Container patch floors and inventory | Clean builds passed on Linux ARM64 and emulated AMD64. Both installed the expected six patch levels. Debian's Bookworm tracker reports the same 170 unresolved source-package records on both architectures. Version comparison found no missing published Bookworm package fix in that inventory. Further reachability review remains open. [M9 follow-up](AUDIT_REPORT.md) |
| VERIFIED | Compose state transfer | Upgraded from `708344a` into a separate named volume and returned to the old container and volume. The authenticated API returned the same task digest and file on both. The first run exposed a missing import in the sender. The corrected run and a sender-to-receiver regression passed. A fault-injection test interrupted publication between the database and workspace, and FastAPI refused startup against the marked volume. |
| TESTED | Scheduler persistence and readiness | A terminal SQLite write failure leaves the task recoverable, makes admission and readiness return 503, and withholds the private error text. Restart marks the task interrupted. Local diagnostics await the supervised job instead of polling SQLite indefinitely. Compose probes authenticated readiness. |
| VERIFIED | Browser console | The disposable Chrome run exercised RTL, worker graph, active cancellation, project switching, recipes, file approval and English mobile layout. The initial sandboxed run could not bind loopback. The isolated run with local networking passed. |
| BLOCKED | Physical validation | NVIDIA inference, wall power, physical recovery and tailnet access still require the actual host, backup device or approved tailnet. |

The final application commit `959b057` passed 126 tests on macOS. In each clean Debian ARM64 and emulated AMD64 environment, 125 passed and the test that requires the Docker CLI was skipped. That test passed on the host. `pip check` passed on all three environments. The repeated Chrome and upgrade/rollback checks passed. Mock load completed four of four tasks at each of concurrency 1, 2 and 4. The bilingual Mock comparison completed all six direct calls and all six task graphs. [Current work](TASKS.md) · [Restore procedure](BACKUP_AND_RECOVERY.md)

## Physical server handoff · 2026-11-30

A new installation can start in Mock on Ubuntu 24.04 LTS, stage local weights, then select Ollama CPU/GPU or the private vLLM profile. The systemd unit uses the installed images at boot. The installer provisions a separate administrative Python environment. There is no Git remote configured. The existing branch can be cloned from a verified offline Git bundle. [Day-one commands](SERVER_SETUP.md) · [Transfer and rollback](MIGRATION_GUIDE.md)

| Acceptance on the development machine | Observed result |
|---|---|
| Real Ubuntu boot | A disposable Canonical Ubuntu Server 24.04.5 ARM64 VM installed the Mock deployment from a clean guest using the new installer. Docker 29.10.1 and Compose 5.8.1 started the root-owned service. systemd-analyze verified the unit, .env was 0600, loopback HTTP succeeded and the guest Ethernet IP refused port 8780. A full stop and cold start changed the kernel boot ID, restored the original four-node task digest and accepted a fresh task at zero provider cost. This exercised virtual power-on, not physical AC loss or disk unlock. |
| Python and packaging | 117/117 tests passed natively on macOS. On Debian Linux arm64 and emulated amd64, 116 passed and one Compose-CLI test was skipped in each image because the app has no Docker CLI. The Compose test ran natively. Both images passed pip check. Initial Linux test-fixture execution failed on a noexec scratch mount; a disposable executable test scratch mount allowed the fixture CLI to run. Production permissions were unchanged. |
| Installed operator console | Chrome passed Hebrew/English, mobile layout, task graph, active cancellation, recipe invocation, file confirmation and project navigation against an isolated service. |
| Recovery | An app-built state snapshot was imported into a separate named volume. Re-import to the populated volume was rejected. A historical task digest (58f01bf2e571e0dfae2fc115a52b477ef6e4cef5e7c60c554163e9c820776849), a workspace file and authenticated readiness passed after cutover and again on return to the original project. The drill passed both within the same release and from audited commit b42d8a9 to the new app and back. Both use schema v1. |
| Real private routing | Two simultaneous HTTP tasks each used installed Qwen 14B (QA) and Qwen 7B (manager). Both models stayed resident on the Mac, both tasks finished, and the provider cost was zero. One manager omitted the numerical answer. |
| Bilingual comparison | Of six manager tasks per model, 7B completed five and 14B completed two. Direct paths completed six and four respectively. Raw local reports retain failures. The GPU/VRAM and latency figures for the proposed PC have not been measured. [Cases, load results and rubric](BENCHMARK_GUIDE.md) |
| Controls | Default CPU, GPU and vLLM Compose settings rendered; local mocks exercised staging, digest validation, refusal to overwrite and bounded queues. The optional external handoff was approved/denied over injected transports. No paid inference or model download was performed in this preparation. |

**Open acceptance gates.** NVIDIA enumeration and container runtime on the actual card, vLLM model load and inference, wall power/thermals, physical reboot and disk unlock, restoration from independent media, a granted and a denied tailnet device, operating-system image advisories, and owner-scored Hebrew/English quality. A real provider bill and a migration between different schema versions have not been exercised. The local stack is suitable for supervised evaluation. [Open tasks](TASKS.md)

## Independent audit · 2026-11-30

**Local development and supervised evaluation verified. Production acceptance remains open.** All 89 offline tests passed on macOS and on the patched Debian 12 arm64 image. Chrome exercised the bilingual console, active cancellation and changes of project during a request. Docker retained the exact result and workspace file across the migration drill. The audit fixed SQLite write races and schema validation, task admission and cancellation, project file separation, credential loading, memory browsing and packaging.

In two real Qwen task benchmarks, 7/8 and 8/8 jobs completed, with 4/8 and 5/8 exact manager answers respectively. Direct inference scored 8/8 on the same questions. Five Debian CVEs with available fixes were patched. The image retains 159 package-level advisory matches pending deployment-specific review. The optional Docker CPU Ollama profile also completed a real two-call QA/manager task in 24.21 s using existing weights. The optional image lacks a verified package inventory in this audit. Next gates are a representative bilingual quality evaluation, image triage and acceptance on the intended hardware. [Independent audit](AUDIT_REPORT.md) · [Open work](TASKS.md)

## Original delivery milestones · before the audit

Phase 0 complete. This checkout began empty on an unborn main branch with no remote. Development branch codex/private-ai-foundation. Apple Silicon, Python 3.12, Chrome, Ollama model files and Docker Compose are available. The Docker daemon was stopped at initial inspection. No server hardware is present.

Phase 1 verified with a fresh Python 3.12 venv, pip check, idempotent dependency installation and mode 0600 local credentials. Docker Desktop 29.5.3 is available for a deployment drill.

Phase 2. 12 offline gateway tests passed. A loopback Qwen call returned the expected word (31 tokens).

Phase 3. 10 engine tests passed against the integrated storage and registry. Manager, two workers and a second-level delegate finished a mock run.

Phase 4. Durability, recovery, snapshot restore, indexing and visibility verified on file-backed SQLite.

Phase 5. File traversal, unsafe links and raced or replayed approvals covered. The integrated core suite passed all 36 tests.

Phase 6. Chrome exercised Hebrew/RTL sign-in, knowledge creation, task submission, the live execution tree, recipes and English/mobile navigation. Admin, operator and viewer API paths are covered by offline tests. Full task exports and keyset-paged history are project bound.

Phase 7. All nine registered roles use the bounded engine. The native model and an explicit role-to-model mapping were exercised (live and transport-level respectively). Paid provider dispatch was tested only with synthetic transport.

Phase 8. Verified offline archive/restore and rejection of tampering, unsafe files, live writers and occupied destinations. Role keys stay out of Git and repeat setup preserves existing keys. Process metrics, scoped approvals and redacted action audits are available.

Phase 9. 68 tests pass on native macOS and in the Linux ARM64 app container. Chrome RTL/English and mobile smoke passed. Real Qwen direct accuracy was 8/8 exact; full manager summaries scored 5/8 in the final run, with 8/8 operational completions. The first internal-only Docker network failed to publish the host port; the corrected configuration passed the loopback and restart checks.

Phase 10. Deployment preparation complete. Built the app, verified the same history after container replacement, migrated a snapshot between two separate named volumes and validated CPU/GPU profile configuration plus the multi-architecture Ollama image manifest. Physical Ubuntu, NVIDIA, vLLM and Tailscale remain field checks.

## Release 0.1.0 handoff

The verified MVP runs in Mock mode on loopback, without a GPU or external credentials. Native and container installations use the same task, file, knowledge and recipe paths. The local login key is generated by scripts/setup. The external command requires explicit owner approval, and no real external inference was sent. Local-only jobs and read-only model reports have no shell, host admin or deployment privileges.

One operator and one server process per data directory are supported. Agent and model registration are host configuration tasks. The knowledge store handles bounded UTF-8 text with lexical and corpus-context search. Neural embeddings, arbitrary document parsers, distributed workers, and sandboxed code execution are future work. GitHub Actions is supplied for manual dispatch and was not run remotely. No remote is configured in this checkout.

Next acceptance step: use a representative bilingual evaluation set on the existing model, then repeat the benchmark and restore drill on the eventual Ubuntu/NVIDIA host. See TESTING.md for the observed failures, DEPLOYMENT.md for exact cutover commands, and HARDWARE_REQUIREMENTS.md for the costed option.

## Dynamic Evaluation

Dynamic Evaluation adds private seeded runs, artifact checks, and paired measurements. Public synthetic control passes and local model results describe different actors. [Dynamic evaluation coverage](docs/DYNAMIC_EVALUATION.md#family-status)

## Distributed Relay

The optional Coordinator keeps lease and project-wide state in PostgreSQL. Existing local Relay remains available through a database outage. [Distributed verification](docs/DISTRIBUTED_RELAY.md#test-entry-points)

## Shared RABEN Relay

Two independent Relay companions have joined one temporary PostgreSQL-backed coordinator and shared scoped work and evidence. Activation on the RABEN Render database remains an operator step. [RABEN enrollment](docs/RABEN_SHARED_RELAY.md)
