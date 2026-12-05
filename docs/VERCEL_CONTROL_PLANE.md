# אתר Relay מרכזי ב־Vercel

אתר Relay הקיים וה־Coordinator חולקים כתובת HTTPS אחת. ה־Coordinator מגיש בקשות קצרות ושומר את הסמכות על משימות, חכירות, משתמשים ותוצאות ב־PostgreSQL. ה־Workers שואלים את ה־API מה לבצע, מריצים את המודלים אצלם ומעדכנים את התור. הדפדפן מתרענן בזמן שהעמוד גלוי. סביבת Relay המקומית נשארת זמינה גם בלי חשבון או חיבור לאשכול.

```mermaid
flowchart LR
    Browser["Relay · desktop and mobile"] <-->|"HTTPS · browser key"| Vercel["Vercel · UI and Coordinator"]
    Vercel <-->|"TLS verify-full · capped login"| Render[("Render PostgreSQL · Frankfurt")]
    Raz["Raz · local Relay and models"] <-->|"outbound HTTPS · Worker key"| Vercel
    Ben["Ben · local Relay and models"] <-->|"outbound HTTPS · Worker key"| Vercel
    Future["Future AI server"] <-->|"outbound HTTPS · Worker key"| Vercel
```

[Relay ב־Vercel](https://agents-system-xi.vercel.app) · [תצוגת מובייל שנבדקה ב־Chrome עם נתונים סינתטיים](screenshots/vercel-control-plane-mobile-he.png)

המימוש האדפטיבי משתמש בסכמה 9. שדרוג סכמה וקוד בסביבה המשותפת דורש אישור. בעת שדרוג מאושר לסביבה משותפת, בדקו גיבוי ותרגלו את המיגרציה בעותק זמני. הוסיפו לחשבון ה־Coordinator גישה לטבלאות הלמידה לפני הפעלת הגרסה החדשה. גרסאות ה־Control Plane משוות את גרסת הסכמה לדרישה שלהן בעת חיבור, לכן תיאום הגרסה והמיגרציה הוא חלק מהפריסה. מדיניות הלמידה מתחילה במצב מושהה. [שדרוג, הרשאות ואימות](CONTINUOUS_LEARNING.md)

## לפני הפעלה בסביבה משותפת

המאגר הציבורי [razmazlih/agents-system](https://github.com/razmazlih/agents-system) נמצא בחשבון GitHub אישי וענף הייצור שלו הוא `main`. Vercel Hobby מיועד לשימוש אישי ולא מסחרי. לפני העלאת נתונים פרטיים בדקו את תנאי העיבוד ואת המכסות בחשבון הפעיל. [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [מגבלות Functions](https://vercel.com/docs/functions/limitations)

### 1. הכנת מסד Render הקיים

1. ב־Render פתחו את המסד `relay_db_v50j` שיצרתם ב־Frankfurt. בדקו שהוא נגיש ושיש זמן מספיק לפני התפוגה. העתקו את שם המארח החיצוני מתוך **Connect → External Database URL**. עבור סביבת RABEN הערך שסופק הוא `dpg-dc8okj8m7kps73e0s0n0-a.frankfurt-postgres.render.com` בפורט `5432`. Vercel משתמש בכתובת החיצונית ובאימות מלא של TLS. [חיבור חיצוני ב־Render](https://render.com/docs/postgresql-creating-connecting#external-connections)
2. במחשב המפעיל התקינו `./scripts/setup` ו־`.venv/bin/python -m pip install -r requirements-cluster.txt`. אם `libpq` של Homebrew מותקן בנפרד, הגדירו `DYLD_LIBRARY_PATH="$(brew --prefix libpq)/lib"` באותו תהליך. טענו ממנהל הסודות את כתובת בעל הסכמה לתוך `DATABASE_URL`, הגדירו `RELAY_CLUSTER_ENABLED=1` ואת המארח ושם המסד שבטבלה. לפני כל כתיבה הריצו `.venv/bin/python -m relay_cluster probe` ובדקו `tls: true` ו־`tls_mode: verify-full`.
3. לאחר אישור לשינוי הסכמה, צרו גיבוי אם יש מידע קיים והפעילו `.venv/bin/python -m relay_cluster migrate` ואז `.venv/bin/python -m relay_cluster ready`. תהליך הפריסה אינו מחיל סכימה. חשבון בעל הסכמה משמש למיגרציה ולשחזור ממחשב מפעיל.
4. באמצעות חשבון ניהול מורשה צרו login נפרד לשרת. לדוגמה ב־`psql` במחשב המפעיל, כשסוד החיבור של המפעיל מוזן דרך מנהל הסודות. `\password` מבקש להזין את הסיסמה בלי להוסיף אותה לפקודת SQL גלויה. חשבון הסביבה המשותפת כפוף לתקרת חיבורים ברמת PostgreSQL, כולל חיבורים ממופעי Functions שונים.

```sql
CREATE ROLE relay_control LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION CONNECTION LIMIT 12;
\password relay_control
GRANT CONNECT ON DATABASE relay_db_v50j TO relay_control;
GRANT USAGE ON SCHEMA relay_cluster TO relay_control;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA relay_cluster TO relay_control;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA relay_cluster TO relay_control;
REVOKE INSERT, UPDATE, DELETE ON relay_cluster.schema_version, relay_cluster.cluster_identity,
  relay_cluster.cluster_policy FROM relay_control;
REVOKE UPDATE, DELETE ON relay_cluster.audit FROM relay_control;
```

צרו במנהל הסודות כתובת חיצונית מלאה לחשבון `relay_control` עם הסיסמה החדשה. שמרו גם את כתובת בעל הסכמה, כמפתח נפרד במקום שבשליטת המפעיל. אם חשבון Render הקיים אינו מורשה ליצור login עם תקרה, הפעלת Vercel ממתינה ל־login מתאים. כאשר נמצאת תצורת יציאה קבועה שאישרתם, אפשר להתאים לה את רשימת הכניסה ב־Render. [ניהול גישה ל־PostgreSQL](https://render.com/docs/postgresql-creating-connecting)

### 2. פריסה ראשונה ב־Vercel

1. לאחר אישור פרסום הענף, ייבאו את הריפו לתוך צוות Vercel מורשה. בחרו את שורש הריפו ו־FastAPI. `app.py` חושף את `backend.control_plane:app` ל־Vercel. `vercel.json` בוחר `fra1` ומגביל כל Function ל־15 שניות. ה־Frontend הקיים מוגש מאותו מקור. אין צורך בתהליך שרת מתמשך או בשירות Render נוסף. [Vercel FastAPI](https://vercel.com/docs/frameworks/backend/fastapi) · [אזורי Vercel](https://vercel.com/docs/regions)
2. הגדירו את המשתנים ב־**Project Settings → Environment Variables**. צרו את `RELAY_CONTROL_ADMIN_TOKEN` במנהל הסודות באמצעות מחולל קריפטוגרפי ל־32 בתים לפחות בקידוד URL-safe. הגדירו את הסודות בסביבת Production בלבד. אם דרושה Preview, הגדירו עבורה מסד, חשבונות ומפתחות נפרדים שאושרו לבדיקה. הימנעו משיתוף סודות עם המחשבים והדפדפן שאינו מנהל. [Vercel Environment Variables](https://vercel.com/docs/environment-variables)
3. הפעילו פריסה מאושרת. גלישה ל־`/healthz` מאמתת שהמתאם נגיש. בדקו `GET /api/ready` עם מפתח מנהל שמוזן באמצעות מנהל הסודות, או היכנסו ובדקו את סטטוס המסד בלוח האשכול. התחילו בפרויקט משותף חדש, Worker אחד ומשימת Fixture לפני הרחבת השימוש.

| משתנה | שימוש |
| --- | --- |
| `DATABASE_URL` | Secret בצד השרת של ה־Coordinator. כתובת Render החיצונית של `relay_control`. הסכמה התומכת היא `postgresql` או `postgres`. TLS מוגדר בפועל ל־`verify-full`. |
| `RELAY_CONTROL_ADMIN_TOKEN` | Secret להזדהות מנהל מערכת. מפתחות המשתמשים וה־Workers מונפקים בנפרד. |
| `RELAY_CLUSTER_EXPECTED_DB_HOST` | שם המארח החיצוני שמופיע ב־Render. מומלץ להגדיר כדי להצמיד את היעד. |
| `RELAY_CLUSTER_EXPECTED_DB_NAME` | `relay_db_v50j` בסביבת RABEN. |
| `RELAY_CLUSTER_DB_TRANSPORT` | `external`, ברירת המחדל. |
| `RELAY_CLUSTER_POOL_SIZE` | חיבור אחד כברירת מחדל ועד שניים בכל מופע. חיבור פיזי חוזר ל־PostgreSQL בסיום הטרנזקציה כשהתור המקומי פנוי. |
| `RELAY_CONTROL_DB_CONNECTION_LIMIT` | תקרה מתוכננת ל־login הגלובלי. ברירת המחדל 12 והטווח 1–24. ערך `CONNECTION LIMIT` ב־PostgreSQL חייב להיות חיובי ובתקרה זו. |
| `RELAY_CLUSTER_EXPIRES_AT`, `RELAY_CLUSTER_STORAGE_BYTES` | תאריך תפוגה מהלוח, עם אזור זמן מפורש, וסף נפח שמוגדר במערכת. |
| `RELAY_CLUSTER_CA_FILE` | אופציונלי לספק PostgreSQL עם CA ייעודי. ברירת המחדל משתמשת ב־certifi. |

### 3. משתמשים וצירוף המחשבים של רז ובן

1. באתר המרכזי היכנסו כמנהל ובחרו **אשכול מחשוב**. רשמו את הפרויקט ב־PostgreSQL. צרו שם מפתח דפדפן אישי לכל משתמש והעניקו הרשאות לפרויקטים המתאימים בלבד. המשתמש מזין את המפתח האישי באתר והוא נשמר בזיכרון הדף למשך ההפעלה. העבירו מפתחות בערוץ פרטי. פעולת רוטציה פוסלת את המפתח הקודם.
2. מאותו מסך יוצרים הזמנה נפרדת לכל מחשב. השתמשו במזהי Worker ברורים, למשל `raz-mac` ו־`ben-laptop`, ובהרשאות למשימות `prompt`, `workflow` או `evaluation` לפי מדיניות בעל המחשב. `fixture` מיועדת לבדיקת קישור. העבירו במאובטח את קוד ההזמנה החד־פעמי, כתובת האתר ומזהה האשכול. מפתח הדפדפן האישי אינו קוד ההזמנה.
3. בכל מחשב התקינו את גרסת Relay המאושרת. ב־macOS או Linux השתמשו ב־`./scripts/setup`; ב־Windows השתמשו ב־WSL2. הגדירו את הערכים הבאים בקובץ המקומי הפרטי או במנהל הסודות שמשמש את המחשב והפעילו `./scripts/start`.

```sh
export RELAY_SHARED_URL='https://REPLACE_WITH_RELAY_ORIGIN'
export RELAY_SHARED_CLUSTER_ID='REPLACE_WITH_CLUSTER_ID'
export RELAY_SHARED_WORKER=1
export RELAY_WORKER_MODELS='REPLACE_WITH_INSTALLED_OLLAMA_MODEL_NAMES'
export RELAY_WORKER_WORKFLOW=1
./scripts/start
```

4. בדפדפן המקומי פתחו **Relay משותפת** והדביקו את קוד ההזמנה. Relay מאמתת את מזהה האשכול, שומרת זהות למחשב ומקימה Worker בהפעלות הבאות. `RELAY_WORKER_MODELS` מכיל רק שמות מותקנים, ויכול להיות שונה לחלוטין בין המחשבים. ברירת המחדל ל־Ollama היא `http://127.0.0.1:11434/v1`. הפעילו `RELAY_WORKER_WORKFLOW=1` רק במחשב שאת בעליו אישרתם למסלול סוכנים מקומי. הגדירו `RELAY_WORKER_EVALUATOR=1` רק במחשב שאושר להרצת הערכות. אין צורך בפורט נכנס או בחיבור ישיר מה־Worker ל־Render. [צירוף מלווה Relay](RABEN_SHARED_RELAY.md#צירוף-המחשב-שלך-והמחשב-של-בן) · [Worker עצמאי לשרת](DISTRIBUTED_RELAY.md#add-a-computer)
5. באתר המרכזי בחרו פרויקט ומחשב, או בחירה אוטומטית. משימות נשמרות גם כשהמחשבים כבויים. לאחר עליית Worker, התור בודק הרשאה, מלאי מודלים ומגבלות. ההתקדמות מציגה שלב עבודה ותוצאה, עם מזהה ה־Worker והמודל. אם העובד איבד את החכירה, רק תוצאה עם חכירה בתוקף מתקבלת.

## ידע, תוצרים והערכות

התור המרכזי מכיר ב־Prompt, ב־Workflow מקומי עם Direct, Specialist או Multi-Agent, בהערכות ובבדיקת Fixture. מסלול ה־Workflow משתמש ב־Relay המקומית עם מצע עבודה זמני, ב־Ollama מקומי ובידע מאומת של הפרויקט אם ביקשתם להתייחס אליו. גישה לטרמינל, Git, מחקר, קבצי פרויקט ובניית אפליקציות נשארת במסלולים המקומיים הקיימים הדורשים הרשאה ובידוד. יש למסור קבצים וארכיונים דרך ערוץ פרויקט נפרד שאישר המפעיל. האתר מקבל טקסט ותקצירי JSON מוגבלים. תוצאות הערכה מוצגות כראיה לאחר סקירה ופרסום של הדוח המסונן. ה־Coordinator שומר גם השערות לשיפור. ניסוי קוד, דירוג על Holdout והחלטת שחרור מבוצעים בתהליך המקומי הקיים עם אישור המפעיל.

## שימוש יומיומי עם Worker עצמאי

1. הפעילו את Ollama במחשב ובדקו `ollama list`. שמרו את ההגדרות ומפתח ה־Worker בקובץ פרטי בהרשאת `0600`. ההגדרות הדרושות הן `RELAY_COORDINATOR_URL`,‏ `RELAY_WORKER_ID`,‏ `RELAY_WORKER_TOKEN` ו־`RELAY_WORKER_MODELS`. אפשר לאפשר תהליכי Relay באמצעות `RELAY_WORKER_WORKFLOW=1` ולהגדיר תקרות באמצעות `RELAY_WORKER_MAX_TOKENS` ו־`RELAY_WORKER_CASE_SECONDS`. ב־Ollama אפשר להגדיר חלון הקשר מפורש, למשל `RELAY_WORKER_CONTEXT_TOKENS=4096`, בהתאם למודל ולחומרה.
2. מהתיקייה של Relay טענו את **קובץ ההגדרות הפרטי שלכם** והפעילו את ה־Worker בטרמינל. ההתקנה האישית יכולה לשמור את הקובץ בתיקייה המקומית `.data/relay-hosted` שמחוץ למעקב Git.

   ```sh
   set -a
   source .data/relay-hosted/worker.env
   set +a
   .venv/bin/python -m relay_cluster.worker
   ```

3. היכנסו לאתר עם מפתח הדפדפן האישי והשתמשו ב־**Relay משותפת**. בחרו את הפרויקט, המחשב והמודל. אפשר לסגור את הדפדפן ולחזור לתוצאה אחרי התחברות מחדש. אם המחשב כובה, חזרו על פקודות ההפעלה. Ollama וה־Worker משתמשים בחיבורים מקומיים ויוצאים בלבד.
4. ה־Worker מנסה לחדש את אותה חכירה בעת תקלה זמנית כל עוד תוקפה ודאי. ניסיון שליחה חוזר עם אותו מזהה בקשה מחזיר את המשימה המקורית. משימות שנשלחות מממשק Vercel מוגבלות לניסיון ביצוע אחד. אם התהליך נהרג אחרי שהתחיל, המשימה יכולה להיכשל בלי תוצאה. מפעילים יכולים להגדיר יותר מניסיון אחד בקריאות API למשימות שמותר להריץ מחדש.
5. ב־Hobby אפשר להפעיל את ה־Worker רק כשצריך. תהליך עצמאי במצב המתנה שולח בדרך כלל שתי בקשות כל 30–37.5 שניות. מצב Companion כולל גם סנכרון כל שלוש שניות, ויש לחשב את התעבורה הכוללת לפני השארתו פעיל מסביב לשעון. [מכסות וצריכה](https://vercel.com/docs/functions/usage-and-pricing)

## גיבוי, מעבר ושדרוג

- ה־Coordinator מציג נפח במסד ומתריע ב־80% ובשבוע האחרון כאשר מוגדר תאריך תפוגה. מסד Free של Render מוגבל ל־1 GB ול־30 יום, ללא גיבויים מנוהלים. הגבול ממשיך לחול גם כשהיישום ב־Vercel. [Render Free](https://render.com/docs/free#free-postgres)
- גבו בעזרת `relay_cluster backup` מהמחשב המפעיל למיקום מוצפן שבשליטתכם. אמתו חותם, תרגלו `relay_cluster restore` למסד זמני, והחילו במסד חדש רק באישור. השחזור שומר מזהה אשכול, ידע, הרשאות ובעלות, ומבטל חכירות ומפתחות מחשב ודפדפן ישנים. הנפיקו הזמנות Worker חדשות וסובבו מפתחות דפדפן אחרי החלפה. [פקודות גיבוי ומעבר](DISTRIBUTED_RELAY.md#backup-restore-and-switch-providers)
- לפני עדכון גרסאות עצרו קבלת משימות חדשות כל עוד יש חכירות פעילות, גבו והפעילו את המיגרציה על יעד מאושר. תנו ל־login את ההרשאות הדרושות לטבלאות חדשות כפי שמוגדר בתיעוד המיגרציה. עדכנו את ה־Coordinator ואז את ה־Workers. בדקו `GET /api/ready`, זהות אשכול ו־Fixture לפני פתיחת התור. החזירו יחד גרסה, סכמה ונתונים תואמים לפי תרגיל השחזור.

## אימות ללא פריסה

```sh
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database \
  .venv/bin/python -m unittest -v tests.test_cluster_process tests.test_control_identity tests.test_control_plane
RELAY_TEST_PG_BIN="$(pg_config --bindir)" .venv/bin/python -m scripts.cluster_test_database --migrate \
  .venv/bin/python -m tests.browser.run --flow control-plane
```

הבדיקות מריצות PostgreSQL זמני, תהליכי Coordinator מתחלפים ושני Workers נפרדים. קטלוגי Ollama ותשובות המודל בבדיקת התהליכים מתוסרטים. נפרד מהם אפשר להתניע את `backend.control_plane:app` ב־Uvicorn על `127.0.0.1` עם `RELAY_CONTROL_ADMIN_TOKEN`, `DATABASE_URL` זמני ו־`RELAY_CLUSTER_LOCAL_DEV=1`. בדיקות פריסה בפועל מול Vercel ו־Render והצטרפות שני המחשבים הפיזיים דורשות אישור וסביבת יעד מתאימה.

לאימות מודל מותקן מקומית, הפעילו במחשב מאושר את Ollama והגדירו `RELAY_CONTROL_MODEL_PROOF` לשם המודל המדויק. הריצו רק את `tests.test_cluster_process.ClusterProcessTests.test_control_plane_with_one_installed_model` באותה פקודת PostgreSQL זמני. הבדיקה שולחת משימת Direct אחת ומאמתת תשובה, זהות מודל ומדידת שימוש.

## Personal learning rollout

Personal learning controls require cluster schema 10 and an explicit Coordinator
scope. For the personal deployment, configure
`RELAY_PERSONAL_LEARNING_PROJECT=relay-personal` and
`RELAY_PERSONAL_LEARNING_WORKER_ID=raz-mac-personal-learning` on the Coordinator.
The built-in pin is the installed `qwen2.5:7b` digest recorded by the Worker.
Use `RELAY_PERSONAL_LEARNING_MODEL_DIGEST` only for an explicitly approved
replacement digest. Existing studies keep the revision and digest in their
registration.

Take and verify a backup before the coordinated release. Apply the additive
migration with the schema owner, then grant the runtime role access to the two
new tables:

```sql
GRANT SELECT, INSERT, UPDATE ON
    relay_cluster.personal_learning_controllers,
    relay_cluster.learning_quota_resets
TO relay_control;
```

Check schema readiness and the project scope after the Coordinator release.
Install the private Mac controller using the existing learning-only Worker
credential and the current study's revision. Verify the Mac's first control poll,
disable learning in the browser, wait for any leased task to settle, and verify
that the managed subprocess exits. Re-enable from the site and confirm it
resumes with the same study registration. Confirm the budget and results before
using the manual reset in production. [Mac installer and quota controls](CONTINUOUS_LEARNING.md#personal-learning-controls-on-mac)
