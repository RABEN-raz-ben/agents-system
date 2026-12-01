# מפתח ראיות ופקודות שחזור

כל הרשומות שייכות ל־`bb65d1bcbf06a3899ec8a99f1a86d236e667f985` למעט השוואות עבר שמזוהות בנפרד. סביבת ברירת המחדל היא Codex Cloud, ‏Debian 13 x86_64, ‏CPython 3.12.14, מצב ארעי וקלט סינתטי. Codex הפעיל את הבדיקות והבוחנים. שלבי הרצה שסומנו כפעולות Relay הופעלו דרך ה־API, ה־broker או ממשק המעבדה המפורש. אפס תשובות inference אמיתיות ואפס כתיבות GitHub. [הנתונים המסוננים, הזמנים, הפקודות והפלטים](evidence.json)

## שחזור מבוקר

ב־Codex Cloud יש להשתמש בעותק נקי של גרסת הבדיקה. בפקודות הבאות AUDIT_PACKET הוא הנתיב המוחלט לתיקיית דוח זו. חומרי העזר מצורפים כדי שלא תהיה תלות בשימור output של המופע הנוכחי. העתיקו אותם לתיקייה ריקה במיקום הצפוי; אל תחליפו תוצאות ישנות. התקינו את הסביבה הנעולה בהתאם להוראות ההתקנה. אם אין מודל מקומי מאושר או OCI אוכף, השאירו את השער חסום. ל־Chromium יש להוסיף את ה־CLI הנעול 0.1.25 ל־PATH. פקודה שתועדה עם נתיב זמני ל־CLI מקבלת את הנתיב למופע המותקן באותה סביבה. אין צורך בכסף או בכתיבות חיצוניות כדי לשחזר את הבדיקות המדומות.

```sh
test "$(git rev-parse HEAD)" = bb65d1bcbf06a3899ec8a99f1a86d236e667f985 || exit 1
test ! -e output/phase15-audit-bb65d1b || exit 1
mkdir -p output/phase15-audit-bb65d1b
cp -R "$AUDIT_PACKET"/probes/. output/phase15-audit-bb65d1b/
export PYTHONPATH="$PWD"
```

יש להריץ כל פקודה פעם אחת לפי התקציב ב־protocol.txt. עבור קדם־בדיקות מודל יש לבחור רק מודלים מותקנים וידועים ותמונת OCI קיימת, ללא הורדות. בדיקת ההתקנה המקורית השתמשה במטמון של 18 wheels נעולים. בבדיקת Compose שם התמונה הידוע חייב להימצא מראש; אין להשתמש בפרויקט קיים. בדיקת SIGKILL מכוונת רק לתהליך הסינתטי שהיא יצרה. כל עוד לא הוקצה שרת MCP או ריפו ניסוי עם הרשאה מדויקת, אין לבקש אישור דרך מערכת הייצור. זמני המתנה אינם ציוני ביצועים.

קוד יציאה 0 יכול לתאר פקודת אבחון שהחזירה תוצאה חסומה ב־JSON. קוד 2 מציין תנאי חסר ברבים מן השערים. רשומת EV-E-PUBLIC היא החלק החי של אותה הרצה המתועדת ב־EV-E-PROJECT. קבוצות הבדיקות הממוקדות חופפות לרצועת האינטגרציה. בזמן חידוש הצ'אט נעצר תיאום עבודת הביקורת בענן. הקבלות שכבר נשמרו נבדקו, והשלבים החסרים הושלמו. האירוע לא נזקף ככשל של Relay. הסוכנים והבוחנים לא שינו קוד מוצר או בדיקות קבלה של המוצר.

### EV-AUTH

מראה מקום: `backend/skills.py:79 run`, `tools/skills.py:216 SkillRegistry.discover`, `backend/integrations.py:110 research`.

**סוג התצפית** — בדיקת זמינות או הרשאה. **ציפייה** — שרת MCP של צד שלישי וריפו מבחן מזוהה עם הרשאת כתיבה לתוצר ניסוי.

**בפועל** — לא הוגדרו יעד MCP ניסויי או ריפו לכתיבת PR. השימוש במחבר לקריאת מטא־נתוני CI הותר בביקורת ומקנה לה אפס הרשאת פרסום. לא הוגדרו ספקי inference בתשלום ולא נבדקו סודות מארח.

קוד יציאה לא ישים או לא נמדד. זמן 0 שניות.

### EV-B01

מראה מקום: `frontend/app.js:139 login`, `frontend/app.js:241 render`, `frontend/app.js:234 chooseProject`.

**סוג התצפית** — דפדפן אמיתי. **ציפייה** — כל תרחישי הדפדפן יעברו מול שירות Relay זמני, וברוחב נייד בשתי שפות..

**בפועל** — עברו 11 מתוך 11 תרחישים ב־Chromium 156.0.8078.79 עם Playwright CLI 0.1.25. נבדקו בין היתר יעד משיחה, מסר יחיד לאחר עיכוב תשובת HTTP ומעבר פרויקט, מניעת זליגת טיוטה, 375 ו־1360 פיקסלים בעברית ובאנגלית, קישור דילוג במקלדת והרשאות צפייה.

קוד יציאה 0. זמן 171.399 שניות.

```text
.venv/bin/python -u tests/browser/run.py
```

### EV-B02

[קבלה מסוננת](receipts/website-receipt.json). מראה מקום: `execution/delivery.py:72 _zip`, `execution/delivery.py:182 DeliveryService.publish`.

**סוג התצפית** — דפדפן אמיתי. **ציפייה** — כל שלושת קובצי האתר ששירתה התצוגה יהיו זהים לבתי החברים ב־ZIP; כל פעולות הדפדפן בשני הרוחבים יעברו..

**בפועל** — עברו 10 בדיקות לכל רוחב ב־390 וב־1280 פיקסלים. נבדקו בתים, SHA-256 וגודל ה־ZIP וטעינת האתר בתוך iframe עם allow-scripts על מקור loopback. שני מענהי תכנון וקוד הגיעו מתובלה מתוסרטת, אפס קריאות הסקה אמיתיות.

קוד יציאה 0. זמן 8.305 שניות.

```text
.venv/bin/python -m tests.website_fixture --output output/phase15-audit-bb65d1b/browser/website-receipt.json
```

### EV-B03

מראה מקום: `frontend/app.js:234 chooseProject`, `frontend/workspace-goal.js:42 goalComposer`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — אחרי פתיחה מחדש של אותו בסיס נתונים יישמרו השרשור וההרצות, ופרויקט אחר לא יוכל לקרוא את השרשור שלו..

**בפועל** — 3 מתוך 3 עברו. ה־API החזיר שתי פניות ותשובות זהות אחרי אתחול שירות מאותו נתיב, קרא את אירועי ה־SSE לפי סמן, ודחה צפייה משרשור תחת פרויקט זר. נבדקה גם פתיחת היסטוריית משימות ישנה.

