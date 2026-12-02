# Relay · סביבת AI אישית

כותבים מטרה בעברית או באנגלית ועוקבים אחריה בשיחת הפרויקט. Relay מציג מי טיפל בבקשה, באילו כלים השתמש ומה עדיין דורש בדיקה.

[התחלה מהירה](#run-locally) · [איך בקשה עוברת במערכת](#what-you-can-do) · [מבנה המערכת](#architecture) · [מדריך ההפעלה המלא](docs/OPERATOR_GUIDE_HE.md)

![שיחה חדשה בעברית עם הבקשה ״הצע שלושה צעדים לארגון מסמכי הפרויקט״ וכפתור השליחה](docs/screenshots/new-conversation-he.png)

**עבודה על מאגר Git קיים.** במסך כלי הפרויקט אפשר לחבר מאגר מקומי שרשם מנהל המערכת לקומיט מדויק, לחפש ולקרוא קבצים ולבחור קבצים לעריכה. השינוי עובר ביקורת לפני אימוץ או פרסום. מבחן ההשוואה לקודקס נמצא בשלב אימות. [עבודה עם מאגר](docs/REPOSITORY_ENGINEERING.md) · [שיטת ההשוואה](docs/CODEX_COMPARISON.md)

**חיפוש ברשת.** אם DuckDuckGo מחזיר דף ריק או שהדפים שמצא אינם קריאים, Relay יכול לחפש גם באינדקס העצמאי Mwmbl, לפתוח אתרי מקור ולצטט את הטקסט שקרא. בפרויקט שכבר הפעיל חיפוש אוטומטי, מנהל הפרויקט יכול להפעיל זאת במסך כלי הפרויקט באמצעות **אישור חיפוש חלופי ב־Mwmbl**. בשאלות בעברית Relay שומר על שמות, תקופות ומילות שלילה. לשאלה על מנגנון עם מזהה בינלאומי כמו GPS הוא יכול לחפש ניסוח מקביל באנגלית ולהציג את דף המקור. הכיסוי תלוי בנושא ובזמינות האתרים.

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
3. שולחים בקשה כמו זו שבצילום. בסיום פותחים את **תוכנית ביצוע**. גם אחרי עצירה עם Ctrl+C והפעלה חוזרת של `./scripts/start`, אפשר לחזור לשיחה מהיסטוריית הפרויקט.

<a id="what-you-can-do"></a>

## מהבקשה לתוצאה

במצב אוטומטי סוג הבקשה ועומק השיחה קובעים את מסלול הביצוע. למשל, שאלה קצרה יכולה לקבל תשובה ישירה, ובקשה לסקור קוד ואז לבדוק תיקון יכולה להתפצל לשלבים תלויים.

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

בצילום רואים את תוכנית הביצוע של הבקשה שלמעלה. שלב המחקר הושלם, ולצדו מופיעה יכולת החיפוש בזיכרון `memory.search`. בשורת האימות רואים שהתוצאה מדומה. שני הצילומים נלקחו מאותה שיחת Mock.

![תוכנית הביצוע שנפתחה אחרי השליחה ובה שלב המחקר שהושלם, יכולת החיפוש בזיכרון וסימון האימות המדומה](docs/screenshots/execution-plan-he.png)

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
| <a id="models"></a>לחבר מודל מקומי | [מעבר מ־Mock ל־Ollama](docs/OPERATOR_GUIDE_HE.md#models) · [תאימות וחומרה](MODEL_COMPATIBILITY.md) |
| לחפש במקורות או לשמור החלטה לפרויקט | [מחקר והרשאות חיפוש](docs/INTEGRATIONS.md#web-and-cited-research) · [תוצאות בדיקות המחקר](docs/RESEARCH_CHECKPOINT.md) · [זיכרון הפרויקט](docs/KNOWLEDGE.md) |
| <a id="engineering"></a>לבנות יישום או לבדוק שינוי בקוד | [חיבור שירות הביצוע ובחירת מסלול](docs/OPERATOR_GUIDE_HE.md#engineering) |
| <a id="automation"></a>להפעיל תהליך חוזר | [מיומנויות, תזמונים ומעבדת שיפור](docs/OPERATOR_GUIDE_HE.md#automation) |
| <a id="api"></a>לשלוח בקשה מקוד | [דוגמת API מקומית](docs/OPERATOR_GUIDE_HE.md#api) · [נקודות הקצה](docs/EXTENDING.md#api-entry-points) |
| <a id="server"></a><a id="install-on-a-private-server"></a>להתקין על שרת או לגבות נתונים | [Docker Compose](docs/OPERATOR_GUIDE_HE.md#server) · [שרת Ubuntu](SERVER_SETUP.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md) |
| <a id="checks"></a>לאבחן תקלה או לבדוק מה אומת | [פתרון תקלות](docs/OPERATOR_GUIDE_HE.md#checks) · [הרצת הבדיקות](TESTING.md) · [מצב המערכת](STATUS.md) |

English guides · [Installation](DEPLOYMENT.md) · [Architecture](ARCHITECTURE.md) · [API](docs/EXTENDING.md#api-entry-points)
