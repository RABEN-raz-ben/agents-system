# Relay · סביבת AI אישית

כותבים מטרה בעברית או באנגלית ועוקבים אחריה בשיחת הפרויקט. Relay מציג מי טיפל בבקשה, באילו כלים השתמש ומה עדיין דורש בדיקה.

[התחלה מהירה](#run-locally) · [איך בקשה עוברת במערכת](#what-you-can-do) · [מבנה המערכת](#architecture) · [מדריך ההפעלה המלא](docs/OPERATOR_GUIDE_HE.md)

![שיחה חדשה בעברית עם שדה הודעה, הצעות לפתיחה וקיצור דרך לכלי העבודה](docs/screenshots/new-conversation-he.png)

[מסך השיחה במובייל](docs/screenshots/new-conversation-mobile-he.png)

**עבודה על מאגר Git קיים.** במסך כלי הפרויקט אפשר לחבר מאגר מקומי שרשם מנהל המערכת לקומיט מדויק, לחפש ולקרוא קבצים ולבחור קבצים לעריכה. השינוי עובר ביקורת לפני אימוץ או פרסום. מבחן ההשוואה לקודקס נמצא בשלב אימות. [עבודה עם מאגר](docs/REPOSITORY_ENGINEERING.md) · [שיטת ההשוואה](docs/CODEX_COMPARISON.md)

<a id="run-locally"></a>

## התחלה מהירה

נדרשים Git, דפדפן ו־Python 3.12 עם `venv`. ברירת המחדל היא **Mock**. אפשר להשלים שיחה ראשונה ב־CPU עם תשובות מדומות.

```sh
git clone https://github.com/RABEN-raz-ben/agents-system.git
cd agents-system
./scripts/setup
./scripts/start
```

1. פותחים את [Relay בדפדפן המקומי](http://127.0.0.1:8780/) ומשאירים את הטרמינל פתוח.
2. מעתיקים מהקובץ המקומי `.env` את הערך של `OPERATOR_TOKEN` לשדה **מפתח גישה**, ולוחצים על **כניסה לסביבת העבודה**.
3. שולחים בקשה, למשל ״הצע שלושה צעדים לארגון מסמכי הפרויקט״. בסיום פותחים את **תוכנית ביצוע**. גם אחרי עצירה עם Ctrl+C והפעלה חוזרת של `./scripts/start`, אפשר לחזור לשיחה מהיסטוריית הפרויקט.

סמל התיקייה בשדה הכתיבה של שיחה חדשה פותח את בורר הפרויקטים. `⌘K` במק או `Ctrl+K` פותחים את החיפוש בכותרות השיחות שכבר נטענו בפרויקט. ב־**כלי עבודה** אפשר לחפש לפי שם או תיאור. כשיוצאת תוצאה אחת, `Enter` פותח אותה. להעתקה או לשמירה בזיכרון מרחפים מעל הודעה, עוברים לפעולות שלה במקלדת או פותחים את כפתור שלוש הנקודות במסך מגע. [כלי העבודה במובייל](docs/screenshots/work-tools-mobile-he.png)

בתשובת מחקר, פתחו את שורת **מקורות** כדי לראות את העמודים שנבדקו. ריחוף או מיקוד מקלדת על מקור מציג קטע ממנו כשיש קטע זמין. במסך מגע, לחצו על כפתור התצוגה המקדימה לצד המקור. לחיצה על שם המקור פותחת את העמוד בלשונית חדשה. [תצוגה מקדימה של מקור](docs/screenshots/source-preview-he.png) [מקורות במחשב](docs/screenshots/chat-sources-he.png) · [מקורות במובייל](docs/screenshots/chat-sources-mobile-he.png)

אפשר לפתוח את אותה כתובת בדפדפן המובנה ב־Codex, להפעיל את סמן ההערות ליד שורת הכתובת וללחוץ על רכיב ב־Relay כדי לצרף הערה לשיחת Codex. [מדריך ההערות של Codex](https://learn.chatgpt.com/docs/browser#comment-on-the-page)

<a id="what-you-can-do"></a>

## מהבקשה לתוצאה

במצב אוטומטי סוג הבקשה ועומק השיחה קובעים את מסלול הביצוע. למשל, שאלה קצרה יכולה לקבל תשובה ישירה, ובקשה לסקור קוד ואז לבדוק תיקון יכולה להתפצל לשלבים תלויים.

ברכות, לימוד ידע יציב ובקשות יצירתיות נענים מקומית. כשחסר נושא, הצ׳אט משתמש בהקשר השיחה או שואל שאלה קצרה. בקשת חיפוש או שאלה על מידע עדכני מפעילה מחקר לפי הרשאות הפרויקט. תשובה מציגה רק ממצאים שהמקורות תומכים בהם, ומציינת מה עדיין לא אומת. [מחקר והרשאות חיפוש](docs/INTEGRATIONS.md#web-and-cited-research)

```mermaid
flowchart TD
    goal["בקשה בשיחת הפרויקט"] --> route{"איך לטפל בבקשה?"}
    route --> direct["תשובה ישירה"]
    route --> expert["מומחה יחיד"]
    route --> team["כמה שלבים"]
    direct --> result["תוצאה בשיחה ופרטי האימות"]
    expert --> result
    team --> result
```

כשמחלקים עבודה בשיחה, כל תת־סוכן מקבל תפקיד לפי היעד שלו. למשל, במשימה על תערוכה אפשר להקצות אוצרות לשלב אחד ועריכת טקסטים לשלב אחר. התפקיד מופיע בתוכנית הביצוע. פרופיל ההפעלה קובע באילו כלים מותר להשתמש.

בבחירה **תהליך אדפטיבי**, Relay יכולה להרכיב צוות זמני ותוכנית עם שלבים מקבילים ותלויים. אם נדרש תיקון, תוכנית הביצוע מציגה את השינוי ואת השלבים שכבר הושלמו. במעבדה אפשר להשוות שתי דרכי עבודה עם אותו מודל ואותה קבוצת מבחנים. [תהליך אדפטיבי בעברית, עם נתוני בדיקה](docs/screenshots/adaptive-workflow-he.png) · [ניסוי אסטרטגיה במובייל](docs/screenshots/dynamic-evaluation-mobile-he.png) · [הפעלה ומפת קבצים](docs/ADAPTIVE_WORKFLOW.md)

במסלול המשימות, כשלתת־סוכן מוקצה ילד, ההורה מנסח עבורו תפקיד ומשימת המשך בעקבות הממצאים שלו. הילד מקבל את דוח ההורה ומחזיר דוח משלו למנהל לצורך התשובה הסופית.

בצילום רואים שיחת בדיקה על מזג האוויר. תוכנית הביצוע ופרטי האימות פתוחים, ו־Relay מסביר מה עוד דורש אימות.

![שיחת בדיקה בעברית עם תוכנית ביצוע פתוחה, תנאים לאימות התוצאה ובחירת פרויקט](docs/screenshots/execution-plan-he.png)

<a id="architecture"></a>

## מה רץ על המחשב

```mermaid
flowchart TD
    ui["ממשק הדפדפן"] --> core["שירות Relay · API ומתזמן"]
    core --> db[("SQLite · שיחות, משימות ותוצאות")]
    core --> model["ספק תשובות · Mock או מודל מקומי"]
    core -.-> broker["שירות ביצוע מקומי · broker"]
```

התקנה רגילה מפעילה את הממשק, המתזמן ומסד הנתונים. לתשובות ממודל אמיתי מחברים שרת היסק עם מודל מותקן. לפיתוח ולהפעלת יישומים מחברים גם את שירות הביצוע, שבודק אילו פעולות מורשות לפרויקט. [ארכיטקטורה](ARCHITECTURE.md) · [הרשאות וגבולות אמון](SECURITY.md)

<a id="repository-map"></a>
<a id="reference"></a>

## מדריכים לפי משימה

| מה רוצים לעשות | איפה מתחילים |
|---|---|
| <a id="models"></a>לחבר מודל מקומי | [מעבר מ־Mock ל־Ollama](docs/OPERATOR_GUIDE_HE.md#models) · [התאמה לחומרה וגיבוי בענן](docs/ADAPTIVE_HARDWARE.md) · [תאימות מודלים](MODEL_COMPATIBILITY.md) |
| לחפש במקורות או לשמור החלטה לפרויקט | [מחקר והרשאות חיפוש](docs/INTEGRATIONS.md#web-and-cited-research) · [תוצאות בדיקות המחקר](docs/RESEARCH_CHECKPOINT.md) · [זיכרון הפרויקט](docs/KNOWLEDGE.md) |
| <a id="engineering"></a>לבנות יישום או לבדוק שינוי בקוד | [חיבור שירות הביצוע ובחירת מסלול](docs/OPERATOR_GUIDE_HE.md#engineering) |
| <a id="automation"></a>להפעיל תהליך חוזר | [מיומנויות, תזמונים ומעבדת שיפור](docs/OPERATOR_GUIDE_HE.md#automation) |
| <a id="api"></a>לשלוח בקשה מקוד | [דוגמת API מקומית](docs/OPERATOR_GUIDE_HE.md#api) · [נקודות הקצה](docs/EXTENDING.md#api-entry-points) |
| <a id="server"></a><a id="install-on-a-private-server"></a>להתקין על שרת או לגבות נתונים | [Docker Compose](docs/OPERATOR_GUIDE_HE.md#server) · [שרת Ubuntu](SERVER_SETUP.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md) |
| לחבר מחשב נוסף ולשתף משימות וידע | [חיבור לסביבת RABEN המשותפת](docs/RABEN_SHARED_RELAY.md) · [Relay מבוזרת וגיבויים](docs/DISTRIBUTED_RELAY.md) · [לוח האשכול במובייל](docs/screenshots/distributed-relay-mobile-he.png) |
| לעבוד עם Relay ב־Vercel ומחשבים מקומיים | [פתיחת Relay ב־Vercel](https://agents-system-xi.vercel.app) · [הפעלת Worker ושימוש יומיומי](docs/VERCEL_CONTROL_PLANE.md#שימוש-יומיומי-עם-worker-עצמאי) · [Relay משותפת במובייל](docs/screenshots/vercel-control-plane-mobile-he.png) |
| לבדוק את יכולות Relay ולשחזר כישלון | [הערכה דינמית, מדדים ושחזור](docs/DYNAMIC_EVALUATION.md) · [צילום המסך במובייל](docs/screenshots/dynamic-evaluation-mobile-he.png) |
| <a id="checks"></a>לאבחן תקלה או לבדוק מה אומת | [פתרון תקלות](docs/OPERATOR_GUIDE_HE.md#checks) · [הרצת הבדיקות](TESTING.md) · [מצב המערכת](STATUS.md) |

במחקר אוטומטי הצ׳אט מתאים את מספר המקורות לשאלה. שאלת מזג אוויר נתמכת נבדקת תחילה ב־Open‑Meteo, לפי הרשאות הפרויקט. אם חסר אימות, הצ׳אט יכול להמשיך לקרוא ולחדד את החיפוש במסגרת ההרשאה, עד שמונה עמודים לפי הגדרת הפרויקט והשרת. בהרשאה המורחבת אפשר להחליף עד ארבע קריאות שנכשלו בניסיון לקרוא פרסומים מצוטטים אחרים. כשנדרש אימות עצמאי נוסף, הצ׳אט מציין זאת לצד הממצא המגובה. בהגדרות האינטגרציות אפשר לאפשר חיפוש נוסף ב־Mwmbl ומעקב אחרי ההפניות שמובילות למקורות.

English guides · [Installation](DEPLOYMENT.md) · [Architecture](ARCHITECTURE.md) · [API](docs/EXTENDING.md#api-entry-points)

Relay משתמש בפלטת המותג של RABEN בשתי ערכות המראה. [פלטת הצבעים והנחיות העיצוב](docs/RABEN_BRAND.md)

אם מופיע דוח שגיאה, בחרו **העתקת הפרומפט** והדביקו אותו בקודקס, גם בענן. הדוח כולל את המאגר, גרסת הקוד אם השרת מספק אותה, הפעולה שנצפתה, רצף בקשות קצר והוראות שחזור עם נתוני בדיקה. קודקס בענן צריך גישה למאגר. אם הקומיט קיים רק במחשב המקומי, הדוח עדיין מספק את תיאור הכשל והקבצים הראשונים לבדיקה. אפשר לבדוק את הודעת השגיאה המקורית לפני שמחליטים לצרף אותה. [גבולות פרטיות](SECURITY.md)

קוד הממשק נמצא ב־[`frontend`](frontend). ‏[`style.css`](frontend/style.css) מגדיר את צבעי הערכות, השדות והכפתורים. ‏[`shell.js`](frontend/shell.js) ו־[`shell.css`](frontend/shell.css) מנהלים את הכניסה, סרגל הצד ומסך הכלים, ו־[`tools.css`](frontend/tools.css) מעצב את מסכי העבודה. ‏[`conversations.js`](frontend/conversations.js) ו־[`chat.css`](frontend/chat.css) מנהלים את בחירת הפרויקט והתצוגה של הצ׳אט. ‏[`chat-sources.js`](frontend/chat-sources.js) ו־[`chat-sources.css`](frontend/chat-sources.css) מציגים את המקורות.

[`orchestration/web_intent.py`](orchestration/web_intent.py) מסווג בקשות חיפוש, [`backend/chat_research.py`](backend/chat_research.py) מחבר אותן לאישורי הצ׳אט, ו־[`integrations/research.py`](integrations/research.py) אוסף מקורות ומעביר אותם ל־[`research_evidence.py`](integrations/research_evidence.py) לבדיקת התמיכה בתשובה.