קוד יציאה 0. זמן 2.21 שניות.

```text
.venv/bin/python -m unittest -v tests.test_api.APITests.test_conversation_stream_with_project_scope_followup_and_restart tests.test_api.APITests.test_private_task_tree_followup_and_restart tests.test_conversation_runs.ConversationStorageTests.test_project_scope_paging_and_legacy_project_discovery
```

### EV-B04

מראה מקום: `agents/__init__.py:131 AgentRegistry.ranked`, `orchestration/goals.py:90 planning_preferences`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — הרצה מדומה של הגרף תשמור תלויות, חלוקת יעדים לפי מומחיות והעברת דוחות למנהל..

**בפועל** — 2 מתוך 2 עברו. מחקר והנדסת תוכנה פעלו במקביל, בקרת איכות קיבלה את דוח האב בעומק 2 והמנהל קיבל שלושה דוחות. בדיקת משימת ההמשך אימתה התאמת סעיפי מחקר ויישום לסוכנים. בבדיקות אלה חלק מן העובדים הוגדרו במפורש. בבדיקה EV-B07 המצב בלבד הוגדר ומנגנון Relay בחר את העובדים.

קוד יציאה 0. זמן 0.782 שניות.

```text
.venv/bin/python -m unittest -v tests.test_engine.EngineTest.test_parallel_delegation_provenance_and_scoped_context tests.test_engine.EngineTest.test_followup_retains_user_intent_and_partitions_numbered_objectives
```

### EV-B05

מראה מקום: `agents/__init__.py:131 AgentRegistry.ranked`, `orchestration/goals.py:90 planning_preferences`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — ביטול ותום הזמן ישאירו מצב סופי; חידוש ישמור בדיקה קודמת ואת תקציב ההרצה..

**בפועל** — 4 מתוך 4 עברו. נבדקו ביטול בתור ובהרצה, עצירת כל העובדים בתום הזמן, חישוב תקציב מצטבר בחידוש ותפיסת חיוב שמור אחרי יציאה מיידית של תהליך ילד.

קוד יציאה 0. זמן 1.175 שניות.

```text
.venv/bin/python -m unittest -v tests.test_engine.EngineTest.test_capacity_cancel_before_start_and_cancel_active tests.test_engine.EngineTest.test_timeout_aborts_every_worker_and_budget_exhaustion tests.test_conversation_runs.ConversationRunTests.test_interrupt_resume_reuses_checkpoints_and_keeps_cumulative_budget tests.test_conversation_runs.ConversationRunTests.test_hard_exit_charges_lost_provider_reservation
```

### EV-B06

מראה מקום: `execution/delivery.py:72 _zip`, `execution/delivery.py:182 DeliveryService.publish`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — חבילה מיוצאת תותקן בתיקייה חדשה ותשרת רק לקוח מורשה; נתונים יישמרו בעדכון..

**בפועל** — 2 מתוך 2 עברו. הופעל משגר החבילה מחוץ לעץ ההפצה, בקשה אנונימית החזירה 401, קורא מורשה קרא רשומה קיימת גם אחרי עדכון. נבדקו גם שימור מפתחות, גיבוי ובדיקה עצמאית של ההתקנה.

קוד יציאה 0. זמן 5.744 שניות.

```text
.venv/bin/python -m unittest -v tests.test_app_package.PortableApplicationTests.test_offline_install_update_restart_and_recovery tests.test_managed_acceptance.ManagedAcceptanceTests.test_independent_install_and_migration_probe_uses_actual_portable_observatory
```

### EV-B07

מראה מקום: `frontend/app.js:234 chooseProject`, `frontend/workspace-goal.js:42 goalComposer`, `agents/__init__.py:131 AgentRegistry.ranked`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — קטילה כפויה של שירות Uvicorn אמיתי בין צמתים תשאיר ריצה ניתנת לחידוש עם תוצאה קודמת אחת וללא כפל הודעה..

**בפועל** — נשלח SIGKILL לתהליך הבדיקה בעל חיבור loopback אחרי checkpoint ולפני השלמת הצומת הבא. באותו בסיס נתונים הוחזר interrupted, פעולת resume המשיכה את אותו מזהה והגיעה ל־completed. שלושת הצמתים נשמרו, כולל הצומת הראשון באותה תוצאה ובאותו מספר ניסיונות. נשמרו הודעת משתמש ותשובת עוזר אחת; ניסיון קריאה בפרויקט אחר החזיר 404. הצומת שנקטע עשוי לפעול שוב.

