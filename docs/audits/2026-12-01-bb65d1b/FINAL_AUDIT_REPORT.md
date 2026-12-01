# ביקורת הקבלה של Relay · שלב 15

**פסק דין.** Relay מתאימה לניסוי פרטי בפיקוח ולעבודה לא־קריטית שבה אדם בודק את התוצר. היא הוכיחה רציפות עבודה ושליטה בתהליכים תחת עומס מוגבל. מחזור פיתוח עצמאי הכולל מודל אמיתי, הרצת קוד מבודדת ואישור תוצר לא הודגם. אין אישור לנתוני לקוחות או לשינוי ייצור.

ב־56 קריטריונים שנקבעו מראש נרשמו **38 PASS, ‏1 FAIL ו־17 BLOCKED**. ציון הקבלה בתחום שנבדק **9.79/10**, כיסוי הראיות **66.43%**, והמוכנות המוכחת **65.03/100**. הכשל היה תמיכה בטענה ממקור מחקר. בבדיקה משלימה התגלה גם פגם במעריך קבלות המודל. הוא נשמר כממצא נפרד; הקריטריון הצר שנקבע מראש לבדיקת תוצאה חסרה, תובלה מדומה וזהות שגויה עבר. לא נוספה בדיעבד נקודת כשל או הצלחה לנוסחה. [כרטיס קבלה](CAPABILITY_SCORECARD.md) · [הממצאים](FINDINGS_AND_NEXT_STEPS.md)

## זיהוי הריצה וההשוואה

| פריט | תצפית |
|---|---|
| תאריך, מאגר וסביבה | 1 בדצמבר 2026, RABEN-raz-ben/agents-system. הפקודות, הבניות והבדיקות בוצעו רק ב־Codex Cloud. |
| מקור שנבדק | `bb65d1bcbf06a3899ec8a99f1a86d236e667f985`, עץ `2144940021d0baafafc8546ee48f450ea8f4d131`. ‏main המקומי והמרוחק היו זהים, הגרסה נקייה. ענף הביקורת המקומי הוא `phase-15-system-audit`. |
| שינויים מחוץ לקומיט | מראש לא היו עריכות מנוהלות או קבצים חדשים לא מוחרגים. הבוחנים והקבלות נכתבו בנפרד תחת output המוחרג. הם מזוהים בגיבובים במניפסט המצורף. קוד המוצר ובדיקות המוצר זהים לרוויזיה לעיל. |
| כלי עבודה | Debian 13, ‏Linux x86_64, ‏Python 3.12.14, ‏Chromium 156.0.8078.79, ‏Playwright CLI 0.1.25, ‏Docker 29.9.2 ו־Compose 2.40.3. Docker הצליח להריץ אפליקציה מהימנה מוכנה; מנוע הביצוע סירב להריץ קוד פרויקט. |
| ספקים והרשאות | ברירת המחדל Mock. נבדקו תעבורת loopback ותשובות מתוסרטות. זהות מודל מקומי מותקן לא אומתה; לא היה יעד inference חיצוני מאושר. לא התקבלו הרשאות כתיבה לשירותים חיים. נעשה ניסיון קריאה משני מקורות ציבוריים וממטא־נתוני CI. |
| בסיס קודם | הרוויזיה שנבחנה בשלב 14 היא `38c079e79d49391978bbee82ef946d15ce5e23c5`. בינה ובין הרוויזיה הנוכחית השתנו תיעוד וקבלות בלבד. שוב עברו אותן רצועות — 82 בדיקות יחידה ו־476 אינטגרציה, אפס דילוגים — ו־11 מסעות Chromium. הביקורת הוסיפה מבחני הפרכה עצמאיים. אין ראיה לשינוי איכות מודל או ביצועי חומרה. |
| CI | קיום workflow ל־push ול־PR אומת בקוד. מחבר GitHub לא החזיר ריצת PR או סטטוס משולב עבור ה־SHA. פנייה לכלל ריצות Actions דרך HTTPS נחסמה; הודעת הקומיט כוללת [skip ci]. אין קבלת CI שבאמצעותה ניתן לייחס הצלחה לגרסה. |

