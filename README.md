# Relay · סביבת AI אישית

בשיחה במצב אוטומטי, שאלה ציבורית יכולה להפעיל חיפוש מדורג וקריאת מקורות. בתשובה חלקית מופיעים קטעי הראיות והתנאים שעוד דורשים אימות. שאלות ארוכות ושאילתת חיפוש נוספת מוצגות למנהל לביקורת. [הפעלה, תקציבים ותוצאות בדיקה](docs/RESEARCH_CHECKPOINT.md)

Relay מקבל מטרות בעברית ובאנגלית, מנהל שיחות לפי פרויקט ומציג מי ביצע כל שלב, אילו כלים הופעלו ומה אומת. התקנה ראשונה מפעילה ממשק דפדפן, API, מתזמן ומסד SQLite עם ספק **Mock** שמחזיר תשובות מדומות. כך אפשר לבדוק את הכניסה, שליחת המשימות ושמירת התוצאות לפני שבוחרים מודל. לשיחה עם מודל אמיתי מחברים מודל מותקן. לפיתוח ולהפעלת יישומים מחברים גם את שירות הביצוע המקומי (broker).

[התחלה מהירה](#run-locally) · [עבודה בממשק](#what-you-can-do) · [מודלים](#models) · [שרת ו־Compose](#server) · [יישומים ופיתוח](#engineering) · [אוטומציה ומעבדה](#automation) · [API](#api) · [בדיקות ופתרון תקלות](#checks) · [גיבוי ומפת התיעוד](#reference)

English documentation is available for [installation and operation](DEPLOYMENT.md), [the API](docs/EXTENDING.md) and [architecture](ARCHITECTURE.md).

<a id="run-locally"></a>

## התחלה מהירה על המחשב

להתקנה מקומית נדרשים Git, דפדפן ו־Python 3.12 עם `venv`. ב־Ubuntu 24.04 שמות החבילות הם `git`, `python3.12` ו־`python3.12-venv`. ב־macOS אפשר להשתמש ב־Python 3.12 שמותקן עבור ארכיטקטורת המחשב. להפעלה ראשונה ב־Mock מספיק CPU. בהתקנה נדרשת גישה למקור חבילות Python או לתיקייה מקומית עם הגלגלים הנעולים. [התקנה ללא אינטרנט](DEPLOYMENT.md#choose-an-installation)

**1. מורידים ומתקינים.** אם כבר יש עותק של המאגר, נכנסים לתיקייה שלו ומתחילים מ־`./scripts/setup`. כל הפקודות במדריך מורצות משורש המאגר, אלא אם מצוין אחרת.

```sh
git clone https://github.com/RABEN-raz-ben/agents-system.git
cd agents-system
./scripts/setup
./scripts/start
```

ההתקנה יוצרת סביבה מקומית ב־`.venv` וקובץ `.env` פרטי עם שלושה מפתחות גישה שונים. שמרו את המפתחות מחוץ ל־Git, לתמונות מסך ולשיחות עם מודלים. אין צורך להפעיל את הסביבה ידנית. אם הפקודה `python3.12` אינה ב־PATH, אפשר לבחור את המפרש בהתקנה הראשונה באמצעות `PYTHON=/absolute/path/to/python3.12 ./scripts/setup`. הסקריפט `start` מריץ תהליך אחד בחזית ומאזין ב־`127.0.0.1:8780`. השאירו את הטרמינל פתוח.

**2. נכנסים ושולחים הודעה.** פתחו בדפדפן [את Relay המקומי](http://127.0.0.1:8780). פתחו את `.env` בעורך מקומי, העתיקו את **הערך** שבשורת `OPERATOR_TOKEN` לשדה מפתח הגישה ולחצו על **כניסה לסביבת העבודה**. בשיחה החדשה אפשר לשלוח למשל ״הצע שלושה צעדים לארגון מסמכי הפרויקט״. יופיעו הודעת המשתמש, תוכנית הביצוע והתשובה. במצב Mock התשובה מסומנת כהדמיה. חזרו לאותה שיחה מהיסטוריית הפרויקט כדי להמשיך. מפתח הגישה מוחזק בזיכרון הלשונית ונדרש שוב אחרי רענון או יציאה.

| המפתח מתוך `.env` | מתי להשתמש בו |
|---|---|
| `VIEWER_TOKEN` | לצפייה בסטטוס ובתוצאות שהמערכת מאפשרת לקורא ולבדיקת מוכנות. |
| `OPERATOR_TOKEN` | לעבודה היומית, לשיחות, לשליחת משימות ולהפעלת פעולות שאושרו לפרויקט. |
| `ADMIN_TOKEN` | לניהול חיבורים וסודות, אישור פעולות, אימוץ גרסת יישום והפעלת תזמונים. |

**3. בודקים שהשירות עובד.** פתחו טרמינל שני באותה תיקייה והשאירו את השרת פעיל בזמן הבדיקה.

```sh
.venv/bin/python -m scripts.check_server
.venv/bin/python -m scripts.smoke
```

הפקודה הראשונה משתמשת במפתח הצופה ובודקת גישה למסד ולתורים. חפשו `"database": "readable"` ומצב מתזמן מוכן. השנייה יוצרת פרויקט בדיקה סינתטי במופע הנוכחי, מוודאת שניסיון כתיבה של צופה נדחה, ושולחת משימה דרך ה־API ב־Mock. הצלחה כוללת `"status": "completed"`, מזהה `task` וגיבוב `result_sha256`. שמרו את שני הערכים אם תרצו לבדוק התמדה.

מפתחות גישה חדשים נוצרים באורך 32 תווים. שדה הכניסה מתאים את האורך המרבי למפתחות שהוגדרו בשרת כדי לתמוך גם בהתקנות קיימות.

**כניסה מהירה מהמקבוק.** כשהשרת המקומי פועל, הריצו פעם אחת `.venv/bin/python -m scripts.mac_login`. הפקודה פותחת את Chrome ומצמידה את הפרופיל שנפתח ל־Relay. מאותו רגע אפשר לפתוח את [מסך הכניסה המקומי](http://127.0.0.1:8780/) וללחוץ על **מילוי וכניסה** בהרשאת מפעיל. ההגדרה תקפה לפרופיל אחד בכתובת הזאת. צימוד מוצלח של פרופיל אחר מחליף את הקודם. לביטול הגישה מהשרת הריצו `.venv/bin/python -m scripts.mac_login --revoke`.

**פיתוח עם רענון אוטומטי.** הפעילו `./scripts/dev` ופתחו את [Relay המקומי](http://127.0.0.1:8780/). שמירת שינוי בממשק מרעננת את הלשונית. שינוי בקוד השרת מפעיל אותו מחדש ואז מרענן את הדף. מצב הפיתוח משתמש באותן הגדרות ובאותו מסד נתונים כמו `./scripts/start`.

**4. עוצרים וממשיכים.** לחצו Ctrl+C בטרמינל של השרת. להפעלה הבאה מאותה תיקייה מספיקה `./scripts/start`. השיחות והמשימות נשמרות ב־`DATA_DIR`, כברירת מחדל `.data`. כדי לוודא שגם תוכן תוצאת הבדיקה נשמר, הציבו בפקודה את המזהה והגיבוב מהפלט המקורי.

```sh
.venv/bin/python -m scripts.smoke --verify-task TASK_ID --result-sha256 RESULT_SHA256
```

<a id="what-you-can-do"></a>

## עבודה בממשק

| מה רוצים לעשות | איפה מתחילים ואיך רואים את התוצאה |
|---|---|
| לעבוד על מטרה | פותחים **שיחה חדשה** בפרויקט הרצוי. במצב אוטומטי Relay בוחר תשובה ישירה, מומחה או כמה שלבים לפי הבקשה. תפריט **אפשרויות שיחה** מאפשר לבחור עומק ומצב מפורש. פותחים את תוכנית הביצוע ואת סעיף האימות כדי לראות תוצאות, כשל או צורך בביקורת. |
| להמשיך עבודה | חוזרים לשיחה מהסרגל הצדדי ושולחים בקשת המשך. אפשר לעצור ריצה פעילה ולחדש ריצות שתומכות בכך. Enter שולח, Shift+Enter מוסיף שורה. סימון קטע בתשובה מאפשר להגיב אליו בתוך הטיוטה. [דוגמה בעברית](docs/chat-quote-he.png) |
| לשלוח שוב אחרי כשל | ליד השגיאה לוחצים על **שליחה שוב** כדי לנסות שוב עם אותה הודעה. שליחת הודעה חדשה באותה שיחה מסירה מההיסטוריה את ההודעה שנכשלה ואת השגיאה שלה. |
| לבדוק אם הודעה התקבלה אחרי ניתוק | Relay שומר את הטיוטה ובודק את השיחה. אם גם הבדיקה נקטעה, הוא מנסה לקרוא שוב אחרי שנייה. אם נמצאה הודעה תואמת, אפשר לבחור בה או להמשיך לערוך את הטיוטה. |
| לבדוק פרויקט | **כלי עבודה → סביבת עבודה** מציג שיחות, משימות, שימוש במשאבים, אישורים ותוצרים. כלי הפרויקט מציגים מקור מנוהל, בדיקות והורדות לפי יכולות ה־broker המחובר. [סביבת העבודה](docs/validation/phase14/workspace-he.png) |
| לזכור החלטה או מסמך | בוחרים **שמירה בזיכרון** ליד הודעה, או מוסיפים רשומה במסך זיכרון הפרויקט. אפשר לבדוק מקור, גרסה והרשאה לשימוש בהקשר של המודל. זיכרון, מסמכים, אינדוקס מקור וחיפוש היברידי מתועדים במדריך. [זיכרון וידע](docs/KNOWLEDGE.md) |
| לחקור עם מקורות | כתבו למשל ״תמצא לי מקורות על תנועת היבשות״. אם הדף הראשון רק מפנה לפרסום אחר, Relay יכול לעקוב אחרי עד ארבעה קישורים בשתי רמות ולצטט את הפרסום עצמו. אפשר לאשר חיפוש אחד בשיחה, או להפעיל **מעקב אחרי קישורים מתוצאות החיפוש** תחת **אינטגרציות** בפרויקט עם חיפוש אוטומטי. אם הראיות אינן מספיקות, השיחה מציגה קטעים לקריאה. [חיפוש, מקורות והרשאות](docs/INTEGRATIONS.md#web-and-cited-research) |
| להשתמש שוב בתהליך | **תבניות עבודה** למשימות חוזרות, **Skills** להגדרה ולבדיקה של שלבים מורשים בגרסה קבועה, ו־**Scheduled workflows** להרצות רקע. [מיומנויות פרויקט](docs/PROJECT_SKILLS.md) · [תזמון](docs/AUTOMATIONS.md) |

ב־**אפשרויות שיחה** בוחרים מהיר, קל, בינוני, מעמיק או גבוה. ברירת המחדל בינונית. הבקשה ״סקור את הקוד ואז בדוק את התיקון״ יכולה ליצור שני שלבים תלויים, ובקשות בלתי תלויות יכולות לרוץ במקביל בתוך תקציב המשימה. לשאלות פשוטות ניתן לקבל מענה ישיר גם בעומק גבוה. **אימות התוצאה** מציג אילו בדיקות עברו ואילו דורשות בדיקה נוספת. במסכי **שולחן המשימות**, **סוכנים** ו־**תפעול** אפשר לעבור מהשיחה למשימות המנוע, לתפקידי הסוכנים ולמדדי המארח.

הממשק תומך בעברית מימין לשמאל ובאנגלית. השפה והמראה זמינים בהגדרות. בזמן הרצה אפשר לעקוב אחר ההתקדמות ובשיחה רגילה לקרוא טקסט תוך כדי יצירתו. במקרה שגיאה אפשר לעיין בפרטי האבחון ובנוסח המוצע להעתקה ידנית ל־Codex. [תוכנית ביצוע בטלפון](docs/chat-plan-mobile-he.png)

<details>
<summary>כך נראה מסך השיחה הראשון בעברית</summary>

![מסך השיחה החדשה של Relay בעברית](docs/chat-home-he.png)

</details>

<a id="models"></a>

## מעבר מ־Mock למודל מקומי

בהתקנה המקומית Relay פונה לשרת היסק שמפעיל בעל המחשב. הדוגמה משתמשת ב־Ollama ובמודל **שכבר מותקן**. אם Ollama כבר רץ, בדקו את המלאי באמצעות `ollama list`. אם הוא מותקן אך כבוי, הפעילו בטרמינל נפרד `OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 ollama serve` ואז בדקו את הרשימה. רשימה ריקה פירושה שצריך לספק משקלים לפני בדיקת היסק. [Ollama](https://ollama.com/download) · [ייבוא ובחירת משקלים](MODEL_COMPATIBILITY.md)

1. עצרו את Relay לאחר סיום המשימות הפעילות.
2. ערכו את **השורות הקיימות** ב־`.env`. החליפו `qwen2.5:7b` בתג המדויק שהופיע ברשימה. הדוגמה מיועדת למסלול מקומי עם מודל יחיד. משתנים שכבר יוצאו בטרמינל קודמים לערכי הקובץ.

```dotenv
MODEL_PROVIDER=local
MODEL_LOCAL_URL=http://127.0.0.1:11434/v1
MODEL_LOCAL_NAME=qwen2.5:7b
MODEL_LOCAL_MODELS={}
MODEL_LOCAL_CATALOG=
MODEL_ROUTES={}
MODEL_FALLBACK=
```

3. הפעילו שוב `./scripts/start`. בטרמינל השני אפשר כעת להריץ בדיקת היסק אחת עם המודל שאישרתם.

```sh
.venv/bin/python -m scripts.check_server --inference
```

הבדיקה שולחת משימה המבקשת לחבר 12 ו־3, ממתינה לסיום ומוודאת שנרשמו קריאות מקומיות. בדקו בפלט את שם המודל ומספר הקריאות, ואת התשובה הצפויה **15**. לחזרה ל־Mock בהגדרת המודל היחיד משנים `MODEL_PROVIDER=mock` ומפעילים את Relay מחדש. לבחירה לפי תפקיד, קטלוג מודלים, התאמת חלון הקשר והגבלת זיכרון עיינו במדריכי התצורה. [מודלים ומשאבים](MODEL_COMPATIBILITY.md) · [ניתוב לפי תפקיד](docs/EXTENDING.md#agents-and-model-selection)

**ספק חיצוני בתשלום.** בקשה חיצונית מורשית נשלחת מכלי בעלים נפרד בטרמינל. לאחר הגדרה פרטית של כתובת HTTPS, שם מודל, מפתח ותעריפי קלט ופלט, `.venv/bin/python -m scripts.external --max-usd 0.01 --max-output-tokens 256` מציגה את היעד ואת המטען המלא, עם תקרה של 0.01 דולר בדוגמה זו. רק אישור חד־פעמי של בעל המופע שולח את הבקשה. [הפעלה ואישור הוצאה](DEPLOYMENT.md#optional-owner-operations)

### הגדרות שכדאי להכיר

הערכים הבאים הם ברירות המחדל בקובץ הדוגמה של התקנה חדשה. עורכים שורת `KEY=value` אחת לכל משתנה ומפעילים מחדש את המופע לאחר סיום משימות פעילות. הגדרות ה־API, המודל והביצוע מפורטות במקורות שבטבלה. [כל המשתנים בקובץ הדוגמה](.env.example)

| הגדרה | שימוש |
|---|---|
| `TASK_ACTIVE=2`, `TASK_QUEUED=8` | מספר המשימות שיכולות לרוץ במקביל ומספר הממתינות בתור. התחילו עם ערכים שמתאימים לזיכרון המארח. |
| `TASK_TOKENS=24000`, `TASK_TIMEOUT_SECONDS=90`, `MODEL_TIMEOUT_SECONDS=60` | תקציב טוקנים למשימה, מגבלת זמן למשימה וזמן המתנה לקריאת מודל. לשערי הקבלה המתועדים יש תקציבים משלהם. |
| `MODEL_LOCAL_MODELS`, `MODEL_LOCAL_CATALOG`, `MODEL_LOCAL_MAX_MEMORY_MIB` | מיפוי תג לתפקיד או בחירה מתוך קטלוג ששייך למפעיל. ההגדרות נוגעות למודלים שכבר זמינים בשרת ההיסק. [ניתוב ומגבלות](docs/EXTENDING.md#agents-and-model-selection) |
| `MEMORY_EMBED_URL`, `MEMORY_EMBED_MODEL` | אופציונלי לחיפוש היברידי עם מודל הטמעה מקומי מותקן. חיפוש טקסט בסיסי זמין גם בלעדיו. [חיפוש בזיכרון](docs/KNOWLEDGE.md) |

<a id="install-on-a-private-server"></a>
<a id="server"></a>

## Docker Compose ושרת פרטי

**Compose עם Mock.** זהו מסלול חלופי להפעלה המקומית. נדרשים Docker עם תוסף Compose, פורט 8780 פנוי ו־`.env` עם שלושת המפתחות. לאחר `./scripts/setup` הקובץ כבר קיים. בהתקנת Compose חדשה אפשר ליצור אותו בלבד באמצעות `python3.12 -m scripts.config`. בנייה ראשונה דורשת תמונת בסיס ותלויות זמינות.

```sh
docker compose up --build -d --wait app
docker compose ps
docker compose exec -T app python -m scripts.check_server
docker compose exec -T app python -m scripts.smoke
```

נכנסים לאותה כתובת עם המפתח של מופע Compose. עצירה באמצעות `docker compose stop app` והפעלה חוזרת באמצעות `docker compose up -d --wait app` שומרות את הנתונים בכרך `state` של אותו פרויקט Compose. כרך זה נפרד מ־`.data` המקומי. שינוי `RELAY_PORT` משנה את פורט המארח ב־Compose. [הפעלה, יומנים והעברת מצב](DEPLOYMENT.md)

| פריסת מודל | איך מפעילים |
|---|---|
| Ollama ב־Compose | בוחרים פרופיל אחד, `cpu` או `gpu`. מכינים את תמונת השירות ואת המשקלים בכרך `weights`, בודקים מלאי עם `python3 -m scripts.model_admin list --profile cpu` ובוחרים תג עם `switch`. מפעילים את `app` ואת שירות המודל של אותו פרופיל. כתובת שרת ההיסק מנקודת המבט של מכולת האפליקציה היא `http://ollama:11434/v1`. [פקודות CPU ו־GPU לפי סדר](MODEL_COMPATIBILITY.md#stage-and-select-ollama-models) |
| vLLM ב־Compose | מכינים NVIDIA ועותק מקומי מאומת של safetensors עם tokenizer ותבנית שיחה, מבצעים `model_admin stage` ו־`switch` ומפעילים את פרופיל `vllm`. [הכנת vLLM](MODEL_COMPATIBILITY.md#stage-and-select-vllm) |
| שרת Ubuntu 24.04 עם systemd | מעמידים גרסה בדוקה בבעלות root ב־`/opt/relay`. משם `./scripts/server-install --dry-run --profile mock` מציגה את התוכנית. לאחר אישור מנהל שרת, `sudo ./scripts/server-install --apply --profile mock` מתקינה ומפעילה. לבדיקת הסטטוס משתמשים ב־`sudo systemctl status relay-workbench.service`. [מדריך השרת בעברית, כולל עצירה, אתחול ו־NVIDIA](SERVER_SETUP.md) |

לדוגמה, ב־Compose עצמאי עם תמונת CPU מוכנה ותג המודל `qwen2.5:7b` שכבר נמצא בכרך `weights`, מסיימים משימות פעילות ועוברים למודל עם הפקודות הבאות. השתמשו בשם המדויק שמופיע ב־`list`. אחרי העלייה אפשר לבדוק היסק מורשה עם `docker compose exec -T app python -m scripts.check_server --inference`. עצירה מסודרת של הפרופיל נעשית עם `docker compose --profile cpu stop app ollama-cpu`.

```sh
docker compose --profile cpu up -d --pull never --wait ollama-cpu
python3 -m scripts.model_admin list --profile cpu
python3 -m scripts.model_admin switch --profile cpu --model qwen2.5:7b
docker compose --profile cpu up -d --pull never --wait app ollama-cpu
```

לכניסה ממחשב אחר אפשר לפתוח מנהרת SSH בחשבון המורשה, להשאיר את הפקודה רצה ולפתוח בדפדפן המקומי `http://127.0.0.1:18780`. החליפו `user@server` בחשבון ובכתובת השרת שלכם. שירותי המודל נשארים ברשת הפרטית. [בדיקות גישה ופריסה פרטית](docs/SERVER_ACCEPTANCE.md)

```sh
ssh -N -L 127.0.0.1:18780:127.0.0.1:8780 user@server
```

<a id="engineering"></a>

## הפעלת יישומים וכלי פיתוח

ה־broker הוא תהליך מקומי נפרד שמבצע פעולות עבור Relay. בוחרים מסלול לפי סוג העבודה. פריסת Compose הרגילה מפעילה את ליבת המערכת. ההוראות כאן מחברות את ה־broker למופע **מקומי** של Relay דרך Unix socket.

### יישום מנוהל עם מסד נתונים

נדרשים Linux, משתמש רגיל, SQLite עם תמיכת STRICT, מנגנוני פיקוח תהליכים של Linux ומודל מקומי ליצירת התכנון. ה־broker במסלול הזה מפעיל יישום מתיאור מובנה. מסלול זה עצמאי מ־Docker. עבודה ממק אפשרית מול סביבת Linux מאושרת שבה Relay וה־broker רצים יחד. תצוגת היישום צריכה גישה ל־loopback של אותו מארח. [דרישות המארח והגישה](docs/MANAGED_APPLICATIONS.md#start-a-managed-application)

פתחו טרמינל בשורש המאגר והפעילו את ה־broker בחזית.

```sh
umask 077
relay_dir="$HOME/.relay-managed-apps"
install -d -m 700 "$relay_dir"
.venv/bin/python -m execution.broker --managed-apps-only \
  --socket "$relay_dir/relay.sock" --root "$relay_dir/state"
```

לאחר הגדרת המודל המקומי ועצירת מופע Relay הקודם, פתחו טרמינל שני משורש המאגר והפעילו בו את Relay עם אותו שקע.

```sh
RELAY_EXECUTION_SOCKET="$HOME/.relay-managed-apps/relay.sock" ./scripts/start
```

1. בחרו פרויקט, פתחו **אפשרויות שיחה → בחירת מצב ביצוע ידני → יישום מנוהל** ובקשו למשל ״בנה יישום בעברית לניהול ציוד, עם שם פריט, כמות וחיפוש״.
2. בכלי הפרויקט בחנו את המועמד ואת תוצאות הבדיקות. מנהל מאשר אימוץ של הגרסה והפעלתה. פתחו את קישור הגישה ובדקו את ההתנהגות כקורא וכעורך.
3. בקשו שינוי באותה שיחה. בדקו את ההפרש מול הגרסה שאומצה. לפני אימוץ שינוי עוצרים את היישום הפעיל. ניתן לייצא ZIP ולהתקין את המהדורה עם מצב פרטי נפרד. [פעולות, אישורים והתקנת חבילה](docs/MANAGED_APPLICATIONS.md)

### כתיבה ובדיקת קוד מריפו או מאתר

לפיתוח תוכנה כללי נדרש ה־broker המלא, מודל מקומי התומך בפלט JSON, תמונת ביצוע מזוהה לפי `sha256` ומנוע OCI שאוכף את מגבלות המשאבים. במדריך קיימים מסלולי rootless Docker או Podman ב־Linux ו־Docker Desktop במק. במדריך המלא מפורטים בניית התמונה, שליפת המזהה, פקודת הפעלת ה־broker והחיבור ל־Relay. [הקמת סביבת הביצוע המלאה](docs/ENGINEERING.md#start-the-private-runtime)

אם תמונת `relay-execution:phase2` כבר הוכנה לפי המדריך, אלה פקודות ההפעלה עם Docker. בטרמינל אחר מפעילים את Relay עם `RELAY_EXECUTION_SOCKET="$HOME/.relay-execution/relay.sock" ./scripts/start` ועם המודל המקומי שהוגדר קודם. בסיום עוצרים יישומים פעילים, את Relay ואז את ה־broker.

```sh
umask 077
relay_dir="$HOME/.relay-execution"
install -d -m 700 "$relay_dir"
relay_image="$(docker image inspect --format '{{.Id}}' relay-execution:phase2)" && \
  .venv/bin/python -m execution.broker --engine docker --image "$relay_image" \
    --socket "$relay_dir/relay.sock" --root "$relay_dir/state"
```

| משימה | מסלול בממשק | מה בודקים בסוף |
|---|---|---|
| אתר או פרויקט חדש | שיחה במצב **Software engineering** עם דרישות התנהגות מפורשות. | תוצאות בנייה ובדיקות, בדיקת Chromium, ZIP ותצוגה מקומית לאתר סטטי. [פיתוח תוכנה](docs/ENGINEERING.md) |
| תיקון פרויקט Python קיים | מייבאים מקור מנוהל ובוחרים **Repository engineering**. ניתן להגביל נתיבים מותרים לעריכה. | הכשל המקורי, הבדיקות הקבועות, ההפרש והחלטת המנהל על אימוץ או חזרה. [עבודה על ריפו](docs/REPOSITORY_ENGINEERING.md) |
| פקודות פיתוח ותלויות | בכלי הפרויקט פותחים **Development environment**, בודקים את קובץ הנעילה ובוחרים פעולה נתמכת. | פלט build/test/lint, והתאמה לגיבוב של תלות שאושרה. [סביבות פיתוח](docs/DEVELOPMENT_ENVIRONMENTS.md) |

<a id="automation"></a>

## חיבורים, אוטומציות ומעבדת שיפור

| רכיב | הפעלה | בקרה ותוצאה |
|---|---|---|
| מחקר, GitHub, שירות HTTP ו־MCP | מנהל פותח **Integrations** בפרויקט, בוחר חיבור, מגדיר יעד והרשאות, מזין אישורים אם נדרשים ומפעיל אותו. ב־MCP מבצעים גילוי ואז בוחרים את הכלים והסכמות שנבדקו. | בודקים יעד וארגומנטים לפני אישור פעולה. דוח מחקר שומר מקורות וציטוטים בספריית הפרויקט. [חיבורים](docs/INTEGRATIONS.md) · [הגדרת MCP](docs/MCP.md) |
| מיומנות חוזרת | ב־**Skills** יוצרים טיוטה, מגדירים שלבים, קלטים ודוגמאות, בודקים ומפעילים את הגרסה המדויקת. | מפעיל יכול להריץ גרסה מאושרת בפרויקט. לוח זמנים יכול להצמיד את אותה גרסה. [מחזור החיים של מיומנות](docs/PROJECT_SKILLS.md) |
| משימה מתוזמנת | ב־**Scheduled workflows** בוחרים פרויקט, הוראה, טריגר ואזור זמן כגון `Asia/Jerusalem`. מנהל בודק ומפעיל את ההגדרה ואת מתג התזמון הכללי. מופע חדש או משוחזר מתחיל עם שיגור כבוי. | משאירים את שירות Relay פעיל. בודקים מועד הריצה הבאה, היסטוריית צעדים והתראות. `RELAY_AUTOMATIONS_DISABLED=1` משהה שיגור ברמת המארח. [לוחות זמנים, אירועים וביטול](docs/AUTOMATIONS.md) |
| מעבדת שיפור | המעבדה רצה ב־CLI נפרד. מתחילים ב־`.venv/bin/python -m lab --help`. לבדיקת תכנון וניתוב מקומית משתמשים בפקודה `.venv/bin/python -m lab --home "$lab_home" investigate` אחרי הגדרת `lab_home="$(mktemp -d)"` לניסוי זמני. תזמון ניסויים דורש `RELAY_LAB_OUTBOX` ו־worker נפרד. | למנהל אפשר להציג בדשבורד סיכום קריאה בלבד באמצעות `export-reviews` ו־`RELAY_LAB_REVIEW_FILE`. בדיקה, אישור שחרור וחזרה לגרסה קודמת מבוצעים בנפרד. [הפעלה וניסויים](docs/LAB.md) · [שיפור מבוקר](docs/GENERAL_IMPROVEMENT.md) |

<a id="api"></a>

## שימוש ב־API

הממשק והלקוחות המקומיים משתמשים באותו API. `GET /healthz` בודק שהתהליך חי. `GET /api/readiness` בודק את המסד והמתזמן עם מפתח גישה. `GET /api/schema` מחזיר את סכמת OpenAPI העדכנית לאחר הזדהות. הדוגמה קוראת את המפתח המקומי בלי להדפיס אותו ומציגה רק את תפקיד המשתמש וספק המודל הפעיל.

```sh
.venv/bin/python - <<'PY'
import os
import httpx
from scripts.config import load_env

load_env()
with httpx.Client(base_url="http://127.0.0.1:8780", trust_env=False, timeout=5,
                  headers={"Authorization": "Bearer " + os.environ["OPERATOR_TOKEN"]}) as client:
    session = client.get("/api/session").raise_for_status().json()
    print(session["role"], session["models"]["provider"])
PY
```

בהתקנה ראשונה הפלט הצפוי הוא `operator mock`. לשיחה תכנותית יוצרים פרויקט ב־`POST /api/projects`, פותחים שיחה ב־`POST /api/projects/{project}/conversations` ושולחים בקשה ל־`POST /api/projects/{project}/conversations/{conversation}/messages`. שומרים את מזהה הריצה שהוחזר ועוקבים אחר `/runs/{id}` ו־`/runs/{id}/events` תחת אותה שיחה. מסלול המשימות הוותיק זמין גם ב־`/api/tasks`. [נקודות קצה, הרשאות ודוגמת לקוח](docs/EXTENDING.md#api-entry-points)

<a id="checks"></a>

## בדיקות ופתרון תקלות

אחרי `./scripts/setup`, כל קומיט מקומי נבדק בעותק זמני של הגרסה שנשמרה ב־Git. ב־Linux רצות בדיקות היחידה והאינטגרציה, וב־macOS רצות בדיקות היחידה. ב־GitHub Actions נבדקים גם קומיטי ביניים בדחיפה משותפת, ועל הגרסה האחרונה רצות גם בדיקות דפדפן, התקנה ושחזור ב־Compose. [הפעלה חוזרת ושילוב עם Git hooks קיימים](TESTING.md#per-commit-checks)

| מה רואים | איך בודקים ומה עושים |
|---|---|
| כתובת הדפדפן לא נפתחת | בדקו שהטרמינל של `scripts/start` עדיין רץ, או ש־`docker compose ps` מציג `app` בריא. נסו `curl --fail http://127.0.0.1:8780/healthz`. שגיאת פורט תפוס מצריכה לבדוק אם כבר פועל מופע אחר. |
| המפתח נדחה או הפעולה מחזירה 403 | ודאו שזהו הערך מהמפתח של המופע שאליו התחברתם. למשימות נדרש מפעיל, ולאישורי אימוץ וניהול נדרש מנהל. אם קובץ ההגדרות פתוח מדי, `./scripts/setup` מחזירה הרשאות בעלים ושומרת את המפתחות התקינים הקיימים. |
| התשובה מסומנת Mock אחרי שינוי תצורה | בדקו את `/api/session` בדוגמה למעלה, משתני `MODEL_*` שיוצאו בטרמינל ואת קובץ `.env` של המופע הפעיל. הפעילו מחדש את התהליך. ב־Compose יש לעדכן את תצורת השירות עם `docker compose up -d --wait app`. |
| `endpoint_unavailable` או `model_missing` | במבחן ה־CRM בדקו את שרת Ollama, הפורט והתג המדויק ב־`ollama list`. בתוך מכולה `127.0.0.1` הוא המכולה עצמה. שער ה־CRM פונה ל־Ollama ב־loopback של המארח שעליו השער רץ. |
| כלי פיתוח חסרים או `broker_unavailable` | ודאו שה־broker רץ, ששני התהליכים באותו חשבון וש־`RELAY_EXECUTION_SOCKET` ב־Relay תואם לנתיב `--socket` של ה־broker. בדקו שהפרופיל שנבחר תומך בסוג העבודה ושהמארח אוכף את דרישות הבידוד שלו. |
| HTTP 429 או 503 | 429 יכול לציין תור מלא או מגבלת קצב. בדקו עומס והמתינו לפני ניסיון נוסף. ב־503 בדקו מוכנות, מקום פנוי ואת הרכיב המדווח. יומני השרת זמינים בטרמינל, ב־`docker compose logs --tail 80 app` או ב־`journalctl -u relay-workbench.service`. |

**בדיקות למפתח.** בדיקות היחידה פועלות גם ב־macOS. לסדרת האינטגרציה המלאה נדרש משתמש רגיל ב־Linux, משום שהבדיקות מפעילות תהליכים עם מגבלות ליבה. ב־Mac עם Docker Desktop ותמונת בדיקות מקומית אפשר להריץ את שתי הסדרות יחד באמצעות `./scripts/test_offline_linux IMAGE`. [דרישות תמונת הבדיקות](TESTING.md#local-linux-validation-on-macos) בדיקת דפדפן ממשית דורשת גם Node 20 ומעלה, Chromium וגרסאות Playwright המקובעות במאגר. הוראות ההתקנה וההרצה של בדיקות הדפדפן, המכולות והמודלים מופיעות במדריך הבדיקות. [כל מסלולי הבדיקה](TESTING.md) · [בדיקות דפדפן](TESTING.md#repeatable-chrome-e2e)

```sh
.venv/bin/python -m scripts.test_offline unit
.venv/bin/python -m scripts.test_offline integration
```

**בדיקת מוכנות ל־CRM בלי להפעיל מודל.** על מארח היעד השתמשו בתג המותקן ובנתיב ל־`playwright-cli` המקובע. הדוגמה משתמשת בכלי שב־PATH ושומרת דוח בתיקייה פרטית חדשה.

```sh
run_dir="$(mktemp -d)"
.venv/bin/python -m scripts.accept_managed_crm --preflight --attempts 1 \
  --model qwen2.5:7b --endpoint http://127.0.0.1:11434/v1 \
  --cli playwright-cli --output "$run_dir/readiness.json"
```

`READY` פירושו שהתנאים לניסיון מורשה התקיימו. `BLOCKED` מפנה אל `readiness.blockers` בקבלה. אימות יצירת CRM מחייב ניסיון נפרד בהסכמת המפעיל, עם אותו digest, שתי בקשות בעברית ובדיקה עצמאית של התוצרים. בנקודת הבדיקה המתועדת פעלו דפדפן ושירות אמיתי עם תכנון מתוסרט. שער המודל האמיתי נחסם לפני שיגור משום ש־Ollama לא ענה ביעד שנבחר. המארח שנבדק היה Linux x86_64. יש תצורה מתועדת ל־macOS ולהיסק מקומי ב־Apple Silicon, ובדיקות נפרדות נדרשות לחומרת היעד. [פקודת הניסיון המורשה](docs/MODEL_EVALUATION.md#reproduce-a-managed-crm-acceptance-profile) · [תוצאות הבדיקות והקבלות](docs/NEXT_ITERATION_STATUS.md)

<a id="repository-map"></a>
<a id="reference"></a>

## נתונים, גיבוי ומפת התיעוד

מופע מקומי שומר את ההגדרות והמפתחות ב־`.env` ואת מסד הנתונים וקובצי העבודה ב־`DATA_DIR`. ה־broker שומר יישומים, רשומות ומקור מנוהל בתיקיית `--root` משלו. למעבדה יש `--home` נפרד. מריצים תהליך Relay אחד לכל ספריית נתונים. לפני העברה או שדרוג עוצרים שיגור ועבודות פעילות, עוצרים את השירותים הרלוונטיים, יוצרים גיבוי ובודקים שחזור ליעד חדש. כאשר יש broker נדרשת נקודת שחזור משותפת לו ולליבה. מפתחות, כספת אישורים, משקלים ותמונות ביצוע דורשים שמירה או הכנה נפרדת. [גיבוי ושחזור לפי תצורה](BACKUP_AND_RECOVERY.md) · [העברה וחזרה לגרסה קודמת](MIGRATION_GUIDE.md) · [התאוששות מאסון](DISASTER_RECOVERY.md)

לדוגמה, כדי לגבות ליבה מקומית עם `DATA_DIR=.data`, סיימו את המשימות ועצרו את Relay. בחרו תיקיית יעד פרטית חדשה, רצוי על אמצעי אחסון עצמאי, והריצו את שתי הפקודות. כלי השחזור מיועד ליעד חדש. לשרת Compose, למופע עם broker ולמעבדה יש פקודות ייעודיות במדריך הגיבוי.

```sh
umask 077
snapshot="$HOME/relay-backups/relay-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$HOME/relay-backups"
.venv/bin/python -m scripts.archive backup .data "$snapshot"
.venv/bin/python -m scripts.archive verify "$snapshot"
```

| נושא | היכן נמצא המימוש | תיעוד |
|---|---|---|
| ממשק, API, תכנון והרשאות | `frontend/`, `backend/`, `orchestration/`, `agents/`, `security/` | [ארכיטקטורה](ARCHITECTURE.md) · [API והרחבות](docs/EXTENDING.md) · [אבטחה](SECURITY.md) |
| מודלים, תקציבים ומדידה | `models/`, `monitoring/`, `scripts/model_admin.py` | [תאימות מודלים](MODEL_COMPATIBILITY.md) · [חומרה](HARDWARE_REQUIREMENTS.md) · [מדדי איכות וקיבולת](BENCHMARK_GUIDE.md) |
| כלים, בידוד ואחסון | `execution/`, `tools/`, `memory/` | [גבולות האמון](docs/THREAT_MODEL.md) · [סביבת ביצוע](docs/ENGINEERING.md) · [ידע פרויקט](docs/KNOWLEDGE.md) |
| חיבורים, תזמון וניסויים | `integrations/`, `automation/`, `lab/` | [חיבורים](docs/INTEGRATIONS.md) · [תזמונים](docs/AUTOMATIONS.md) · [מעבדה](docs/LAB.md) |
| התקנה ותפעול | `scripts/`, `compose.yaml`, `infrastructure/` | [מדריך תפעול](DEPLOYMENT.md) · [התקנת שרת](SERVER_SETUP.md) · [בדיקות קבלה למארח](docs/SERVER_ACCEPTANCE.md) |
| מצב ופיתוח עתידי | `tests/`, `docs/validation/` | [מצב המערכת](STATUS.md) · [חזון](VISION.md) · [מפת דרכים](ROADMAP.md) · [משימות פתוחות](TASKS.md) · [החלטות](DECISIONS.md) · [ביקורת](AUDIT_REPORT.md) |