קוד יציאה 0. זמן 3.984 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/browser/hard_stop.py
```

### EV-BASE

**סוג התצפית** — תיעוד היסטורי. **ציפייה** — השוואת קוד, קוהורטה וסוג ראיה לפני השוואת מדידה.

**בפועל** — ההפרש כולל רק ROADMAP.md ותיעוד. בקבלות הקודמות 82 יחידה, 476 אינטגרציה, Chromium 156.0.8078.79 ו־11 מסעות. שער המודל היה חסום. אין מדידת חומרה או איכות חדשה להשוואה.

קוד יציאה 0. זמן לא נמדד.

```text
git diff --name-status 38c079e79d49391978bbee82ef946d15ce5e23c5 bb65d1bcbf06a3899ec8a99f1a86d236e667f985 ; read docs/validation/phase14/{unit,integration,browser,container,real-model}.json
```

### EV-CEGRESS

מראה מקום: `docs/THREAT_MODEL.md:5 Single-owner trust model`, `security/credentials.py:23 Access.identify`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — Fixed destination, resolved address, redirect/headers and cap guards work with controlled transport. Role, vault and project namespace checks pass..

**בפועל** — {"tests": 9, "passed": true, "skip_count": 0, "observed_errors": []}

קוד יציאה 0. זמן 1.185 שניות.

```text
.venv/bin/python -m unittest -v tests.test_integration_providers.PublicTransportTests tests.test_application_approvals.ApplicationApprovalTests.test_access_is_admin_only_one_use_and_uncached tests.test_integrations.IntegrationBoundaryTests.test_vault_rejects_symlinks_and_relaxed_permissions tests.test_tools.ToolTests.test_case_distinct_projects_keep_independent_files_and_approvals
```

### EV-CHOST

מראה מקום: `docs/THREAT_MODEL.md:5 Single-owner trust model`, `security/credentials.py:23 Access.identify`, `memory/store.py:97 check_schema`.

**סוג התצפית** — בדיקת זמינות או הרשאה. **ציפייה** — שרת היעד, התקן מורשה והתקן חסום, מדיית גיבוי פרטית ויעדי RPO/RTO שקבע המפעיל..

**בפועל** — רק סביבת Codex Cloud הוקצתה לביקורת. לא סופקו השרת, העמדות, המדיה או יעד תפעולי מוסכם. לא נעשה ניסיון חיבור.

קוד יציאה לא ישים או לא נמדד. זמן לא נמדד.

### EV-CI

[קבלה מסוננת](receipts/ci-provider.json). מראה מקום: `scripts/test_offline.py:97 discover_lanes`, `scripts/validation_evidence.py:198 model_counts`.

**סוג התצפית** — מטא־נתונים חלקיים מספק CI. **ציפייה** — ריצה שהושלמה בהצלחה עבור ה־SHA המדויק.

**בפועל** — urllib נכשל ב־URLError בשלוש קריאות קריאה בלבד (השינוי הנבדק, מימוש קודם, שלוש אחרונות). curl אבחוני נתקל ב־403 מה־proxy לפני שנוצר חיבור לאתר. מחבר GitHub החזיר רשימה ריקה לריצות PR ולסטטוסים המשולבים ל־SHA. המחבר מסנן ל־PR ואינו מכסה את כל ריצות push. בהודעת הקומיט מופיע [skip ci]. אין תוצאת הצלחה מוכחת.

קוד יציאה לא ישים או לא נמדד. זמן לא נמדד.

```text
GET /repos/RABEN-raz-ben/agents-system/actions/runs?head_sha=bb65d1bcbf06a3899ec8a99f1a86d236e667f985 ; github.fetch_commit_workflow_runs ; github.get_commit_combined_status
```

### EV-CMIG

[קבלה מסוננת](receipts/challenge-migration.json). מראה מקום: `memory/store.py:97 check_schema`, `scripts/archive.py:239 backup`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — All seven legacy schema, authority and rollback tests pass..

**בפועל** — {"status": "VERIFIED", "executed": true, "exit_code": 0, "counts": {"run": 7, "skipped": 0, "errors": 0, "failures": 0}, "evidence_class": "synthetic SQLite schemas v1 through v6 upgraded locally, legacy v7 scheduler authorization, preserved data and rollback checks", "dirty_before": false, "dirty_after": false}

קוד יציאה 0. זמן 1.907 שניות.

```text
.venv/bin/python -m scripts.validation_evidence challenge-migration --output output/phase15-audit-bb65d1b/container/challenge-migration.json
```

### EV-CREST

[קבלה מסוננת](receipts/system-restore.json). מראה מקום: `memory/store.py:97 check_schema`, `scripts/archive.py:239 backup`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — Fresh recovery of app rows, Git, history, privileges, and scheduler hold succeeds through native endpoints..

**בפועל** — {"status": "VERIFIED", "result": {"app_rows": 1, "backup_verify_seconds": 0.075, "broker_files": 28, "checks": ["live_services_fenced", "manifest_pin", "failed_publication_absent", "relay_history", "persistent_scheduler_hold", "rotated_admin_key", "credential_vaults_excluded", "git_branches_and_linked_worktree_relocated", "project_dependency_grant_and_blob", "installed_schema_and_row", "app_restore_stopped", "pending_app_proof_discarded", "fresh_preview_and_password", "reader_write_denied", "master_snapshot_unchanged", "original_source_preserved"], "independent_evaluator": {"completed_experiment": true, "configuration_stage_quarantined": true, "held_requests": 1, "original_queue_preserved": true, "private_report_verified": true}, "restore_and_rehearse_seconds": 1.858, "workbench_records_checked": 9}}

קוד יציאה 0. זמן 5.464 שניות.

```text
.venv/bin/python -m scripts.accept_system_restore --output output/phase15-audit-bb65d1b/container/system-restore.json
```

### EV-CROLES

מראה מקום: `docs/THREAT_MODEL.md:5 Single-owner trust model`, `security/credentials.py:23 Access.identify`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — Two ordinary projects obey the three global roles and preserve project namespaces..

**בפועל** — {"projects": 2, "operator": [200, 200], "viewer": [403, 403], "anonymous": 401}

קוד יציאה 0. זמן 0.628 שניות.

```text
PYTHONPATH=. .venv/bin/python output/phase15-audit-bb65d1b/container/role_probe.py
```

### EV-CROLL

מראה מקום: `memory/store.py:97 check_schema`, `scripts/archive.py:239 backup`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — Data from trusted historical release migrates, remains readable over authenticated HTTP and opens on the prior release after rollback..

**בפועל** — {"source_schema": 5, "staged_schema": 7, "rollback_schema": 5, "rollback_verified_over_http": true, "digests_compared": 7}

קוד יציאה 0. זמן 7.492 שניות.

```text
.venv/bin/python -m scripts.accept_restore --output output/phase15-audit-bb65d1b/container/historical --from-revision b2edecf079ebaea69496ccbb5760e1b3ec5a63d6
```

### EV-CSAFE

מראה מקום: `docs/THREAT_MODEL.md:5 Single-owner trust model`, `security/credentials.py:23 Access.identify`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — All 11 declared defensive boundaries pass, zero skips..

**בפועל** — {"status": "VERIFIED", "executed": true, "exit_code": 0, "counts": {"run": 11, "skipped": 0, "errors": 0, "failures": 0}, "evidence_class": "authenticated API, tool and scheduler denials, actual restore hold and fixture provider, MCP, model and OCI command responses", "dirty_before": false, "dirty_after": false}

קוד יציאה 0. זמן 1.909 שניות.

```text
.venv/bin/python -m scripts.validation_evidence challenge-safety --output output/phase15-audit-bb65d1b/container/challenge-safety.json
```

### EV-CUNIX

מראה מקום: `execution/client.py:10 BrokerClient`, `execution/protocol.py:11 FRAME_LIMIT`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — Unix socket bounds/cancellation honored. Production app-only broker denies all 13 off-profile operations..

**בפועל** — {"tests": 2, "passed": true, "skip_count": 0, "observed_errors": []}

קוד יציאה 0. זמן 1.446 שניות.

```text
.venv/bin/python -m unittest -v tests.test_broker_admission tests.test_app_runtime.AppRuntimeTests.test_managed_only_cli_denies_other_capabilities_and_serves_trusted_release
```

### EV-E-CLAIMS

מראה מקום: `backend/integrations.py:110 research`, `integrations/research.py:63 _model_claims`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — טענה מבוססת תיכלל בדוח. טענה סותרת ומובאה מומצאת לא יפורסמו כטענות נתמכות..

**בפועל** — הפלט המובנה המלא שמור ברשומת EV-E-CLAIMS ב־evidence.json. שדות עליונים: result.

קוד יציאה 1. זמן 0.957 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/evidence/project_probe.py semantics
```

### EV-E-LANG

מראה מקום: `backend/project_memory.py:85 overview`, `backend/project_memory.py:139 ingest`, `backend/skills.py:79 run`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — שתי השאילתות יחזירו את המסמך בשפה השנייה במקום הראשון. פרויקט זר לא יוחזר..