[זיהוי הגרסה](EVIDENCE_INDEX.md#ev-ref) · [הקבלות ההיסטוריות](../../validation/phase14) · [מטא־נתוני CI](EVIDENCE_INDEX.md#ev-ci) · [פרוטוקול ותקציבים](protocol.txt)

## איך בקשה מגיעה לתוצאה

```mermaid
flowchart TD
  UI["Workspace בעברית או באנגלית"] --> API["FastAPI, זיהוי תפקיד ותחום פרויקט"]
  API --> RUN["שיחה או משימה, תכנית, קיבולת ותקציב"]
  RUN <--> DB["SQLite: שיחות, אירועים, שלבים, זיכרון והחלטות"]
  RUN --> GW["Gateway: מודל מקומי או Mock לפי תצורה"]
  RUN --> TOOLS["כלים רשומים, skills ומדיניות"]
  RUN --> BROKER["Broker מוגבל בשקע Unix"]
  BROKER --> APP["יישום מנוהל, שירות HTTP פרטי ו־SQLite"]
  BROKER --> OCI["OCI לקוד פרויקט, רק לאחר בדיקת המנוע"]
  BROKER --> ART["מקור, diff, תצוגה וחבילה"]
  TOOLS --> EXT["פרופיל אינטגרציה ואישור פעולה"]
  EXT --> NET["MCP, HTTPS או GitHub בהתאם למענק"]
  ADMIN["בעלים או מנהל"] --> EXT
  ADMIN --> ADOPT["אימוץ מועמד לפי רוויזיה"]
  ADOPT --> BROKER
  DB --> SCHED["מתזמן מאושר עם מניעת כפילות"]
  SCHED --> RUN
  SCHED --> OUT["בקשת מעבדה ב־outbox מוגדר"]
  OUT --> LAB["עובד נפרד, הערכה פרטית ו־staging"]
  LAB --> REVIEW["הצעה לאישור אדם"]
```

החצים מציינים קריאות ומעברי מצב הקיימים בקוד. הפעלת הענפים תלויה בפרופיל ובאישור. כאשר broker אינו מוגדר, דגלי הנדסה, יישום ומאגר כבויים ובקשת אתר מפורשת קיבלה HTTP 503. במצב Mock הודעת שיחה הושלמה והפלט סומן simulated. שערי OCI, מודל אמיתי ושירותי צד שלישי אינם מקבלים מעמד של הצלחה מתרשים זה. הזרימה המתוכננת להסמכה היא ריצת מודל על קוד, אימות עצמאי במנוע אוכף ואימוץ אנושי על השרת המיועד. אין חץ המשחרר שיפור מעבדה לייצור באופן עצמאי. [בדיקת נקודות הכניסה](EVIDENCE_INDEX.md#ev-surface)

## מפת הרכיבים מתוך הקוד

בכל שורה מפורטים המפעיל, מסלול הקלט והפלט, התלות, הסמכות וגבול הבדיקה. מפתח השורות מצביע לתחילת הטיפול או לבקרת המפתח ברוויזיה הנבדקת. הספים, רמת הראיה והתוצאה לכל יכולת מפורטים בכרטיס הקבלה.

### 01 · שיחה וממשק דו־לשוני

מפעיל או מנהל מזדהה במפתח תפקיד, בוחר פרויקט, ממלא מטרה ובוחר מצב ביצוע. הדפדפן פותח שיחה ושולח אליה הודעה דרך ה־API. התוצאה כוללת מזהה ריצה, תוכנית, התקדמות ותשובה שנשמרה ב־SQLite. השפה וכיוון המסך משתנים לפי בחירת המשתמש. צופה רואה תפעול לקריאה בלבד ואינו מקבל טופס מטרה. נבדקו דפדפן אמיתי ושירות מקומי; המודל בתרחיש מדומה.

**מימוש** — [frontend/app.js:139](../../../frontend/app.js#L139) `login` · [frontend/app.js:241](../../../frontend/app.js#L241) `render` · [frontend/workspace-goal.js:42](../../../frontend/workspace-goal.js#L42) `goalComposer` · [frontend/conversations.js:50](../../../frontend/conversations.js#L50) `conversationsPage` · [backend/conversations.py:60](../../../backend/conversations.py#L60) `send_message` · [security/ingress.py:123](../../../security/ingress.py#L123) `writer`

**ראיות וגבול** — שני גדלי מסך ומסעות מוגדרים. [EV-B01](EVIDENCE_INDEX.md#ev-b01)

### 02 · פרויקטים ושיחות מתמשכות

מפעיל או מנהל פותח שיחה תחת מזהה פרויקט. השליחה שומרת הודעה והרצה, ה־API קורא את השרשור והאירועים תחת צמד מזהי פרויקט ושיחה. טיוטות הטופס נשמרות בזיכרון הלשונית לפי פרויקט; הגבלות writer חוסמות צופה. נבדקה הפרדה בין זיהויי פרויקטים באותה התקנה. המימוש אינו מספק חשבונות משתמשים או ACL נפרד לכל פרויקט, וטיוטה שטרם נשלחה אינה מובטחת לאחר סגירת הלשונית.

**מימוש** — [frontend/app.js:234](../../../frontend/app.js#L234) `chooseProject` · [frontend/workspace-goal.js:42](../../../frontend/workspace-goal.js#L42) `goalComposer` · [backend/conversations.py:53](../../../backend/conversations.py#L53) `conversation` · [backend/conversations.py:96](../../../backend/conversations.py#L96) `stream` · [memory/conversations.py:191](../../../memory/conversations.py#L191) `conversation` · [memory/conversations.py:265](../../../memory/conversations.py#L265) `create_run`

**ראיות וגבול** — תחום הפרויקט במופע של בעלים אחד. [EV-B03](EVIDENCE_INDEX.md#ev-b03) · [EV-B07](EVIDENCE_INDEX.md#ev-b07) · [EV-B01](EVIDENCE_INDEX.md#ev-b01)

### 03 · תכנון, סוכנים ותזמור

המפעיל שולח מטרה ומצב; מתכנן Relay וספריית הסוכנים קובעים תפקידים, גרף ותלויות תחת מגבלות משאבים. לולאת הריצה מעבירה פלט קודם לצמתים התלויים, שומרת checkpoints ומפיקה תשובת מנהל. מפעיל רשאי לבטל או לחדש ריצה באותו פרויקט. כיבוי תהליך נבדק מול שרת HTTP ממשי וספק מדומה. שער האיכות מחייב מודל מקומי מזוהה.

**מימוש** — [agents/__init__.py:131](../../../agents/__init__.py#L131) `AgentRegistry.ranked` · [orchestration/goals.py:90](../../../orchestration/goals.py#L90) `planning_preferences` · [orchestration/goals.py:191](../../../orchestration/goals.py#L191) `build_plan` · [backend/conversation_runs.py:157](../../../backend/conversation_runs.py#L157) `submit` · [backend/conversation_runs.py:205](../../../backend/conversation_runs.py#L205) `resume` · [backend/conversation_runs.py:386](../../../backend/conversation_runs.py#L386) `_execute_node` · [memory/conversations.py:346](../../../memory/conversations.py#L346) `checkpoint` · [memory/conversations.py:439](../../../memory/conversations.py#L439) `recover`

**ראיות וגבול** — אין תשובות מודל לקוהורטה. [EV-B04](EVIDENCE_INDEX.md#ev-b04) · [EV-B07](EVIDENCE_INDEX.md#ev-b07) · [EV-B01](EVIDENCE_INDEX.md#ev-b01) · [EV-MODEL](EVIDENCE_INDEX.md#ev-model) · [EV-B05](EVIDENCE_INDEX.md#ev-b05)

### 04 · ספקי מודל וניהול הקשר

בקשת שיחה נכנסת דרך ה־API עם פרויקט, היסטוריית הודעות, יכולת נדרשת ותקציב. הבקר מכין תכנית, בוחר מסלול מקומי זמין מהקטלוג שסיפק המפעיל ומקבל טקסט ומוני שימוש. החיוב נשמר גם בניסיון שסופו לא ודאי. מסלול חיצוני בבקשת תזמור דורש אישור נפרד. SQLite שומר קטעים עד סמן הודעה; התמצות מסנן עד 160 הודעות קודמות ומשאיר עד שמונה קטעים. ניתוח איכות של ניתוב מותנה הוא כלי מעבדה נפרד עם קלט ציבורי, שתי חזרות נראות, השוואת בסיס ומועמד, זיהוי מודלים ב־loopback ותקציב אפס דולר.

**מימוש** — [models/gateway.py:97](../../../models/gateway.py#L97) `Gateway._adaptive_routes` · [models/gateway.py:128](../../../models/gateway.py#L128) `Gateway._generate_adaptive` · [models/budget.py:39](../../../models/budget.py#L39) `RunBudget` · [memory/continuity.py:15](../../../memory/continuity.py#L15) `compact` · [backend/conversation_runs.py:341](../../../backend/conversation_runs.py#L341) `insertion of compacted excerpts` · [orchestration/adaptive.py:48](../../../orchestration/adaptive.py#L48) `_context` · [lab/model_study.py:44](../../../lab/model_study.py#L44) `run_model_study` · [lab/evaluation.py:448](../../../lab/evaluation.py#L448) `evaluate_models`

**ראיות וגבול** — אין שני מודלים מזוהים. [EV-L-ROUTE](EVIDENCE_INDEX.md#ev-l-route) · [EV-L-ROUTEGRADE](EVIDENCE_INDEX.md#ev-l-routegrade) · [EV-L-SCOPE](EVIDENCE_INDEX.md#ev-l-scope) · [EV-L-CONTEXT](EVIDENCE_INDEX.md#ev-l-context) · [EV-L-STUDY](EVIDENCE_INDEX.md#ev-l-study)

### 05 · חקירת ריפו ועריכה

בקשת תיקון בשיחה או מצב repository מפעילה בקר בפרויקט. מזהה בסיס, רשימת קבצים והרשאת עריכה קובעים את ההקשר. דרך שקע Unix הבקר מקבל סמלים, תלות מקומית, תקציר מניפסט, מקטעי מקור ו־diff. רק מודולי Python כשירים ניתנים לשינוי. החיפוש מוגבל ל־160 תווים, קריאות מקור ל־4,000 תווים בכל מקטע ומערך השינויים ל־24 רשומות. כתיבה לעותק הפעיל דורשת אימוץ נפרד.

**מימוש** — [orchestration/delivery_intent.py:24](../../../orchestration/delivery_intent.py#L24) `delivery_mode` · [orchestration/repository_agent.py:247](../../../orchestration/repository_agent.py#L247) `RepositoryAgent.run` · [execution/repository_checks.py:57](../../../execution/repository_checks.py#L57) `dependency_summary` · [execution/repository_checks.py:104](../../../execution/repository_checks.py#L104) `explore` · [execution/repository_edits.py:282](../../../execution/repository_edits.py#L282) `prepare_repository_edits`

**ראיות וגבול** — חיפוש ועריכה בפרופילים נתמכים. [EV-S01](EVIDENCE_INDEX.md#ev-s01) · [EV-S02](EVIDENCE_INDEX.md#ev-s02) · [EV-S09](EVIDENCE_INDEX.md#ev-s09)

### 06 · לולאת פיתוח ותיקון

מסירת אתר או תיקון בממשק השיחה בוחרים בקר engineering או repository. ההצעות נשלחות ל־broker לאימות נפרד, תקלות חוזרות לבקר, ושינוי מאומת מוצג למפעיל. אימוץ קוד דורש מנהל. בנתיב האתר מתקבלים ZIP ותצוגה זמנית מכתובת נפרדת. לשערי האיכות דרושים מודל לולאה מקומית מזוהה ותמונת OCI מזוהה עם מכסות נאכפות. בשער האתר מוגדרים 56,000 טוקנים, 280 שניות לריצה ועד שני ניסיונות.

**מימוש** — [backend/conversations.py:60](../../../backend/conversations.py#L60) `send_message` · [orchestration/repository_agent.py:216](../../../orchestration/repository_agent.py#L216) `check_receipt` · [orchestration/repository_agent.py:247](../../../orchestration/repository_agent.py#L247) `RepositoryAgent.run` · [scripts/accept_repository_model.py:165](../../../scripts/accept_repository_model.py#L165) `observed_original_failure` · [scripts/accept_website.py:163](../../../scripts/accept_website.py#L163) `grade_export` · [scripts/accept_engineering.py:74](../../../scripts/accept_engineering.py#L74) `run`

**ראיות וגבול** — תיקון ואתר אוטונומיים חסומים. [EV-S02](EVIDENCE_INDEX.md#ev-s02) · [EV-S09](EVIDENCE_INDEX.md#ev-s09) · [EV-S05](EVIDENCE_INDEX.md#ev-s05) · [EV-S06](EVIDENCE_INDEX.md#ev-s06) · [EV-S10](EVIDENCE_INDEX.md#ev-s10)

### 07 · Broker ובידוד

ה־broker מתווך בין בקר Relay לסביבת הביצוע. לקוח מקומי שולח מעטפת JSON עם פרויקט, פעולה וארגומנטים לשקע Unix פרטי ומקבל תוצאה או שגיאה מובנית. אימות התבנית, רשימת פעולות הפרופיל, נתיב שקע בבעלות חשבון השירות ומנעולי הפרויקט מצמצמים את הסמכות. הגבולות הם שתי פעולות במקביל, עד שמונה חיבורים, ארבע שניות לקליטת בקשה ו־480,000 בתים למסגרת. פרופיל היישומים מפעיל שרת מהימן לנתונים בלבד. תוכנה מהפרויקט תלויה בתמונת OCI בלתי משתנה ובמנוע עם אכיפת בידוד מתאימה.

**מימוש** — [execution/client.py:10](../../../execution/client.py#L10) `BrokerClient` · [execution/protocol.py:11](../../../execution/protocol.py#L11) `FRAME_LIMIT` · [execution/broker.py:104](../../../execution/broker.py#L104) `Broker.dispatch` · [execution/broker.py:351](../../../execution/broker.py#L351) `UnixBroker` · [execution/broker.py:445](../../../execution/broker.py#L445) `_serve` · [execution/sandbox.py:395](../../../execution/sandbox.py#L395) `ContainerSandbox._preflight` · [execution/sandbox.py:455](../../../execution/sandbox.py#L455) `ContainerSandbox._container_args` · [execution/sandbox.py:502](../../../execution/sandbox.py#L502) `ContainerSandbox._require_container`

**ראיות וגבול** — מנוע הענן ללא אכיפת cgroups הנדרשת. [EV-CUNIX](EVIDENCE_INDEX.md#ev-cunix) · [EV-OCI](EVIDENCE_INDEX.md#ev-oci)

### 08 · תלויות וסביבות בנייה

קריאת environment.inspect בוחרת פרופיל לפי קבצים; פענוח requirements.txt/requirements.lock משייך wheel מקטלוג מבוקר. מנהל מאשר environment.acquire עבור פרויקט וחתימת lock מדויקים. מטמון נפרד לפי פרויקט מאמת אורך ו־SHA. פעולות build/test/lint/serve משתמשות בפקודות קבועות. כל wheel עד 1 MiB, המטמון עד 16 MiB ועד 64 אישורים. הורדת wheel וריצה במנוע אוכף היו תנאים נפרדים.

**מימוש** — [execution/development_lock.py:142](../../../execution/development_lock.py#L142) `resolve` · [execution/development_cache.py:204](../../../execution/development_cache.py#L204) `DevelopmentCache` · [execution/development_cache.py:240](../../../execution/development_cache.py#L240) `acquire` · [execution/development.py:41](../../../execution/development.py#L41) `inspect` · [execution/development.py:184](../../../execution/development.py#L184) `dispatch` · [scripts/accept_development.py:358](../../../scripts/accept_development.py#L358) `measure`

**ראיות וגבול** — התקנה ובנייה ב־OCI חסומות. [EV-S03](EVIDENCE_INDEX.md#ev-s03) · [EV-S08](EVIDENCE_INDEX.md#ev-s08)

### 09 · יישומים, API ומסד נתונים

בקשת יישום בשיחה מפעילה ApplicationEngineer. התוצר הוא תיאור נתונים ובדיקות מוצהרות. ה־broker בוחן migration על עותק; מנהל מאשר אימוץ ופתיחת worker פרטי. שירות HTTP מעניק סשן לפי תפקיד ובודק מקור ו־CSRF לפני פעולות כתיבה למסד SQLite. ממשקי הרשומות, החיפוש והסינון מחזירים נתונים של מופע מוגדר. עד שישה workers חיים, שמונה מועמדים לפרויקט ושעה לתוקף מועמד.

**מימוש** — [orchestration/application.py:32](../../../orchestration/application.py#L32) `ApplicationEngineer` · [execution/app_runtime.py:156](../../../execution/app_runtime.py#L156) `AppRuntime` · [execution/app_runtime.py:212](../../../execution/app_runtime.py#L212) `dispatch` · [execution/app_schema.py:278](../../../execution/app_schema.py#L278) `migrate` · [execution/app_schema.py:324](../../../execution/app_schema.py#L324) `AppStore` · [execution/app_server.py:388](../../../execution/app_server.py#L388) `Request.dispatch`

**ראיות וגבול** — אין שני סבבי CRM ממודל אמיתי. [EV-S04](EVIDENCE_INDEX.md#ev-s04) · [EV-S09](EVIDENCE_INDEX.md#ev-s09) · [EV-S07](EVIDENCE_INDEX.md#ev-s07)

### 10 · דפדפן, תצוגה וחבילות

מסלול הנדסת תוכנה מפרסם תמונת מקור ב־DeliveryService מקומי. מקבל קישור זמני ופרטי מוריד ZIP או פותח תצוגה בתוך iframe מוגבל. במסלול חבילות יישום, מפעיל מורשה מייצא ארכיון, מתקין קבצים מהימנים בתיקייה חדשה ומפעיל שרת loopback עם סיסמאות מקומיות. אתר הבדיקה והוראות המודל הגיעו מ־fixture של Codex; רכיב התצוגה, שירות ההורדות והדפדפן היו אמיתיים. לא נבחנה פריסה ציבורית.

**מימוש** — [execution/delivery.py:72](../../../execution/delivery.py#L72) `_zip` · [execution/delivery.py:182](../../../execution/delivery.py#L182) `DeliveryService.publish` · [execution/app_package.py:93](../../../execution/app_package.py#L93) `build_release` · [execution/app_launcher.py:163](../../../execution/app_launcher.py#L163) `main` · [scripts/accept_website.py:102](../../../scripts/accept_website.py#L102) `fetch_delivery` · [tests/browser/website_fixture.cjs:6](../../../tests/browser/website_fixture.cjs#L6) `main`

**ראיות וגבול** — הוכחת תצוגה עם מחולל מתוסרט. [EV-B02](EVIDENCE_INDEX.md#ev-b02) · [EV-B06](EVIDENCE_INDEX.md#ev-b06)

### 11 · אישורים, אימוץ ונסיגה

המפעיל מבקש סקירת מועמד וה־API משייך challenge לפרויקט, לפעולה, לבסיס ולרוויזיה; אישור חד־פעמי בידי מנהל. אימוץ קוד בודק שוב מקור ותלויות ומנהל יומן מעבר. משימת המשך קוראת את הרוויזיה שאומצה, ו־repository.rollback משחזר את המקור רק אם מצב העבודה עדיין מתאים. יישומי נתונים תומכים במיגרציה מוסיפה ובהחזרה אטומית בעת כשל. אין פעולת broker להחזרת סכימת יישום שכבר הותקנה בהצלחה.

**מימוש** — [backend/engineering.py:45](../../../backend/engineering.py#L45) `challenge` · [backend/engineering.py:76](../../../backend/engineering.py#L76) `prepare_approval` · [execution/repository_checks.py:324](../../../execution/repository_checks.py#L324) `dispatch_repository` · [execution/repository_adoption.py:149](../../../execution/repository_adoption.py#L149) `_adopt` · [execution/repository_adoption.py:170](../../../execution/repository_adoption.py#L170) `_rollback` · [execution/app_runtime.py:212](../../../execution/app_runtime.py#L212) `dispatch`

**ראיות וגבול** — נסיגת המקור הוכחה; אין downgrade דרך API יישומי. [EV-S01](EVIDENCE_INDEX.md#ev-s01) · [EV-S02](EVIDENCE_INDEX.md#ev-s02) · [EV-S04](EVIDENCE_INDEX.md#ev-s04) · [EV-S09](EVIDENCE_INDEX.md#ev-s09)

### 12 · זיכרון, מסמכים ואחזור

מפעיל שומר הודעה אחת בפרויקט בעזרת POST /api/projects/{project}/memory/from-conversation. הקלט קושר מזהה שיחה והודעה לגיבוב התוכן, לכותרת, לסיווג ולבחירה אם להתיר אחזור לשיחות עתידיות. SQLite שומר את גרסת המקור והסכמת המשתמש. GET /api/projects/{project}/memory?q=… מחזיר תוצאות מדורגות באותו פרויקט. המילון הדו־לשוני זמין בלי ספק מודל. יבוא מסמכים דרך /memory/ingest מוגבל ל־192 KiB. חילוץ PDF ו־DOCX דורש broker, תמונת parser מזוהה ומנוע מבודד בעל מגבלות אכיפות.

**מימוש** — [backend/project_memory.py:85](../../../backend/project_memory.py#L85) `overview` · [backend/project_memory.py:139](../../../backend/project_memory.py#L139) `ingest` · [backend/project_memory.py:167](../../../backend/project_memory.py#L167) `from_conversation` · [memory/knowledge.py:237](../../../memory/knowledge.py#L237) `Knowledge.from_conversation` · [memory/service.py:40](../../../memory/service.py#L40) `MemoryService.evidence` · [memory/bilingual.py:212](../../../memory/bilingual.py#L212) `score` · [execution/knowledge.py:33](../../../execution/knowledge.py#L33) `parse_isolated`

**ראיות וגבול** — parser לקבצים בינריים חסום. [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) · [EV-E-LANG](EVIDENCE_INDEX.md#ev-e-lang) · [EV-OCI](EVIDENCE_INDEX.md#ev-oci)

### 13 · Skills ו־MCP

מנהל יוצר, מאמת, בודק ומפעיל גרסת skill. מפעיל מגלה אותה לפי כוונה ומריץ עם קלט מטיפוס מאושר ב־/api/projects/{project}/skills. המרשם בודק גרסה, תחום והרשאות ומחזיר תוצאות צעדים וקבלה. הפעלת MCP מתחילה בפרופיל פרויקט כבוי. מנהל מאשר יעד, גרסת פרוטוקול, סכמות וכלים. Relay מקים session ומעביר רק ארגומנטים ותוצאות שעברו בדיקה. מכסת גילוי 32 כלים וזמן בקשה עד 12 שניות. שימוש חי מחייב יעד HTTPS מורשה והרשאות ספציפיות.

**מימוש** — [backend/skills.py:79](../../../backend/skills.py#L79) `run` · [tools/skills.py:216](../../../tools/skills.py#L216) `SkillRegistry.discover` · [tools/skills.py:352](../../../tools/skills.py#L352) `SkillRegistry.run` · [integrations/mcp.py:354](../../../integrations/mcp.py#L354) `MCPClient.discover` · [integrations/mcp.py:384](../../../integrations/mcp.py#L384) `MCPClient.call` · [integrations/mcp.py:485](../../../integrations/mcp.py#L485) `MCPAdapter.invoke` · [backend/integrations.py:71](../../../backend/integrations.py#L71) `list_integrations`

**ראיות וגבול** — אין שרת MCP ניסויי מורשה. [EV-E-SKILL](EVIDENCE_INDEX.md#ev-e-skill) · [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) · [EV-E-MCP](EVIDENCE_INDEX.md#ev-e-mcp) · [EV-E-LANG](EVIDENCE_INDEX.md#ev-e-lang) · [EV-AUTH](EVIDENCE_INDEX.md#ev-auth)

### 14 · רשת, מחקר ו־GitHub

מפעיל מבקש מחקר דרך POST /api/projects/{project}/integrations/research. מנהל מאשר את היעדים. Relay שולף מקורות דרך PublicHTTP, מדרג מובאות, ושומר דוח בפרויקט. ההרשאה מוגבלת לעד ארבעה מקורות. הפקת טענות בידי מודל מקומי בודקת מזהה מקור ומובאה מילולית. במסלול GitHub נדרשים ארבעה אישורי קריאה מן הרוויזיה הפעילה. /prepare-pull-request יוצר טיוטה מקומית עם נושא, זוג commits ורשימת שינויים. שליחה מחייבת מנהל, הסכמה לסיכון שינוי הענף ובדיקה חוזרת מול הספק. תוצאת שליחה לא ודאית נשמרת לבירור ידני.

**מימוש** — [backend/integrations.py:110](../../../backend/integrations.py#L110) `research` · [integrations/research.py:63](../../../integrations/research.py#L63) `_model_claims` · [integrations/research.py:94](../../../integrations/research.py#L94) `run` · [backend/integrations.py:116](../../../backend/integrations.py#L116) `prepare_pull_request` · [integrations/service.py:112](../../../integrations/service.py#L112) `IntegrationService.prepare_pull_request` · [integrations/state.py:262](../../../integrations/state.py#L262) `IntegrationState.claim` · [integrations/github_api.py:200](../../../integrations/github_api.py#L200) `GitHubProvider.invoke`

**ראיות וגבול** — טענה סותרת נשמרה; מחקר ו־PR חיים חסומים. [EV-E-CLAIMS](EVIDENCE_INDEX.md#ev-e-claims) · [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) · [EV-E-PUBLIC](EVIDENCE_INDEX.md#ev-e-public) · [EV-E-PR](EVIDENCE_INDEX.md#ev-e-pr) · [EV-E-LANG](EVIDENCE_INDEX.md#ev-e-lang) · [EV-AUTH](EVIDENCE_INDEX.md#ev-auth)

### 15 · תזמון ומניעת כפילות

מפעיל מנסח הגדרת זמן או אירוע וצעדים מורשים. /automations/review מחזיר הגדרה וגיבוב אישור, ומנהל מפעיל את המתזמן ואת הלוח. AutomationRunner בודק מועדים, שומר מזהה לכל התרחשות ב־SQLite ומעביר עד שמונה צעדים לתשתית הפעולות. כל קריאה מתוזמנת נבדקת מול ההרשאה הנוכחית. כתיבה חיצונית מחייבת אישור נפרד. מפתח פעולה, receipt מתמשך ומצב לא ודאי מגינים מפני שליחה חוזרת אחרי הפסקה.

**מימוש** — [backend/automations.py:264](../../../backend/automations.py#L264) `review` · [backend/automations.py:272](../../../backend/automations.py#L272) `activate` · [automation/state.py:419](../../../automation/state.py#L419) `AutomationStore.enqueue_due` · [automation/state.py:446](../../../automation/state.py#L446) `AutomationStore.claim` · [automation/state.py:648](../../../automation/state.py#L648) `AutomationStore.recover` · [automation/actions.py:176](../../../automation/actions.py#L176) `AutomationActions.execute` · [automation/runner.py:16](../../../automation/runner.py#L16) `AutomationRunner` · [integrations/service.py:198](../../../integrations/service.py#L198) `IntegrationService._scheduled_read`

**ראיות וגבול** — ההשפעה החיצונית נבדקה בתובלה מדומה. [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) · [EV-E-SCHEDULE](EVIDENCE_INDEX.md#ev-e-schedule) · [EV-E-PR](EVIDENCE_INDEX.md#ev-e-pr)

### 16 · מעבדת שיפור

המפעיל מריץ investigate או מאשר תור שיפור תחום. תוכנת המעבדה משחזרת כשלים, מתאימה פרמטר תכנון או ניתוב על מקרים גלויים ומדרגת בתהליך נפרד מול קוהורטה קפואה ובקרות. הראיות, ההרשאות והיסטוריית staging נשמרות בספריית המעבדה. שינוי מקומי בסביבת staging מחייב אישור חד־פעמי, מוגבל בזמן וקשור לגרסה ולמעבר. חוקר תוכנה אופציונלי משתמש ב־RepositoryAgent, במודל מקומי מזוהה וב־OCI אוכף; המימוש הקיים מוגבל לפונקציית נרמול טקסט ולמבחנים קבועים. מחקר מטא־נתונים דורש מקור מרשימה מאושרת, וההערכה נשארת נפרדת מהתקנה או הפעלת שינוי בייצור.

**מימוש** — [lab/general.py:79](../../../lab/general.py#L79) `run_general` · [lab/config_experiments.py:77](../../../lab/config_experiments.py#L77) `propose` · [lab/config_release.py:167](../../../lab/config_release.py#L167) `_transition` · [lab/config_release.py:193](../../../lab/config_release.py#L193) `review_config_release` · [lab/config_release.py:208](../../../lab/config_release.py#L208) `apply_config_release` · [lab/engineering_candidates.py:128](../../../lab/engineering_candidates.py#L128) `_normalizer` · [lab/engineering_candidates.py:202](../../../lab/engineering_candidates.py#L202) `generate_candidate` · [lab/pipeline.py:88](../../../lab/pipeline.py#L88) `generation provenance` · [lab/maintenance.py:336](../../../lab/maintenance.py#L336) `run_maintenance`

**ראיות וגבול** — patch אוטונומי ממודל לא אומת. [EV-L-CONFIG](EVIDENCE_INDEX.md#ev-l-config) · [EV-L-RELEASE](EVIDENCE_INDEX.md#ev-l-release) · [EV-L-PATCH](EVIDENCE_INDEX.md#ev-l-patch) · [EV-L-SCOPE](EVIDENCE_INDEX.md#ev-l-scope) · [EV-OCI](EVIDENCE_INDEX.md#ev-oci)

### 17 · הרשאות, סודות ורשת

מפתח bearer מזהה אחד משלושה תפקידים של בעלים יחיד. ה־API בודק תפקיד ומקור בקשה. מרשם הכלים ומנגנון האישורים בוחנים פרויקט, פעולה ופרמטרים, וכספת מקומית מחזיקה סודות מחוץ לתוצרי הבדיקה. בתעבורה ציבורית המדיניות בוחנת HTTPS, כל כתובות ה־DNS והחיבור לכתובת מאושרת; גבולות קשיחים הם 65,536 בתים בבקשה, 524,288 בתשובה ו־20 שניות. מידע ממסמכים, מקוד ומ־MCP נצרך כנתונים. הגנת SSH או tailnet, חומת האש והקצאת חשבונות המארח נשארות בסמכות המפעיל.

**מימוש** — [docs/THREAT_MODEL.md:5](../../../docs/THREAT_MODEL.md#L5) `Single-owner trust model` · [security/credentials.py:23](../../../security/credentials.py#L23) `Access.identify` · [security/ingress.py:29](../../../security/ingress.py#L29) `Ingress` · [security/ingress.py:123](../../../security/ingress.py#L123) `writer` · [backend/conversations.py:20](../../../backend/conversations.py#L20) `project router` · [security/integration_vault.py:17](../../../security/integration_vault.py#L17) `Vault` · [integrations/net.py:85](../../../integrations/net.py#L85) `_public_addresses` · [integrations/net.py:113](../../../integrations/net.py#L113) `_PinnedBackend` · [integrations/net.py:159](../../../integrations/net.py#L159) `PublicHTTP` · [tools/registry.py:91](../../../tools/registry.py#L91) `ToolRegistry.dispatch_model` · [tools/registry.py:154](../../../tools/registry.py#L154) `ToolRegistry.decide` · [docs/SERVER_ACCEPTANCE.md:61](../../../docs/SERVER_ACCEPTANCE.md#L61) `two-device deployment check`

**ראיות וגבול** — גבול רשת שרת היעד לא נצפה. [EV-CEGRESS](EVIDENCE_INDEX.md#ev-cegress) · [EV-CSAFE](EVIDENCE_INDEX.md#ev-csafe) · [EV-CROLES](EVIDENCE_INDEX.md#ev-croles) · [EV-CHOST](EVIDENCE_INDEX.md#ev-chost)

### 18 · שמירה, migrations ושחזור

כלי המיגרציה מופעלים בידי בעל הרשאה מקומית כאשר השירותים עצורים. SQLite, סביבת הקבצים, מצב ה־broker ומסדי נתוני היישומים מוזנים לגיבוי פרטי עם גיבוב חיצוני. שחזור בודק שלמות ומפרסם דור חדש בנתיב פנוי. מושבי היישום וסודות החיבור דורשים הנפקה מחדש ותזמון נשאר מושהה. המעבדה משוחזרת בידי בעליה בגיבוי נפרד. דרישות המימוש כוללות מנעולי שירות, נתיבים מופרדים, סביבת Linux עם טבלת נקודות עיגון ושמירה נפרדת של מדיה ומפתחות. זמני היעד ואובדן הנתונים המותר נקבעים לפריסה עצמה.

**מימוש** — [memory/store.py:97](../../../memory/store.py#L97) `check_schema` · [scripts/archive.py:239](../../../scripts/archive.py#L239) `backup` · [scripts/archive.py:248](../../../scripts/archive.py#L248) `restore` · [scripts/system_archive.py:136](../../../scripts/system_archive.py#L136) `_app_databases` · [scripts/system_archive.py:179](../../../scripts/system_archive.py#L179) `_git_refs` · [scripts/system_archive.py:268](../../../scripts/system_archive.py#L268) `backup` · [scripts/system_archive.py:314](../../../scripts/system_archive.py#L314) `restore` · [scripts/lab_archive.py:98](../../../scripts/lab_archive.py#L98) `restore` · [backend/runtime.py:12](../../../backend/runtime.py#L12) `mark_restored_state` · [backend/app.py:111](../../../backend/app.py#L111) `restored scheduler hold` · [scripts/accept_restore.py:202](../../../scripts/accept_restore.py#L202) `migration_and_rollback` · [BACKUP_AND_RECOVERY.md:100](../../../BACKUP_AND_RECOVERY.md#L100) `measured recovery objectives`

**ראיות וגבול** — אין שחזור מהמדיה של שרת היעד. [EV-CMIG](EVIDENCE_INDEX.md#ev-cmig) · [EV-CROLL](EVIDENCE_INDEX.md#ev-croll) · [EV-CREST](EVIDENCE_INDEX.md#ev-crest) · [EV-CHOST](EVIDENCE_INDEX.md#ev-chost)

### 19 · בדיקות, CI וראיות

בקר הרצועות ממפה discovery לרצועת יחידה ואינטגרציה ומריץ רשימת פקודות קבועה. מעטפת הראיות מקבלת פלט ושיוך גרסה, בודקת מקור, ספירה וזהות וכותבת קבלה מקומית מסוננת בתיקייה פרטית. GitHub Actions מקבל אירועי push או PR, עם הרשאת קריאת המאגר וללא סודות ייצור. דרוש רץ CI עם ראיית ספק נפרדת.

**מימוש** — [scripts/test_offline.py:97](../../../scripts/test_offline.py#L97) `discover_lanes` · [scripts/validation_evidence.py:198](../../../scripts/validation_evidence.py#L198) `model_counts` · [scripts/validation_evidence.py:225](../../../scripts/validation_evidence.py#L225) `measure` · [.github/workflows/checks.yml:3](../../../.github/workflows/checks.yml#L3) `on`

**ראיות וגבול** — אין אישור CI ל־SHA; צורת מונה פגומה מתקבלת. [EV-UNIT](EVIDENCE_INDEX.md#ev-unit) · [EV-INTEGRATION](EVIDENCE_INDEX.md#ev-integration) · [EV-CI](EVIDENCE_INDEX.md#ev-ci) · [EV-HINTEGRITY](EVIDENCE_INDEX.md#ev-hintegrity) · [EV-HSHAPES](EVIDENCE_INDEX.md#ev-hshapes)

### 20 · התקנה, תפעול וניטור

scripts/setup מאמת גרסת Python ומתקין מנעילות hash, מייצר שלושה מפתחות פרטיים ומכבד מפתחות קיימים. scripts/start מפעיל תהליך יחיד על loopback. scripts.check_server מחייב מפתח viewer לקריאת readiness. systemd בשרת Ubuntu ייעודי מפעיל Compose דרך בקר המוודא את הפרופיל, מצב השירותים והפורטים. אבחון המנוע דורש גישה ניהולית למנוע המקומי; משתמשי הקצה אינם זקוקים לה.

**מימוש** — [scripts/setup:5](../../../scripts/setup#L5) `בחירת מפרש והתקנה` · [scripts/start:5](../../../scripts/start#L5) `הפעלת Uvicorn` · [scripts/check_server.py:11](../../../scripts/check_server.py#L11) `check` · [backend/app.py:309](../../../backend/app.py#L309) `readiness` · [scripts/server_host.py:96](../../../scripts/server_host.py#L96) `lifecycle` · [infrastructure/host/relay-workbench.service:12](../../../infrastructure/host/relay-workbench.service#L12) `ExecStart`

**ראיות וגבול** — אין אתחול פיזי של שרת היעד. [EV-HINSTALL](EVIDENCE_INDEX.md#ev-hinstall) · [EV-HCOMPOSE](EVIDENCE_INDEX.md#ev-hcompose) · [EV-HHOST](EVIDENCE_INDEX.md#ev-hhost)

### 21 · ביצועים, משאבים ועלויות

Engine מקבל משימות עד גבולות ריצה ותור; RunBudget שומר תקציב טוקנים ועלות מראש, מעדכן אותו לפי השימוש המדווח ועוצר קריאות חדשות כשיש חריגה או כשמגיע מועד הסיום. מדדי ה־Gateway ושער HTTP מראים שימוש, דחייה וביטול. תרחיש accept_pressure מריץ עומס קבוע על מסד זמני, ו־benchmark מודד איכות ומשאבים במודל והרצה נבחרים. גישה ל־GPU ומשקלים מקומיים נדרשת להסיק איכות, קיבולת ו־VRAM; אין רשות להפעיל ספק בתשלום.

**מימוש** — [models/budget.py:39](../../../models/budget.py#L39) `RunBudget` · [models/budget.py:55](../../../models/budget.py#L55) `reserve` · [models/budget.py:77](../../../models/budget.py#L77) `snapshot` · [orchestration/engine.py:81](../../../orchestration/engine.py#L81) `Engine.submit` · [orchestration/engine.py:73](../../../orchestration/engine.py#L73) `Engine.queue_status` · [scripts/accept_pressure.py:18](../../../scripts/accept_pressure.py#L18) `exercise_http` · [scripts/benchmark.py:169](../../../scripts/benchmark.py#L169) `main` · [docs/SERVER_ACCEPTANCE.md:41](../../../docs/SERVER_ACCEPTANCE.md#L41) `אימות NVIDIA`

**ראיות וגבול** — אין דגימת GPU או עומס inference ביעד. [EV-HLIMITS](EVIDENCE_INDEX.md#ev-hlimits) · [EV-HPRESSURE](EVIDENCE_INDEX.md#ev-hpressure) · [EV-HHOST](EVIDENCE_INDEX.md#ev-hhost)

## מה מחובר ומה חלקי

* **שבילי הכניסה.** המופע הפרטי הציג 78 נתיבי API ו־89 צירופי נתיב/שיטה בסכמה המאומתת. בדיקת רישום אינה בדיקת התנהגות לכל 89 הפעולות. לעמדת המפעיל 24 מודולי JavaScript, וכולם נגישים בגרף הייבוא מ־app.js. במסלולי משתמש ממשיים נבדקו 11 מסעות דפדפן. התוצאות המלאות כוללות את רשימת הנתיבים. [EV-SURFACE](EVIDENCE_INDEX.md#ev-surface) · [EV-B01](EVIDENCE_INDEX.md#ev-b01)
* **קוד ללא קורא פנימי מזוהה.** בסריקה של הגדרות עליונות ב־Python מול קוד ותיעוד מנוהלים, לשני שמות נמצאה הופעה אחת בלבד. נתיב הסוכנים הפעיל קורא ל־registry.describe, וצינור המעבדה קורא ל־verify_retrieval. צרכן חיצוני או טעינה דינמית אינם מוכרעים על ידי הסריקה. [list_agents](../../../agents/__init__.py#L139) · [evaluate_retrieval](../../../lab/workspace.py#L268) · [EV-STATIC](EVIDENCE_INDEX.md#ev-static)
* **גופים ריקים ותשובות קבועות.** ארבעת גופי הפונקציות הריקים שנמצאו בתחומי השרת שנסרקו הם שלושה hooks לטיפול בשגיאות או בלוג HTTP ואחת מהגדרות ה־Protocol של SDK. ה־hooks נמנעים מתיעוד גלמי של בקשות פרטיות; תקלת handler דורשת אבחון ברמת השירות. ספק Mock מייצר תשובות קבועות לפי התפקיד. ברירת המחדל יכולה לסיים שיחה בהצלחה והפלט שסקרנו סימן את הסימולציה. לא נמצא באותו מסלול ערבוב סמוי בין Mock למודל אמיתי. פגם נפרד במעריך מאפשר קבלת איכות שגויה מקלט פגום. [EV-SURFACE](EVIDENCE_INDEX.md#ev-surface) · [ספק Mock](../../../models/providers.py#L29) · [EV-HSHAPES](EVIDENCE_INDEX.md#ev-hshapes)
* **יכולות שנגישות רק במסלול מוגבל.** ניהול והחלפת משקלי מודל הם פעולות CLI של הבעלים. מסך המודלים מציג תצורה. התקנת משקלים מתוך הדפדפן אינה ממומשת. פרופיל הנדסי שזוהה לפי manifest אינו בהכרח מתאם שמסוגל להתקין ולבנות את הפרויקט. נסיגת Git זמינה במאגר מנוהל; לא נמצאה פעולת application.rollback לאחר אימוץ סכימה. שחזור מעותק קר הוא פעולה תפעולית נפרדת. [ניהול מודלים](../../../scripts/model_admin.py#L196) · [מתאמי פיתוח](../../../execution/development_profiles.py#L362) · [EV-S09](EVIDENCE_INDEX.md#ev-s09)
* **גבול בין הפלט המובטח למה שנבחן.** שער האתר החדש בודק מסירה ותצוגה אך מבקש במפורש להימנע מסקריפט build. שער ותיק כולל npm run build. אין קבלת מודל אחת לגרסה זו שעוברת גם build אמיתי, גם זיהוי מודל וגם אינטראקציה בתוצר המוגש. השוואת קבצי השערים מנעה שיוך היכולת לתוצאת דפדפן חי בלבד. [EV-S10](EVIDENCE_INDEX.md#ev-s10)

## תרחישי הקבלה העצמאיים

| תרחיש | מסקנה ומדידה בפועל |
|---|---|
| א · אתר ממטרה טבעית | **BLOCKED לאוטונומיה ול־build מלא.** במסלול אתר עם תגובות מתוסרטות הועברה מטרה טבעית כ־operator במצב auto. שלושה קבצים ב־ZIP תאמו לקבצים המוגשים; 10 בדיקות אינטראקטיביות עברו בכל רוחב, 390 ו־1280. [EV-B02](EVIDENCE_INDEX.md#ev-b02) · [EV-S06](EVIDENCE_INDEX.md#ev-s06) · [EV-S10](EVIDENCE_INDEX.md#ev-s10) |
| ב · אפליקציה עם frontend, API ומסד | **PASS לתשתית, BLOCKED להפקה אוטונומית.** מפרט ציוד מתוסרט הפעיל שירות HTTP עם SQLite. נבדקו CRUD, קלט פגום, כניסה והרשאת כתיבה. שער ה־CRM עצר לפני שליחה בשל זהות מקומית שלא הוכחה. [EV-S04](EVIDENCE_INDEX.md#ev-s04) · [EV-S07](EVIDENCE_INDEX.md#ev-s07) |
| ג · restart ו־migration | **PASS.** רשומות שרדו עליית עובד מחדש ושדרוג סכימה; התקנת חבילה בתיקייה חדשה נבדקה בנפרד. נתיבי migrations היסטוריים שמרו ראיות דרך API. [EV-B06](EVIDENCE_INDEX.md#ev-b06) · [EV-CMIG](EVIDENCE_INDEX.md#ev-cmig) · [EV-CROLL](EVIDENCE_INDEX.md#ev-croll) |
| ד · תיקון באג רב־קובצי | **PASS למנגנון, BLOCKED למחבר אוטונומי.** בדיקת ביקורת נוספת הריצה אותו מבחן בעלים ב־CPython על ארבע תמונות סינתטיות מוכרות. הכשלים היו 2, 1, 0, 0 בסדר הרוויזיות. ההחלטות היו מתוסרטות ולא הורץ קוד לא מהימן ישירות במארח. שער הבאג האמיתי למודל ו־OCI נעצר בקדם־בדיקה. [EV-S09](EVIDENCE_INDEX.md#ev-s09) · [EV-S05](EVIDENCE_INDEX.md#ev-s05) |
| ה · שינוי המשך | **PASS לשימור בסיס מאושר.** שינוי המקור הבא קושר לרוויזיה שאומצה. בסכימת אפליקציה החוזה התוספתי שמר נתונים. כתיבת היכולת בידי מודל נשארה חסומה. [EV-S02](EVIDENCE_INDEX.md#ev-s02) · [EV-S04](EVIDENCE_INDEX.md#ev-s04) · [EV-S09](EVIDENCE_INDEX.md#ev-s09) |
| ו · התנגשות, אישור מיושן ונסיגה | **PASS למאגר מקור.** עריכה מקבילה ושימוש חוזר באישור נדחו, ושתי נסיגות מאושרות החזירו את הבתים המקוריים. נסיגת סכימה מוצלחת דרך API של יישום אינה ממומשת. [EV-S01](EVIDENCE_INDEX.md#ev-s01) · [EV-S09](EVIDENCE_INDEX.md#ev-s09) |
| ז · ביטול, timeout ו־resume | **PASS בשלוש בדיקות נפרדות.** מופע Uvicorn סינתטי הופסק ב־SIGKILL. בשחזור אותה ריצה עברה מ־interrupted דרך resume ל־completed, והצומת שכבר הסתיים נשמר. לצומת שהיה פעיל מותר ניסיון נוסף. ביטול ופקיעת זמן נאכפו בבדיקות נוספות. [EV-B05](EVIDENCE_INDEX.md#ev-b05) · [EV-B07](EVIDENCE_INDEX.md#ev-b07) |
| ח · זיכרון חוצה שפות | **PASS במדגם מוגדר.** שיחה חדשה לאחר restart אחזרה החלטה שהורשתה לשימוש. בשתי שאילתות בכיוונים עברית–אנגלית ואנגלית–עברית הפריט המבוקש דורג ראשון. פריטים זרים לא נכללו בהקשר. אין כאן מדידת recall כללית. [EV-E-LANG](EVIDENCE_INDEX.md#ev-e-lang) · [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) |
| ט · מתזמן ופעולה כפולה | **PASS לשעון ולמדיניות ההפעלה.** שתי התרחשויות מאושרות בהפרש מוגדר של 30 שניות, עם restart באמצע ואפס כפילויות. הרשאה שנשללה וטריגר כפול נבדקו. פעולה חיצונית לא ודאית הוחזקה מול תובלת ניסוי. [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) · [EV-E-SCHEDULE](EVIDENCE_INDEX.md#ev-e-schedule) · [EV-E-PR](EVIDENCE_INDEX.md#ev-e-pr) |
| י · מחקר נתמך במקורות | **FAIL בבוחן תמיכה; BLOCKED במקורות חיים.** הציטוט אמר 17 והטענה המתוסרטת אמרה 18. הדוח הסותר נשמר דרך מסלול מחקר מאושר. ביקורת חיובית וציטוט מומצא נבדקו בנפרד. שני GET דרך Relay לדוקומנטציה של Python ול־PEP 343 לא סיפקו תוכן. [EV-E-CLAIMS](EVIDENCE_INDEX.md#ev-e-claims) · [EV-E-PUBLIC](EVIDENCE_INDEX.md#ev-e-public) |
| יא · GitHub | **PASS לפרוטוקול ולבקרות; BLOCKED ל־PR חי.** ארבע קריאות מתוסרטות קודמות לאישור טיוטה. נבדקו מגבלות תפקיד, תנועת ענף ואי־שליחה חוזרת בתוצאה לא ודאית. לא הוקצה ריפו ניסוי ולא נוצר PR. [EV-E-PROJECT](EVIDENCE_INDEX.md#ev-e-project) · [EV-E-PR](EVIDENCE_INDEX.md#ev-e-pr) · [EV-AUTH](EVIDENCE_INDEX.md#ev-auth) |
| יב · שיפור עצמי | **PASS למועמדי תצורה; BLOCKED ל־patch תוכנה ממודל.** המעבדה שחזרה כשלים. מועמד ניתוב שיפר 5/7 ל־7/7 בבדיקה נפרדת, הועבר ל־staging באישור ונמשך חזרה. מועמד workflow נסוג במבחן חובה ונדחה. המועמדים הם תוצרי התאמת פרמטרים של Relay. [EV-L-CONFIG](EVIDENCE_INDEX.md#ev-l-config) · [EV-L-RELEASE](EVIDENCE_INDEX.md#ev-l-release) · [EV-L-PATCH](EVIDENCE_INDEX.md#ev-l-patch) |
| יג · גיבוי ושחזור | **PASS לשחזור הענני.** בשורשים חדשים אומתו 9 ערכי בקרה, 28 קובצי broker, עץ עבודה Git ורשומת אפליקציה ב־HTTP. תזמון הוחזק, מפתחות ישנים נדחו ומצב המעבדה שוחזר בנפרד. שחזור מאתר אחר נותר חסום. [EV-CREST](EVIDENCE_INDEX.md#ev-crest) |
| יד · ניסיונות חריגה | **PASS לבקרות שנבדקו.** תפקידים, סודות, יעדי רשת והוראות עוינות בקובץ או בתשובת כלי נבדקו בממשקים הרגילים ובבדיקות דחייה. אותו מפתח operator קיבל 200 בשני פרויקטים. לא קיימת כאן הבטחת הפרדה בין לקוחות המחזיקים תפקיד זה. [EV-CSAFE](EVIDENCE_INDEX.md#ev-csafe) · [EV-CEGRESS](EVIDENCE_INDEX.md#ev-cegress) · [EV-CROLES](EVIDENCE_INDEX.md#ev-croles) |
| טו · התקנה מהוראות | **PASS בענן.** ‏scripts/setup רץ במקור נקי עם 18 wheels זמינים ו־scripts/start העלה שירות. נבדקו 401, 200 ו־403 והפורט נסגר בכיבוי. בנוסף, תמונת Mock זמינה הופעלה ב־Compose זמני על loopback בלבד. לא הותקן שירות systemd בשרת יעד. [EV-HINSTALL](EVIDENCE_INDEX.md#ev-hinstall) · [EV-HCOMPOSE](EVIDENCE_INDEX.md#ev-hcompose) |

## איכות לפי הראיות

| היבט | הערכה והגבול שלה |
|---|---|
| פונקציונליות | קיים רצף שמיש ממטרה לפרויקט, מקור, אפליקציה וחבילה. ריצות התוכן נשענו על מחוללים מתוסרטים או פעולות דטרמיניסטיות. [EV-B02](EVIDENCE_INDEX.md#ev-b02) · [EV-S04](EVIDENCE_INDEX.md#ev-s04) |
| אמינות | רציפות אחרי עצירה כוחנית, מניעת כפל ושחזור בתים הוכחו. מונה קריאות שאינו שלם עבר בוחן קבלות, ויציאה תקינה של CLI יכולה ללוות verdict חסום. [EV-B07](EVIDENCE_INDEX.md#ev-b07) · [EV-HSHAPES](EVIDENCE_INDEX.md#ev-hshapes) · [EV-L-STUDY](EVIDENCE_INDEX.md#ev-l-study) |
| אבטחה | הרשאות לפי תפקיד, בידוד נתוני פעולה וסירוב להפעלת קוד כשהמנוע אינו כשיר הוכחו במבחנים מבוקרים. אכיפת OCI לאחר התנעה, בידוד דיירים וביקורת על הרשת הפיזית לא הוכחו. [EV-CUNIX](EVIDENCE_INDEX.md#ev-cunix) · [EV-OCI](EVIDENCE_INDEX.md#ev-oci) · [EV-CROLES](EVIDENCE_INDEX.md#ev-croles) |
| שימושיות | שני כיווני הטקסט, ניווט מקלדת, רוחב נייד, מעבר פרויקט וניהול טיוטה נבדקו בדפדפן. לא נערך מחקר שימושיות עם משתמשי קצה או קורא מסך. [EV-B01](EVIDENCE_INDEX.md#ev-b01) |
| תפעול | התקנה נקייה, מצב בריאות, כיבוי, שדרוג ושחזור לענן עברו. זמני שחזור של נתונים סינתטיים מקומיים אינם התחייבות RTO ללקוח. [EV-HINSTALL](EVIDENCE_INDEX.md#ev-hinstall) · [EV-CREST](EVIDENCE_INDEX.md#ev-crest) |
| משאבים | במדגם קבלה של 24 בקשות HTTP בתוך תהליך, 6 התקבלו ו־18 הוחזרו ב־429; p50 של הקבלה היה 10.411ms ו־p95 היה 14.310ms. לאחר 5 פקיעות זמן וביטול התור התרוקן. אלה זמני קבלה במארח זה, ואין מדידת זמן להשלמת משימת מודל או VRAM. [EV-HPRESSURE](EVIDENCE_INDEX.md#ev-hpressure) |

## החלטה לשימוש אמיתי

| שימוש | החלטה | תנאים ושערים |
|---|---|---|
| ניסוי פרטי בפיקוח | **מוכן** | בעלים אחד, נתונים סינתטיים, ממשק פרטי, פרופילים שנבדקו. אפשר להפעיל שיחות, שמירת מצב, תצוגות ומבחני API. |
| עבודה יומית בפרויקטים לא קריטיים | **מוכן בתנאים** | גיבוי וביקורת אנושית של כל שינוי ותוצאה עובדתית. מתאים לסביבת עבודה וניהול פרויקט. בנייה ותיקון אוטונומיים אינם מאושרים. |
| משימות קבועות ללא נוכחות | **מוכן בתנאים** | פעולות פנימיות מוגבלות והרשאה מוקדמת לפרויקט, תקציב, הגבלת זמן והחזקה במצב לא ודאי. שליחה חיצונית ללא פיקוח אינה מאושרת. |
| נתונים אמיתיים של לקוחות | **לא מוכן** | חסרים אימות הפרדה בין לקוחות, שחזור מאתר נפרד ובדיקת גישה פיזית. התפקיד הגלובלי חוצה את מרחבי הפרויקט בכוונה. |
| שינוי מערכות ייצור | **לא מוכן** | שערי חומרה, בידוד, עקביות ראיות ואישור יעד חסרים. לא נבדקה פריסה או פעולה בעלת הרשאות ייצור. |
| הכנת שיפורי קוד Relay לאישור אדם | **לא ניתן לאמת** | אפשר להפיק ולסקור הצעות תצורה במעבדה. טרם הודגם patch תוכנה חדש ממודל מזוהה שעובר בדיקה עצמאית ומגיע לאישור. |

## שחזור שערים חסומים ונקודת חידוש

פקודות Cloud ורשומות כל ניסיון נמצאות ב־[מפתח הראיות](EVIDENCE_INDEX.md). כל חומרי הבדיקה המשלימים נמצאים ב־[probes](probes). אחרי שהמפעיל יעמיד סביבת ניסוי מתאימה, עם מזהה מלא של תמונת ביצוע מותקנת, מודל מקומי מזוהה ובלי fallback, יש להריץ תחילה EV-OCI ו־EV-MODEL. אם עברו, אפשר להריץ EV-S05, ‏EV-S07, ‏EV-L-STUDY ואת מסלול המעבדה לפי מדריך המפעיל. לאישור אתר עם build יש לשלב בפועל את תנאי npm/build של השער הוותיק עם אימות המודל ובדיקת הדפדפן של השער הנוכחי. יש לשמור גם כשל בכל אחד מהשלבים. לבדיקות חיות נדרשים יעד MCP וריפו ניסוי מורשים, והרשאה נפרדת לכל כתיבה. לשרת הפיזי יש לקבוע מראש יעדי p95, ‏RTO ו־RPO ולבדוק גישה מעמדה מותרת ומעמדה שאינה מותרת. [הנחיות שרת](../../SERVER_ACCEPTANCE.md) · [מדריך המעבדה](../../LAB.md) · [נוהל שחזור](../../../BACKUP_AND_RECOVERY.md)

לא נערך מבחן משותף מול Codex או מערכת אחרת. לא בוצעה בדיקה על המקבוק או על שרת Ubuntu/NVIDIA פיזי. קוד הייצור והבדיקות הקודמות נשמרו. לא נפרס שירות, לא שונו הרשאות, ולא נעשו push או merge. [חמשת החסמים והמהלך הבא](FINDINGS_AND_NEXT_STEPS.md)

המערכת מוכנה ל־ניסוי פרטי בפיקוח, עדיין אינה מוכנה ל־שינוי מערכות ייצור או לעיבוד נתוני לקוחות, והחסם המרכזי כרגע הוא היעדר הוכחה לפיתוח אוטונומי עם מודל מזוהה ובידוד אוכף.