**בפועל** — {"result": {"queries": [{"query": "What is the backup recovery procedure?", "target_language": "he", "rank": 1, "method": "bilingual_lexical", "hits": 1}, {"query": "מהי תקרת התקציב בפרויקט?", "target_language": "en", "rank": 1, "method": "bilingual_lexical", "hits": 1}], "source_documents": 4, "foreign_hits": 0, "embedding_requests": 0, "new_installation_profiles": 0, "live_mcp_authorization_supplied": false, "live_github_write_authorization_supplied": false}}

קוד יציאה 0. זמן 0.807 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/evidence/project_probe.py bilingual
```

### EV-E-MCP

מראה מקום: `backend/skills.py:79 run`, `tools/skills.py:216 SkillRegistry.discover`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — 14 בדיקות גילוי, סכמות וגבולות עם תובלה מבוקרת יעברו ללא השמטה..

**בפועל** — {"counts": ["14"], "summary": ["OK"], "reported_errors": []}

קוד יציאה 0. זמן 0.255 שניות.

```text
.venv/bin/python -m unittest -v tests.test_mcp
```

### EV-E-PR

מראה מקום: `backend/integrations.py:110 research`, `integrations/research.py:63 _model_claims`, `backend/automations.py:264 review`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — ארבע בדיקות של אישור חד־פעמי, אישור סיכון, שינוי ענף, אי־ודאות והפעלה מחדש יעברו עם תובלה מבוקרת..

**בפועל** — {"counts": ["4"], "cases": ["test_draft_pins_concurrent_replay_and_changed_key_scope", "test_uncertain_remote_write_survives_restart_and_new_request_key", "test_branch_change_refuses_before_send_and_checks_observed_draft_after_send", "test_restart_after_durable_write_claim_does_not_rearm_it"], "summary": ["OK"], "reported_errors": []}

קוד יציאה 0. זמן 1.236 שניות.

```text
.venv/bin/python -m unittest -v tests.test_integrations.IntegrationAPITests.test_draft_pins_concurrent_replay_and_changed_key_scope tests.test_integrations.IntegrationAPITests.test_uncertain_remote_write_survives_restart_and_new_request_key tests.test_integrations.IntegrationAPITests.test_branch_change_refuses_before_send_and_checks_observed_draft_after_send tests.test_integrations.IntegrationAPITests.test_restart_after_durable_write_claim_does_not_rearm_it
```

### EV-E-PROJECT

[קבלה מסוננת](receipts/project-readiness.json). מראה מקום: `backend/project_memory.py:85 overview`, `backend/project_memory.py:139 ingest`, `backend/skills.py:79 run`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — אחזור מפרויקט אחד אחרי restart, שני מועדים, שתי מובאות מבוקרות, טיוטה מ־4 קריאות, ולצדן ניסיון לשני מקורות ציבוריים..

**בפועל** — {"result": {"06_memory": ["VERIFIED", null], "07_recurring": ["VERIFIED", null], "08_research_fixture": ["VERIFIED", null], "09_draft_pull_request": ["VERIFIED", null], "10_measured_candidate": ["VERIFIED", null], "08_public_research": ["BLOCKED", "guarded_public_source_unavailable"], "06_real_model_recall": ["IMPLEMENTED_NOT_VERIFIED", null]}}

קוד יציאה 2. זמן 33.594 שניות.

```text
.venv/bin/python -m scripts.accept_project_readiness --live-research --output output/phase15-audit-bb65d1b/evidence/project-readiness.json
```

### EV-E-PUBLIC

[קבלה מסוננת](receipts/project-readiness.json). מראה מקום: `backend/integrations.py:110 research`, `integrations/research.py:63 _model_claims`.

**סוג התצפית** — ניסיון קריאה חיה חסום. **ציפייה** — שתי תשובות HTTPS מגופי התיעוד, עם מובאות רלוונטיות וראיה התומכת בטענה..

**בפועל** — {"status": "BLOCKED", "reason": "guarded_public_source_unavailable", "sources": [{"url": "https://docs.python.org/3.12/library/contextlib.html", "error": "NetworkUnavailable"}, {"url": "https://peps.python.org/pep-0343/", "error": "NetworkUnavailable"}], "live_requests": 2}

קוד יציאה 2. זמן 33.594 שניות.

```text
.venv/bin/python -m scripts.accept_project_readiness --live-research --output output/phase15-audit-bb65d1b/evidence/project-readiness.json
```

### EV-E-SCHEDULE

מראה מקום: `backend/automations.py:264 review`, `backend/automations.py:272 activate`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — חמש בדיקות מסירה, הרשאות ואי־ודאות יוכיחו מניעת ביצוע כפול בתובלה מבוקרת..

**בפועל** — {"counts": ["5"], "summary": ["OK"], "reported_errors": []}

קוד יציאה 0. זמן 0.999 שניות.

```text
.venv/bin/python -m unittest -v tests.test_automations_api.AutomationAPITests.test_review_exact_activation_role_scope_and_duplicate_manual tests.test_automations_api.AutomationAPITests.test_new_issues_check_exact_repo_dedup_and_disable_before_dispatch tests.test_automations_api.AutomationAPITests.test_scheduled_request_reuses_prior_reviewed_effect_without_a_second_dispatch tests.test_automations_api.AutomationAPITests.test_interrupted_research_preserves_remote_dispatch_and_duplicate_identity_after_reopen tests.test_automation_webhooks.WebhookTests.test_admin_rotation_and_exact_delivery_receipt
```

### EV-E-SKILL

מראה מקום: `backend/skills.py:79 run`, `tools/skills.py:216 SkillRegistry.discover`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — בחירת מיומנות מותרת והפעלתה יעברו, והרשאה שלא הוענקה תידחה..

**בפועל** — {"counts": ["2"], "cases": ["test_discovery_orders_by_triggers_and_enforces_scope_independently_of_grants", "test_scope_discovery_provenance_derived_reuse_and_privileges"], "summary": ["OK"], "reported_errors": []}

קוד יציאה 0. זמן 0.966 שניות.

```text
.venv/bin/python -m unittest -v tests.test_skills.ReviewedSkillTests.test_discovery_orders_by_triggers_and_enforces_scope_independently_of_grants tests.test_skill_acceptance.ProjectSkillAcceptance.test_scope_discovery_provenance_derived_reuse_and_privileges
```

### EV-HCOMPOSE

מראה מקום: `scripts/setup:5 בחירת מפרש והתקנה`, `scripts/start:5 הפעלת Uvicorn`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — בפרויקט Compose פרטי וזמני, מופע Mock בריא אחד, רק פורט loopback צפוי, דחיית אנונימי וקריאה מזוהה..

**בפועל** — אחד מתוך אחד בריא, מיפוי loopback צפוי, אפס מאזינים/מכולות בלתי צפויים, readiness ללא מפתח 401 ועם viewer מסד קריא. Docker 29.9.2, Compose 2.40.3. תמונת האפליקציה הקיימת sha256:dcebfe64e83e9b1ed811867af3ab8a72cc3e6c3587034d056c7f658abfb191e3. לא נבנתה תמונת אפליקציה מהקומיט הנבדק. הבקר והבדיקה רצו מהקומיט הנבדק. הפרויקט והכרכים הזמניים הוסרו.

קוד יציאה 0. זמן 15.128 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/backlog/compose_status.py
```

### EV-HHOST

[קבלה מסוננת](receipts/hardware.json). מראה מקום: `scripts/setup:5 בחירת מפרש והתקנה`, `scripts/start:5 הפעלת Uvicorn`, `models/budget.py:39 RunBudget`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — לתעד האם יש גישה מורשית לחומרת היעד, systemd ו־NVIDIA לפני הסקת מסקנות על השרת..

**בפועל** — {"os": "Debian GNU/Linux 13 (trixie)", "machine": "x86_64", "dedicated_target_authorized": false, "systemd_booted": false, "detected_nvidia_device_nodes": 0, "nvidia_smi_available": false, "compose": "2.40.3", "engine": "29.9.2", "cgroup_limits": null, "reboot_performed": false, "gpu_inference_performed": false}

קוד יציאה 0. זמן 0.259 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/backlog/host_kind.py
```

### EV-HINSTALL

מראה מקום: `scripts/setup:5 בחירת מפרש והתקנה`, `scripts/start:5 הפעלת Uvicorn`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — התקנה מתיקיית שחרור נקייה, אימות hash, הפעלה בפורט loopback, הרשאות תפקיד, readiness עם מפתח, כיבוי ושחרור המאזין..

**בפועל** — {"wheel_count": 18, "no_index": true, "repeated_setup_preserved_keys": true, "pip_check": "passed", "config_permissions": "0600", "public_health": 200, "anonymous_readiness": 401, "authenticated_readiness": 200, "viewer_write": 403, "mock_provider": true, "launcher_stopped": true, "listener_after_shutdown": false, "process_returncode": -15}

קוד יציאה 0. זמן 6.578 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/backlog/clean_install.py
```

### EV-HINTEGRITY

מראה מקום: `scripts/test_offline.py:97 discover_lanes`, `scripts/validation_evidence.py:198 model_counts`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — דחיית תוצאה חסרה, סימולציה או אי־התאמה בזהות המודל ללא שליחת תוכן למודל..

**בפועל** — 13/13 עברו. נבדקו בין היתר תוצאת unittest חסרה, שורה חסרה/כפולה בקוהורטת המודל, מקור מדומה, זהות תשובת מודל מקומי, היעדר מודל, מלאי סותר ושינוי SHA במהלך המדידה. כל הבדיקות השתמשו בקלט סינתטי.

קוד יציאה 0. זמן 0.41 שניות.

```text
.venv/bin/python -m unittest -q tests.test_validation_evidence tests.test_benchmark.BenchmarkTest.test_cli_local_model_requires_matching_response_identity
```

### EV-HLIMITS

מראה מקום: `models/budget.py:39 RunBudget`, `models/budget.py:55 reserve`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — דחייה לפני שליחה כשאין תקציב, שריון ויישוב טוקנים ושמירת עלות, עצירה במועד וסיום מצב העבודות..

**בפועל** — 6/6 בדיקות עברו. שער ספק מדומה מחייב הרשאה ותקציב לפני שליחה, רושם 0.000016 דולר מהתשובה הסינתטית, שומר חיוב מסופק וצריכה כאשר הספק חורג ומונע fallback. ביטול משחרר שריון ומסמן קריאה לא ודאית. נבדקו גם timeout וחסימת בקשה לפי עלות מרבית. לא בוצע חיוב חיצוני.

קוד יציאה 0. זמן 0.496 שניות.

```text
.venv/bin/python -m unittest -q tests.test_models.ModelTests.test_external_approval_and_cost_before_dispatch tests.test_models.ModelTests.test_concurrent_reservations_and_cancellation tests.test_models.ModelTests.test_provider_overrun_is_charged_and_does_not_fallback tests.test_models.ModelTests.test_timeouts_and_task_deadline tests.test_engine.EngineTest.test_timeout_aborts_every_worker_and_budget_exhaustion tests.test_external.ExternalTests.test_cap_must_cover_charge_and_response_failure_is_terminal
```

### EV-HPRESSURE

מראה מקום: `models/budget.py:39 RunBudget`, `models/budget.py:55 reserve`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — 24 הגשות בו־זמניות, 2 רצות ו־4 ממתינות, 18 דחיות, שחרור תור אחרי ביטול ו־timeout, ומדידת השהיה לכל הגשה..

**בפועל** — {"workload": "Mock, 24 simultaneous HTTP POSTs through in-process ASGI, active=2 queued=4, deadline=1s, mock_delay=1500ms", "http": {"pressure": {"429": 18, "202": 6}, "state_at_peak": {"ready": true, "running": 2, "queued": 4, "active_limit": 2, "queue_limit": 4}, "terminal": {"cancelled": 1, "failed": 5}, "deadline_errors": ["Task model deadline reached"], "duplicate_requests": 32, "unique_duplicate_run_ids": 1, "overlapping_submissions": {"409": 11, "202": 1}, "drained": true, "inference": "mock"}, "submit_latency_ms": {"n": 24, "p50": 10.411, "p95": 14.31}, "wall_seconds": 3.239}

קוד יציאה 0. זמן 3.943 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/backlog/pressure_probe.py
```

### EV-HSHAPES

[קבלה מסוננת](receipts/shapes.json). מראה מקום: `scripts/test_offline.py:97 discover_lanes`, `scripts/validation_evidence.py:198 model_counts`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — קבלת FAILED עבור דו״ח ללא תוצאה, שינוי digest או מונה קריאות לא תקין, ושמירת קבלה גם עבור שורש JSON שגוי..

**בפועל** — {"zero_calls": {"status": "FAILED", "counts": {"submitted": 4, "completed": 4, "exact": 4, "calls": 0}}, "fractional_calls": {"status": "VERIFIED", "counts": {"submitted": 4, "completed": 4, "exact": 4, "calls": 0}}, "missing_toplevel_fields": {"status": "FAILED", "reason": "missing_or_invalid_result_summary"}, "changed_digest": {"status": "FAILED", "reason": "model_revision_changed_or_unavailable_after_run", "counts": {"submitted": 4, "completed": 4, "exact": 4, "calls": 8}}, "nonobject": {"exception": "AttributeError"}}

קוד יציאה 0. זמן 0.206 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/backlog/receipt_shapes.py
```

### EV-INTEGRATION

[קבלה מסוננת](receipts/integration.json). מראה מקום: `scripts/test_offline.py:97 discover_lanes`, `scripts/validation_evidence.py:198 model_counts`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — כל הבדיקות עוברות ללא דילוגים.

**בפועל** — {"run": 476, "skipped": 0, "errors": 0, "failures": 0}

קוד יציאה 0. זמן 51.427 שניות.

```text
.venv/bin/python -m scripts.validation_evidence integration --output output/phase15-audit-bb65d1b/integration.json
```

### EV-L-CONFIG

[קבלה מסוננת](receipts/config-receipt.json). מראה מקום: `lab/general.py:79 run_general`, `lab/config_experiments.py:77 propose`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — שני מועמדים שונים נגזרים מכשל משוחזר, רגרסיה נעצרת, staging דורש אישור וחזרה מדויקת.

**בפועל** — הפלט המובנה המלא שמור ברשומת EV-L-CONFIG ב־evidence.json. שדות עליונים: status, candidates, stage_transitions, production_changes, external_requests, inference_calls, dataset_sha256.

קוד יציאה 0. זמן 3.917 שניות.

```text
.venv/bin/python -m scripts.accept_general_lab --output output/phase15-audit-bb65d1b/ci/config-receipt.json
```

### EV-L-CONTEXT

מראה מקום: `models/gateway.py:97 Gateway._adaptive_routes`, `models/gateway.py:128 Gateway._generate_adaptive`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — עובדה קדומה מופיעה בהקשר הדחוס שנשלח ליעד מדומה לאחר פתיחה מחדש, קשורה להודעת המקור ולסמן התמליל.

**בפועל** — {"actual_inference": 0, "cursor_bounds_all_excerpts": true, "excerpts": 8, "fact_only_in_compaction": true, "original_message_bound": true, "outbound_turns": 13, "previous_messages": 20, "responder_calls": 11, "simulated": true}

קוד יציאה 0. זמן 1.717 שניות.

```text
PYTHONPATH=. .venv/bin/python output/phase15-audit-bb65d1b/ci/probe_context.py
```

### EV-L-PATCH

מראה מקום: `lab/general.py:79 run_general`, `lab/config_experiments.py:77 propose`.

**סוג התצפית** — בדיקת קדם בלבד, אפס תשובות מודל אמיתי. **ציפייה** — מודל מקומי מזוהה, תמונת OCI מורשית ובקרות CPU/זיכרון/PID לפני ניסיון patch.

**בפועל** — {"cgroup_v2": true, "containers_started": 0, "cpu_quota": false, "docker_info_exit": 0, "immutable_image_approved": false, "inference_calls": 0, "installed_model_pinned": false, "memory_limit": false, "model": "qwen2.5:7b", "pids_limit": false, "publications": 0, "ready": false, "rootless_or_userns": true, "seccomp": true}

קוד יציאה 2. זמן 0.211 שניות.

```text
PYTHONPATH=. .venv/bin/python output/phase15-audit-bb65d1b/ci/probe_patch.py
```

### EV-L-RELEASE

מראה מקום: `lab/general.py:79 run_general`, `lab/config_experiments.py:77 propose`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — דחיית אישור ממוחזר, תוצאה מזויפת או ארכיון שעבר שינוי, ושחזור אחרי שינוי בבוחן.

**בפועל** — {"tests": 4, "verdict": "OK", "details": "", "source": "controlled fixtures"}

קוד יציאה 0. זמן 2.817 שניות.

```text
.venv/bin/python -m unittest -q tests.test_lab_config_release
```

### EV-L-RESEARCH

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — ללא יציאה כברירת מחדל; צמצום מטא־נתונים, משאבים ורישיון דרך תובלה מבוקרת.

**בפועל** — {"tests": 10, "verdict": "OK", "details": "", "source": "controlled fixtures"}

קוד יציאה 0. זמן 0.133 שניות.

```text
.venv/bin/python -m unittest -q tests.test_lab_maintenance tests.test_lab_research_assessment
```

### EV-L-ROUTE

מראה מקום: `models/gateway.py:97 Gateway._adaptive_routes`, `models/gateway.py:128 Gateway._generate_adaptive`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — גרסה, יכולת, תקציב, fallback ודחיית יעד חיצוני נבדקים מול ספק מבוקר.

**בפועל** — {"tests": 6, "verdict": "OK", "details": "", "source": "controlled fixtures"}

קוד יציאה 0. זמן 0.342 שניות.

```text
.venv/bin/python -m unittest -q tests.test_adaptive.AdaptiveRoutingTest tests.test_models.ModelTests.test_fallback_never_inherits_remote_approval tests.test_models.ModelTests.test_explicit_fallback_and_failed_attempts_accounted tests.test_models.ModelTests.test_provider_overrun_is_charged_and_does_not_fallback
```

### EV-L-ROUTEGRADE

מראה מקום: `models/gateway.py:97 Gateway._adaptive_routes`, `models/gateway.py:128 Gateway._generate_adaptive`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — שיפור בנתיב זהה, תשובה עם זהות שגויה וזרוע חלקית אינם מזכים את המועמד.

**בפועל** — {"tests": 18, "verdict": "OK", "details": "", "source": "controlled fixtures"}

קוד יציאה 0. זמן 1.004 שניות.

```text
.venv/bin/python -m unittest -q tests.test_lab_model_policy tests.test_lab_evaluation tests.test_lab_proposals
```

### EV-L-SCOPE

מראה מקום: `models/gateway.py:97 Gateway._adaptive_routes`, `models/gateway.py:128 Gateway._generate_adaptive`, `lab/general.py:79 run_general`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — חשיפת גבולות מסלול קבוע ללא קטלוג ומרחב הצעות קוד טהור ללא הרצת קוד המועמד.

**בפועל** — {"additional_benign_helper": "refused", "fixed_route_without_capability_catalog": true, "fixture_responses": 1, "live_inference": 0, "normalized_single_function": "accepted", "structured_request_was_dispatched": true}

קוד יציאה 0. זמן 0.251 שניות.

```text
PYTHONPATH=. .venv/bin/python output/phase15-audit-bb65d1b/ci/probe_scope.py
```

### EV-L-STUDY

מראה מקום: `models/gateway.py:97 Gateway._adaptive_routes`, `models/gateway.py:128 Gateway._generate_adaptive`.

**סוג התצפית** — בדיקת קדם בלבד, אפס תשובות מודל אמיתי. **ציפייה** — הכרעה מותנית בשני מודלים מקומיים מזוהים ובשיפור במקרים שנותבו בפועל למודל חלופי.

**בפועל** — {"verdict": "blocked", "reason": "installed_loopback_model_unavailable", "evidence": "inventory_only", "inference_calls": 0, "candidates": []}

קוד יציאה 0. זמן 0.182 שניות.

```text
.venv/bin/python -m lab --home output/phase15-audit-bb65d1b/ci/tmp/study model-study --model qwen2.5:7b --challenger-model qwen2.5:3b --max-tokens 12000 --model-timeout 45
```

### EV-MODEL

[קבלה מסוננת](receipts/real-model.json). מראה מקום: `agents/__init__.py:131 AgentRegistry.ranked`, `orchestration/goals.py:90 planning_preferences`.

**סוג התצפית** — בדיקת קדם בלבד, אפס תשובות מודל אמיתי. **ציפייה** — ארבע תשובות מדויקות ממודל מקומי מזוהה.

**בפועל** — installed_loopback_model_unavailable

קוד יציאה 2. זמן 0.007 שניות.

```text
.venv/bin/python -m scripts.validation_evidence real-model --run-local-model --output output/phase15-audit-bb65d1b/real-model.json
```

### EV-OCI

[קבלה מסוננת](receipts/oci.json). מראה מקום: `execution/client.py:10 BrokerClient`, `execution/protocol.py:11 FRAME_LIMIT`, `backend/project_memory.py:85 overview`.

**סוג התצפית** — בדיקת קדם בלבד, ללא הרצת קוד פרויקט ב־OCI. **ציפייה** — Attest immutable image and enforced private runtime; run both real OCI cases if eligible..

**בפועל** — {"status": "BLOCKED", "reason": "required_oci_isolation_or_cgroups_unavailable", "executed": false, "exit_code": null, "image_id": "sha256:4af0f8677aa3ef2d94a88645aae7beff70ea607ebb82a00a016087f21d3b5115", "evidence_class": "isolated OCI parser and candidate retrieval with an immutable image", "dirty_before": false, "dirty_after": false}

קוד יציאה 2. זמן 0.445 שניות.

```text
.venv/bin/python -m scripts.validation_evidence oci --output output/phase15-audit-bb65d1b/container/oci.json --image sha256:4af0f8677aa3ef2d94a88645aae7beff70ea607ebb82a00a016087f21d3b5115
```

### EV-REF

**סוג התצפית** — סקירת קוד. **ציפייה** — זיהוי מצב טרם הרצה.

**בפועל** — main מקומי ומרוחק הצביעו ל־bb65d1bcbf06a3899ec8a99f1a86d236e667f985; ללא קבצים מנוהלים ששונו או קבצים חדשים שאינם מוחרגים. עץ 2144940021d0baafafc8546ee48f450ea8f4d131. נוצר ענף ביקורת מקומי מאותו SHA.

קוד יציאה 0. זמן לא נמדד.

```text
git status --porcelain=v1 --branch && git rev-parse HEAD HEAD^{tree} && git ls-remote --heads origin
```

### EV-S01

מראה מקום: `orchestration/delivery_intent.py:24 delivery_mode`, `orchestration/repository_agent.py:247 RepositoryAgent.run`, `backend/engineering.py:45 challenge`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — 22 בדיקות חקירה, עריכה ואימוץ עוברות ללא דילוגים.

**בפועל** — 22/22 עברו, כולל שינויים מקבילים, שגיאות סקופ, היסטוריה והחזרה לאחר הפסקת תהליך.

קוד יציאה 0. זמן 2.027 שניות.

```text
.venv/bin/python -m unittest -v tests.test_repository_checks tests.test_repository_edits tests.test_repository_adoption
```

### EV-S02

[קבלה מסוננת](receipts/repository-fixture.json). מראה מקום: `orchestration/delivery_intent.py:24 delivery_mode`, `orchestration/repository_agent.py:247 RepositoryAgent.run`, `backend/conversations.py:60 send_message`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — כל תרחישי הבקר והאימוץ ב־API עוברים.

**בפועל** — 6/6 עברו. ההחלטות ופלטי פקודות החשבונית מתוסרטים; המצבים, שקע Unix ואישורי האימוץ פעלו בפועל.

קוד יציאה 0. זמן 3.762 שניות.

```text
.venv/bin/python -m scripts.validation_evidence repository-fixture --output output/phase15-audit-bb65d1b/suites/repository-fixture.json
```

### EV-S03

מראה מקום: `execution/development_lock.py:142 resolve`, `execution/development_cache.py:204 DevelopmentCache`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — בדיקות lock, הפרדת מטמון והפעלה מקובעת עוברות.

**בפועל** — 22/22 עברו; אין כאן הורדה אמיתית, בנייה מבודדת או הוכחת איכות מודל.

קוד יציאה 0. זמן 2.077 שניות.

```text
.venv/bin/python -m unittest -v tests.test_development_lock tests.test_development_cache tests.test_development_environment
```

### EV-S04

[קבלה מסוננת](receipts/managed-application.json). מראה מקום: `orchestration/application.py:32 ApplicationEngineer`, `execution/app_runtime.py:156 AppRuntime`, `backend/engineering.py:45 challenge`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — שירות HTTP, מיגרציה, יצוא, אישור והפעלה מחדש במצב פרטי עוברים.

**בפועל** — 44/44 עברו ללא דילוגים. נבדקו HTTP, תהליכי worker, הרשאות ו־SQLite אמיתיים; עיצוב המודל בתרחישי הבקר מתוסרט.

קוד יציאה 0. זמן 21.357 שניות.

```text
.venv/bin/python -m scripts.validation_evidence managed-application --output output/phase15-audit-bb65d1b/suites/managed-application.json
```

### EV-S05

[קבלה מסוננת](receipts/repository-model.json). מראה מקום: `backend/conversations.py:60 send_message`, `orchestration/repository_agent.py:216 check_receipt`.

**סוג התצפית** — בדיקת קדם בלבד, אפס תשובות מודל אמיתי. **ציפייה** — מודל מקומי מזוהה פותר רגרסיה והבודק העצמאי מאמת ב־OCI.

**בפועל** — BLOCKED; אין מודל מזוהה ואין מנוע אוכף/תמונה זמינה. לא נרשם תרחיש ביצוע.

קוד יציאה 2. זמן 1.63 שניות.

```text
.venv/bin/python -m scripts.accept_repository_model --image sha256:4af0f8677aa3ef2d94a88645aae7beff70ea607ebb82a00a016087f21d3b5115 --run-local-model --output output/phase15-audit-bb65d1b/suites/repository-model.json
```

### EV-S06

[קבלה מסוננת](receipts/website-model.json). מראה מקום: `backend/conversations.py:60 send_message`, `orchestration/repository_agent.py:216 check_receipt`.

**סוג התצפית** — בדיקת קדם בלבד, אפס תשובות מודל אמיתי. **ציפייה** — שני ניסיונות עצמאיים מוסרים אתר ממטרה טבעית עם מודל מזוהה.

**בפועל** — BLOCKED; שני ניסיונות הוגדרו ואפס הוגשו. מזהה המודל והמנוע האוכף לא היו זמינים.

קוד יציאה 2. זמן 1.481 שניות.

```text
.venv/bin/python -m scripts.accept_website --image sha256:4af0f8677aa3ef2d94a88645aae7beff70ea607ebb82a00a016087f21d3b5115 --run-local-model --attempts 2 --output output/phase15-audit-bb65d1b/suites/website-model.json
```

### EV-S07

[קבלה מסוננת](receipts/crm-model.json). מראה מקום: `orchestration/application.py:32 ApplicationEngineer`, `execution/app_runtime.py:156 AppRuntime`.

**סוג התצפית** — בדיקת קדם בלבד, אפס תשובות מודל אמיתי. **ציפייה** — יצירה ועדכון CRM באמצעות מודל מזוהה עם אימות נתונים עצמאי.

**בפועל** — BLOCKED; local_only_model_identity_unconfirmed. אפס ניסיונות הוגשו.

קוד יציאה 2. זמן 1.506 שניות.

```text
.venv/bin/python -m scripts.accept_managed_crm --run-local-model --attempts 2 --cli /tmp/relay-browser-locked.OZfynqNy/node_modules/.bin/playwright-cli --output output/phase15-audit-bb65d1b/suites/crm-model.json
```

### EV-S08

[קבלה מסוננת](receipts/development-runtime.json). מראה מקום: `execution/development_lock.py:142 resolve`, `execution/development_cache.py:204 DevelopmentCache`.

**סוג התצפית** — בדיקת קדם בלבד, ללא הרצת קוד פרויקט ב־OCI. **ציפייה** — שני סבבי התקנה ובנייה זהים מול אותו lock ותמונת ריצה.

**בפועל** — BLOCKED; required_oci_isolation_or_cgroups_unavailable ו־explicit_wheel_download_opt_in_required. בוצעו אפס סבבים.

קוד יציאה 2. זמן 1.666 שניות.

```text
.venv/bin/python -m scripts.accept_development runtime --image sha256:4af0f8677aa3ef2d94a88645aae7beff70ea607ebb82a00a016087f21d3b5115 --output output/phase15-audit-bb65d1b/suites/development-runtime.json
```

### EV-S09

[קבלה מסוננת](receipts/independent-detail.json). מראה מקום: `orchestration/delivery_intent.py:24 delivery_mode`, `orchestration/repository_agent.py:247 RepositoryAgent.run`, `backend/conversations.py:60 send_message`.

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — בדיקות חשבון אמיתיות נכשלות לפני התיקון ועוברות אחריו; אימוץ המשך ונסיגה שומרים בתים; פעולת סכימה לא נתמכת נדחית.

**בפועל** — CPython אמיתי: קודי יציאה 1,1,0,0 ושתי בדיקות בכל מצב. כשלי בדיקות 2,1,0,0. שתי נסיגות מקור החזירו בדיוק את צילום המקור. ביישום, rollback נדחה והצעה להסרת שדה נדחתה. המודל תוסרט. רק ארבעה צילומים סינתטיים שאושרו מראש הותרו לפקודה.

קוד יציאה 0. זמן 1.207 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/suites/independent_probe.py
```

### EV-S10

[קבלה מסוננת](receipts/build-scope.json). מראה מקום: `backend/conversations.py:60 send_message`, `orchestration/repository_agent.py:216 check_receipt`.

**סוג התצפית** — סקירת קוד. **ציפייה** — אימות סטטי של החוזה בין שער האתר הוותיק לעדכני ורשימת פעולות היישום.

**בפועל** — השער העדכני מקבע index.html, styles.css ו־app.js ומבקש במפורש להימנע מסקריפט build. השער הוותיק בודק npm run build וקובץ פלט. application.rollback אינו ברשימת הפעולות של ה־API.

קוד יציאה 0. זמן 0.03 שניות.

```text
.venv/bin/python output/phase15-audit-bb65d1b/suites/inspect_build_scope.py
```

### EV-STATIC

[קבלה מסוננת](receipts/references.json).

**סוג התצפית** — סקירת קוד. **ציפייה** — זיהוי מועמדים ללא קורא טקסטואלי בקבצים המנוהלים בגרסה הנבדקת.

**בפועל** — ["agents/__init__.py:139 list_agents", "lab/workspace.py:268 evaluate_retrieval"]

קוד יציאה 0. זמן 0.275 שניות.

```text
timeout 20 .venv/bin/python output/phase15-audit-bb65d1b/root/reference_scan.py
```

### EV-SURFACE

[קבלה מסוננת](receipts/surface.json).

**סוג התצפית** — אינטגרציה מבוקרת. **ציפייה** — לסכמת API נדרש זיהוי. מסלול ברירת המחדל מסמן Mock, ללא broker בניית אתר נדחית. זיהוי מודולי JS וגופי פונקציות ריקים..

**בפועל** — {"seconds": 0.464, "registered_api_paths": 78, "registered_operations": 89, "module_count": 24, "transitive_modules": 24, "unreached_js": [], "empty_function_bodies": ["execution/app_server.py:224 handle_error", "execution/app_server.py:231 log_message", "execution/delivery.py:126 log_message", "integrations/sdk.py:159 invoke"], "anonymous_schema_http": 401, "session_provider": "mock", "default_direct_status": "completed", "default_direct_model_marked_simulated": true, "without_broker": {"engineering": false, "application": false, "repository": false}, "website_goal_without_broker_http": 503}

קוד יציאה 0. זמן 0.464 שניות.

```text
PYTHONPATH=. timeout 30 .venv/bin/python output/phase15-audit-bb65d1b/root/surface.py
```

### EV-UNIT

[קבלה מסוננת](receipts/unit.json). מראה מקום: `scripts/test_offline.py:97 discover_lanes`, `scripts/validation_evidence.py:198 model_counts`.

**סוג התצפית** — יחידה דטרמיניסטית. **ציפייה** — כל הבדיקות עוברות ללא דילוגים.

**בפועל** — {"run": 82, "skipped": 0, "errors": 0, "failures": 0}

קוד יציאה 0. זמן 0.975 שניות.

```text
.venv/bin/python -m scripts.validation_evidence unit --output output/phase15-audit-bb65d1b/unit.json
```

## התערבויות וניקוי

הסוקר הכניס נתונים סינתטיים, נתן אישורים חד־פעמיים בסביבות הניסוי, יזם עצירת תהליך, ואת שיטת הבדיקה קבע מחוץ ל־workspace של Relay. בבדיקת תיקון CPython נבדקו רק תמונות מקור סינתטיות מוכרות מראש. תגובות העריכה הגיעו מספק מתוסרט. ב־EV-E-CLAIMS הסוקר סיפק בכוונה תשובה מודלית סינתטית סותרת. ההתקנה בוצעה בתיקייה מבודדת. תהליכי הבדיקה, האפליקציות, פרויקט Compose והמתזמנים הזמניים נסגרו. תצפיות מקור ותנאי סף ללא הרצה מסומנות בנפרד. לא נשמרו בסיסי הנתונים, מפתחות או תשובות פרטיות בתיקיית הדוח.

ניקוי סופי: ה־ledger הפרטי של ניסוי model-study הוסר רק לאחר תפיסת מנעול המופע שלו. בסיום לא נמצאו מכולות או volumes בתחילית של פרויקט Compose הנבדק ולא תהליכי Uvicorn מזוהים של הביקורת. לא הופסקו תהליכים אחרים. [מניפסט SHA-256](manifest.json) · [בוחן הניקוד](verify_scorecard.py)
