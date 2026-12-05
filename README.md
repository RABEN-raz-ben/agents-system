# Relay

Relay היא סביבת AI אישית ומבוזרת לעבודה בעברית ובאנגלית. מתחילים ממטרה בשיחה, עוקבים אחר הביצוע והאימות, ויכולים להמשיך לעבוד עם אותם פרויקטים, מקורות ותוצרים. מחשבים מורשים יכולים להצטרף ל־Relay משותפת ולהריץ עבודה עם המודלים שכבר מותקנים אצלם.

מנוע הביצוע מטפל בעבודה היומיומית. מנוע השיפור בוחן דרכי עבודה מול Baseline בתנאים זהים, שומר גם תוצאות שליליות ומבסס שינוי על ראיות. מטרת הלמידה היא להפיק תוצאות טובות יותר מאותם מודלים ומשאבים, גם בשעות שבהן אין שיחות פעילות.

[![Relay validation on main](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/razmazlih/agents-system/actions/workflows/checks.yml)

[התחלה מהירה](#run-locally) · [למידה ממחשב חדש](#local-learning-setup) · [יכולות ואימות](#what-you-can-do) · [ארכיטקטורה](#architecture) · [מנוע השיפור](#continuous-learning) · [חיבור מחשבים](#distributed-workers) · [דוגמאות](#examples) · [פיתוח ומפת קוד](#repository-map) · [מגבלות ומפת דרך](#roadmap)

![שיחה חדשה בממשק Relay בעברית, עם בורר פרויקטים בשדה הכתיבה וקיצור דרך לכלי העבודה](docs/screenshots/new-conversation-he.png)

מסך השיחה בעברית. [תצוגת מובייל](docs/screenshots/new-conversation-mobile-he.png) · [מדריך מלא בעברית](docs/OPERATOR_GUIDE_HE.md) · [English setup and operation](DEPLOYMENT.md)

<a id="run-locally"></a>

## התחלה מהירה

להתקנה מקומית נדרשים Git, דפדפן ו־Python 3.12 עם `venv`. ברירת המחדל היא **Mock** ואפשר לצפות בזרימת העבודה על CPU עם תשובות מדומות.

```sh
git clone https://github.com/razmazlih/agents-system.git
cd agents-system
./scripts/setup
./scripts/start
```

1. פותחים את [Relay המקומית](http://127.0.0.1:8780/) כשהשרת פועל.
2. מעתיקים את הערך של `OPERATOR_TOKEN` מתוך `.env` המקומי לשדה **מפתח גישה**. שמרו את הקובץ פרטי.
3. שולחים ״הצע שלושה צעדים לארגון מסמכי הפרויקט״ ופותחים את **תוכנית ביצוע**. אפשר לחזור לשיחה מהיסטוריית הפרויקט גם אחרי הפעלה מחדש.

בדקו מוכנות מהטרמינל השני בעזרת `.venv/bin/python -m scripts.check_server`. למענה ממודל אמיתי חברו שרת היסק עם מודל מותקן. `ollama list` מציגה את המלאי הקיים. [חיבור Ollama ובדיקת היסק](docs/OPERATOR_GUIDE_HE.md#models) · [התקנה ללא אינטרנט](DEPLOYMENT.md#choose-an-installation)

<a id="server"></a><a id="install-on-a-private-server"></a>

שרת פרטי יכול להריץ את המופע ב־Docker Compose. לפריסה מבוזרת אפשר להפעיל Coordinator נפרד עם PostgreSQL, כולל ב־Vercel, ולצרף מחשבים שמריצים את המודלים. [התקנה בשרת פרטי](SERVER_SETUP.md) · [Vercel ומחשבים מקומיים](docs/VERCEL_CONTROL_PLANE.md)

<a id="local-learning-setup"></a>

## למידה מקומית ממחשב חדש

Relay, מסד הנתונים והמודל רצים על המחשב שלך, בלי Codex ובלי חשבון אצל ספק AI. אחרי התקנה חד־פעמית, `./scripts/learning` מפעילה את סביבת הלמידה ו־**Ctrl+C** מכבה אותה. הפרויקט וההיסטוריה של ההתקנה הזאת נשמרים ב־`.data/learning/` בתיקייה ששכפלת. זהו פרויקט מקומי חדש. לצירוף המחשב לפרויקט שכבר קיים ב־Relay משותפת, השתמשו ב[מדריך לצירוף מחשב](docs/DISTRIBUTED_RELAY.md#add-a-computer).

### 1. מתקינים את הכלים פעם אחת

<details>
<summary><strong>Mac עם Apple Silicon ‏(M1 ומעלה)</strong></summary>

1. בתפריט  → **About This Mac**, בדקו שמותקן macOS 14 ומעלה. פתחו **Terminal** דרך Spotlight.
2. התקינו [Homebrew](https://brew.sh/) והדביקו גם את הפקודות שמופיעות אצלכם תחת **Next steps** בסוף ההתקנה.
3. ב־Terminal הריצו:

   ```sh
   brew install git python@3.12 postgresql@17
   ```

4. התקינו ופתחו את [Ollama ל־Mac](https://ollama.com/download/mac). אם Ollama מציעה להוסיף את הפקודה `ollama` לטרמינל, אשרו. Ollama יכולה להשתמש ב־GPU של שבבי M. [דרישות Ollama ל־macOS](https://docs.ollama.com/macos)

</details>

<details>
<summary><strong>Mac עם Intel</strong></summary>

1. בתפריט  → **About This Mac**, בדקו שמופיע מעבד Intel ושמותקן macOS 14 ומעלה. פתחו **Terminal** דרך Spotlight.
2. הריצו `git --version`. אם macOS מציעה להתקין את כלי שורת הפקודה של Apple, התקינו אותם והריצו שוב.
3. התקינו **Python 3.12** באמצעות מתקין **macOS 64-bit universal2**. פתחו חלון Terminal חדש ובדקו ש־`python3.12 --version` מציג 3.12. [מתקיני Python ל־Mac](https://www.python.org/downloads/macos/)
4. התקינו **PostgreSQL 17** באמצעות מתקין EDB ל־**macOS x86-64**. השאירו את תיקיית ההתקנה `/Library/PostgreSQL/17` ואת רכיב השרת. אם המתקין מבקש ליצור סיסמת PostgreSQL, בחרו סיסמה משלכם. Relay תיצור מסד לימוד נפרד עם מפתח משלה. [מתקיני PostgreSQL ל־Mac](https://www.postgresql.org/download/macosx/)
5. התקינו ופתחו את [Ollama ל־Mac](https://ollama.com/download/mac). אשרו הוספה של הפקודה `ollama` אם תתבקשו. ב־Intel ההיסק רץ על ה־CPU, ולכן כדאי להתחיל עם מודל קטן ורמת **חסכוני**. [דרישות Ollama ל־macOS](https://docs.ollama.com/macos)

</details>

<details>
<summary><strong>Windows עם Ubuntu ב־WSL2</strong></summary>

1. פתחו **PowerShell** מתפריט התחל עם **Run as administrator** והריצו:

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. הפעילו מחדש את Windows אם תתבקשו. פתחו **Ubuntu 24.04** מתפריט התחל וצרו שם משתמש וסיסמה ל־Linux. אפשר לבדוק ב־PowerShell שהעמודה `VERSION` עבור Ubuntu מציגה `2` בעזרת `wsl -l -v`. [התקנת WSL](https://learn.microsoft.com/en-us/windows/wsl/install)
3. מעכשיו מדביקים את הפקודות בחלון **Ubuntu**:

   ```sh
   sudo apt update
   sudo apt install git curl zstd python3.12 python3.12-venv postgresql libpq-dev
   curl -fsSL https://ollama.com/install.sh | sh
   ollama list
   ```

4. אם `ollama list` לא מצליחה להתחבר, הריצו `OLLAMA_NO_CLOUD=1 ollama serve` בחלון Ubuntu נפרד והשאירו אותו פתוח. הריצו את שאר הפקודות בחלון Ubuntu נוסף. [התקנת Ollama ל־Linux](https://docs.ollama.com/linux)

</details>

### 2. מורידים את Relay ומכינים מודל פעם אחת

ב־Mac השתמשו ב־Terminal. ב־Windows השתמשו ב־Ubuntu. העתיקו כל שורה, לחצו Enter והמתינו לסיומה. `cd ~` מעבירה אתכם לתיקיית הבית, וב־Windows שומרת את הפרויקט בתוך מערכת הקבצים של Ubuntu.

```sh
cd ~
git clone --branch codex/local-learning-setup https://github.com/razmazlih/agents-system.git relay-learning
cd relay-learning
python3.12 -m venv .data/learning-venv
.data/learning-venv/bin/python -m pip install -r requirements-cluster.txt
ollama pull qwen2.5:3b
```

הפקודה האחרונה מורידה את משקלי המודל כדי שאפשר יהיה להריץ אותו מקומית. אפשר לוודא שההורדה הסתיימה עם `ollama list` ולחפש שם את `qwen2.5:3b`. אם GitHub דורש התחברות, צריך חשבון עם גישה למאגר.

### 3. מפעילים ומתחילים ללמוד

בכל פעם שרוצים להפעיל, ודאו ש־Ollama רצה והדביקו שורה אחת:

```sh
cd ~/relay-learning && ./scripts/learning
```

1. חכו להודעה `Open Relay` בחלון. פתחו [Relay המקומית](http://127.0.0.1:8790/) בדפדפן. ב־Windows אפשר להשתמש ב־Chrome או Edge של Windows. [גישה מ־Windows לשרת ב־WSL](https://learn.microsoft.com/en-us/windows/wsl/networking)
2. העתיקו מהטרמינל רק את הערך שאחרי `Access key` והדביקו בשדה **מפתח גישה**. שמרו את המפתח אצלכם.
3. פתחו **Relay משותפת**, בחרו את הפרויקט **learning-local** וחכו שהמחשב **local-computer** יופיע. בכרטיס **למידה רציפה** בחרו **חסכוני** ולחצו **התחלת למידה**. להתחלה נוחה, השאירו את **רק כשהמחשב לא בשימוש** כבוי, במיוחד ב־WSL.
4. אפשר לסגור את הדפדפן אחרי שהמחזור הופיע. כל עוד Ollama והפקודה בטרמינל פועלות והמחשב ער, Relay ממשיכה לעבוד. בכרטיס מוצגים זמן עבודה, תוצאות וסיבת המתנה, אם יש.

אם רוצים שהפקודה **תתחיל גם את הלמידה בעצמה**, מוסיפים `--start`:

```sh
cd ~/relay-learning && ./scripts/learning --start
```

הפקודה פותחת מחזור של 15 דקות עבודה ברמת **חסכוני**. אם יש מחזור פעיל היא ממשיכה להפעיל את הסביבה עבורו. מחזור שהושהה מחדשים מהמסך. להפעלה בלי לפתוח דפדפן אפשר להוסיף `--no-browser`.

### 4. עוצרים וממשיכים

- **להשהות למידה** לחצו **השהיה** בכרטיס. **חידוש** ממשיך את המחזור שעדיין בתוקף.
- **לסיים מחזור** לחצו **סיום** בכרטיס.
- **לכבות את הסביבה המקומית** לחצו **Ctrl+C** בחלון שבו הרצתם `./scripts/learning` וחכו להודעת הכיבוי. זה מכבה את ה־Worker, ה־Coordinator ומסד הנתונים המקומי. אפשר לסגור את Ollama בנפרד.
- **להפעיל מחדש** הריצו שוב את אותה פקודה באותה תיקייה. Relay טוענת את ההיסטוריה מהדיסק. מחזור שעדיין בתוקף יכול להמשיך לפי המדיניות שלו. אם המחזור הסתיים, אפשר להתחיל מחזור חדש.

### אם משהו לא עולה

| מה מופיע | מה לבדוק |
| --- | --- |
| `command not found: ollama`, או שאין חיבור ל־Ollama | פתחו את Ollama והקלידו `ollama list`. ב־WSL הריצו את Ollama בתוך Ubuntu. |
| `Model missing` | הריצו `ollama pull qwen2.5:3b` והפעילו שוב. אפשר גם לבחור מודל מקומי שכבר מותקן עם `./scripts/learning --model qwen2.5:7b --profile balanced`, אם יש מספיק זיכרון. |
| אין מחשב כשיר או שמופיעה סיבת המתנה | בחרו **חסכוני**, השאירו את מצב הפעילות הרגיל, חברו לחשמל ופנו זיכרון. זיהוי עומס, זיכרון וסוללה נשאר פעיל. |
| כתובת תפוסה | ודאו שסגרתם הפעלה קודמת ושפורטים `8790` ו־`55480` פנויים. |
| `clean Git checkout` | השתמשו בעותק נקי של המאגר. אפשר לשמור שינויים מקומיים בעותק הקיים ולשכפל מחדש לתיקייה אחרת. |
| `driver_unavailable` | התקינו את PostgreSQL לפי השלבים למערכת שלכם והפעילו דרך `./scripts/learning`, שמגדירה את נתיב הספרייה ב־Mac. |

פירוט על מכסות, מחזורים ושמירת ההתקדמות נמצא ב[מדריך הלמידה הרציפה](docs/CONTINUOUS_LEARNING.md).

<a id="what-you-can-do"></a>

## יכולות ואימות

| יכולת | מה קיים ומה נבדק |
| --- | --- |
| שיחה, תוכנית עבודה ואימות | היסטוריה מתמשכת, תשובות בהזרמה, מצבי ביצוע ותוכנית עם תוצאות הבדיקות. נבדק ב־Chrome בעברית ובאנגלית עם נתוני בדיקה. [תרחישי ממשק](TESTING.md#chat-interface) |
| סוכנים דינמיים | גרף מוגבל עם תפקידים זמניים, תלות, הרצה מקבילית, תנאים ותיקון ממוקד. נבדק עם Fixtures וב־Ollama. בהשוואה אמיתית בת שש משימות שני המסלולים החמיצו את כל ההצלחות המלאות והמסלול האדפטיבי צרך יותר טוקנים. [תוצאות](docs/validation/adaptive-workflow-2026-12-03.md) |
| מחקר וידע | חיפוש לפי הרשאת הפרויקט, הצלבת ממצאים, ציטוטים ותצוגת קטעי מקור. ידע פרטי נשמר עם מקור וגרסה. קיימים מבחני מחקר סינתטיים ותרחישי דפדפן. [אינטגרציות ומקורות](docs/INTEGRATIONS.md#web-and-cited-research) · [ראיות מחקר](docs/RESEARCH_CHECKPOINT.md) |
| כתיבת קוד, יישומים וכלים | עץ מקור מוצמד לגרסה, שינויים מבודדים, הרצות בדיקה, תוצרים ואימוץ לפי הרשאות. תהליכי יישום נבדקו דרך SQLite, HTTP ודפדפן עם ספק מתוסרט. הצלחת פיתוח אוטונומי על משימות מוצר אמיתיות דורשת שער מודל נפרד. [הנדסת תוכנה](docs/REPOSITORY_ENGINEERING.md) · [יישומים מנוהלים](docs/MANAGED_APPLICATIONS.md) |
| Skills, זיכרון ותזמונים | מיומנויות וגרסאות לפי פרויקט, אחזור טקסטואלי או היברידי ועבודה מתוזמנת שניתנת לחידוש. תרחישי הרשאות, שימור וביצוע סינתטי נבדקו בנפרד. [מיומנויות](docs/PROJECT_SKILLS.md) · [ידע](docs/KNOWLEDGE.md) · [תזמון](docs/AUTOMATIONS.md) |
| ניתוב מודלים | בחירה מתוך מלאי והרשאות לפי משימה, זהות וגרסת מודל, חלון הקשר, חומרה ותקציב. Provider מקומי נבדק עם מודל מותקן. [התאמה לחומרה](docs/ADAPTIVE_HARDWARE.md) · [תאימות](MODEL_COMPATIBILITY.md) |
| Coordinator ו־Workers | שני תהליכי Worker נבדקו מול PostgreSQL עם מודלים מתוסרטים. במסלול המארח, Mac אחד השלים משימות Direct עם Ollama. ריצה אחת החזירה תשובה שגויה, וריצה נפרדת החזירה נכון `19 + 8 = 27`. [ראיות תעבורה ו־Worker פיזי](docs/validation/hosted-relay-release-2026-12-03.md) |
| למידה רציפה | פרויקט ו־Worker שהורשו ללמידה יכולים לנהל ניסוי אוטומטי כשהדפדפן סגור. מחזור סינתטי מלא נבדק. במקרה אחד עם `qwen2.5:7b` שני המסלולים לא עברו את הבדיקה. [הפעלה ומגבלות](docs/CONTINUOUS_LEARNING.md) · [אימות והשוואה](docs/validation/continuous-learning-2026-12-03.md) |
| הערכה ושיפור | מעבדה מובנית להשוואה זוגית, קבוצות פיתוח והערכה, ונתיב שמירת לקחים, גרסאות וביטול. המחקרים ההיסטוריים כוללים שיפור נקודתי שנעצר בעקבות רגרסיה. [הערכה דינמית](docs/DYNAMIC_EVALUATION.md) · [ניסויים מבוקרים](docs/GENERAL_IMPROVEMENT.md) |

<a id="architecture"></a>

## ארכיטקטורה

```mermaid
flowchart TD
    UI["ממשק Relay"] --> Local["API מקומי ומנוע ביצוע"]
    UI --> CP["Coordinator משותף"]
    Local --> SQLite[("SQLite פרטי · שיחות, ידע והרשאות")]
    Local --> Gateway["Model Gateway"]
    Local --> Broker["Broker מקומי · כלים ובידוד"]
    CP --> PG[("PostgreSQL · תור, חכירות וראיות משותפות")]
    CP <-->|"HTTPS · זהות מוגבלת"| Worker["Workers מורשים"]
    Worker --> WModel["מודלים מקומיים במחשב העובד"]
    CP <--> Learning["מנוע שיפור · מחקר וניסויים"]
    Learning <--> Lab["המעבדה · הערכה, לקחים וגרסאות"]
```

התקנה אישית כוללת ממשק, API, תזמון מקומי ו־SQLite. שירות הביצוע המקומי אוכף אילו כלים ופרופילי בידוד זמינים. ב־Relay משותפת ה־Coordinator מגיב לבקשות קצרות ושומר התקדמות ב־PostgreSQL. ה־Workers יוזמים חיבור לשרת ומבצעים את העבודה במחשב שלהם. מסדי הנתונים של פרויקטים פרטיים נשארים בהתקנות המקומיות. [פירוט ארכיטקטורה](ARCHITECTURE.md) · [גבולות אמון](SECURITY.md)

### מנוע הביצוע

```mermaid
flowchart TD
    Request["הודעה בפרויקט"] --> Intake["סיווג מטרה, הקשר והרשאות"]
    Intake --> Engine{"בחירת מסלול"}
    Engine --> Direct["מענה ישיר או מומחה"]
    Engine --> Steps["מספר שלבים או גרף אדפטיבי"]
    Direct --> Verify["אימות הפלט והראיות"]
    Steps --> Verify
    Verify --> Save["תשובה והתקדמות שמורות בשיחה"]
```

Relay משתמשת בהקשר השיחה ובמדיניות הפרויקט כדי לבחור מתי להשיב ישירות, לקרוא מקורות או לבנות תוכנית. תוכנית הביצוע מציגה איזה מסלול הופעל ואילו בדיקות נשארו פתוחות. [עבודה בממשק](docs/OPERATOR_GUIDE_HE.md#what-you-can-do)

<details>
<summary>איך נוצר צוות זמני ואיך בוחרים מודל וכלים</summary>

```mermaid
flowchart TD
    Goal["יעד ומגבלות המשימה"] --> Plan["הצעת תפקידים, מטרות ותלויות"]
    Plan --> Compile{"בדיקת גרף ותקציב בקוד"}
    Compile -->|תקין| Schedule["הרצת שלבים זמינים ושמירת תוצרים"]
    Compile -->|נדחה| Fallback["מסלול קיים ומוגבל"]
    Schedule --> Review["איחוד התרומות ובדיקת התוצאה"]
    Fallback --> Review
```

```mermaid
flowchart TD
    Need["סוג משימה, שפה וחלון הקשר"] --> Model{"מודל זמין ותואם לתקציב?"}
    Available["מלאי, מדדי חומרה וזהות מודל"] --> Model
    Model -->|כן| Call["קריאה דרך Model Gateway"]
    Model -->|אין התאמה| Stop["דחייה או חלופה מורשית"]
    Call --> Tool{"כלי רשום ומורשה לפרויקט?"}
    Tool -->|כן| Broker["הפעלת המתאם בהתאם לפרופיל"]
    Tool -->|דורש אישור| Review["ביקורת מפעיל לפני ביצוע"]
```

המודל מציע תפקידים וצעדים. קוד האפליקציה מחליט אילו תלות, פרופיל וכלים מותרים. פרופיל התקציב מגביל קריאות, טוקנים וזמן. [גרף אדפטיבי](docs/ADAPTIVE_WORKFLOW.md) · [ניתוב מודלים וכלים](docs/EXTENDING.md#agents-and-model-selection)

</details>

<a id="continuous-learning"></a><a id="automation"></a>

## מנוע השיפור

מנוע השיפור מנהל עבודה נפרדת משיחות המשתמש. הוא משתמש בראיות שנאספות בהרצות מסודרות כדי לבחור מה לבדוק, להשוות מועמד לגרסת הבסיס ולתעד את ההחלטה. בפרויקט משותף עם למידה מופעלת, Worker מורשה שמציע זמן פנוי מניע את המחזור בבקשות קצרות ל־Coordinator. מסלול הרקע מתחיל באסטרטגיות מקומיות מוגדרות עם מודל וגרסה מוצמדים. ניסויי תצורה, פיתוח תוכנה, אחזור ידע והשוואת מודלים פועלים גם במסלולים נפרדים במעבדה.

```mermaid
flowchart TD
    State["מלאי ומצב מערכת · לקחים ומדידות"] --> Select{"יש ניסוי מתאים ומשאבים?"}
    Select -->|כן| Hypothesis["השערה ותנאי השוואה נעולים"]
    Select -->|אין| Wait["המתנה עד לסבב הבא"]
    Hypothesis --> Queue["שיבוץ עבודה דרך התור"]
    Queue --> Run["הרצת Baseline ומועמד"]
    Run --> Judge["הערכה בלתי תלויה ושערי רגרסיה"]
    Judge --> Record["שמירת החלטה, ראיות ולקחים"]
    Record --> State
    Wait --> State
```

<details>
<summary>מחזור חיים של ניסוי, שחרור ושחזור</summary>

```mermaid
stateDiagram-v2
    state "מועמד להשוואה" as Proposal
    state "המתנה למשאבים" as Queued
    state "הרצה תחת חכירה" as Running
    state "השוואת ראיות" as Grading
    state "נפסל או ממתין לביקורת" as Review
    state "ראיות ולקח נשמרו" as Saved
    [*] --> Proposal
    Proposal --> Queued
    Queued --> Running
    Running --> Grading
    Running --> Queued: ניסיון חוזר במסגרת התקציב
    Running --> Saved: ניסיון אחרון נכשל
    Grading --> Review
    Review --> Saved
```

```mermaid
flowchart TD
    Candidate["מועמד וגרסת Baseline מוצמדות"] --> Pair["בדיקה זוגית על אותה קבוצת משימות"]
    Pair --> Gate{"מבחנים עצמאיים, רגרסיה ותקציב"}
    Gate -->|כשל| Veto["דחייה עם תיעוד הראיה"]
    Gate -->|עבר| Review["החלטה לפי מדיניות שחרור"]
    Review --> Research["Champion של ניסויי הפרויקט"]
    Review --> Operator["ממתין לבחירת מפעיל"]
    Operator --> Research
```

```mermaid
flowchart TD
    Fault["ניתוק, פקיעת חכירה או רגרסיה"] --> Where{"איפה אירע הכשל?"}
    Where -->|הרצה| Fence["פסילת תוצאה מהחכירה הישנה"]
    Fence --> Retry["שיבוץ מחדש כשנותר תקציב"]
    Fence --> Failure["סגירה מתועדת כשאין עוד ניסיונות"]
    Where -->|גרסה מאומצת| Restore["שחזור ה־Champion הקודם של המחקר"]
    Restore --> Audit["רישום הפעולה ובדיקת הגרסה"]
```

</details>

ה־Lab הקיים מפעיל ניסויי אסטרטגיה, ניסויי תצורה, השוואות מודלים ופיילוט הנדסי מוגבל. מבחני פיתוח עוזרים ליצור מועמד. הערכה עצמאית בודקת את ההשוואה, ומבחני רגרסיה יכולים לפסול גם מועמד ששיפר ציון ממוצע. מדדי איכות ומשאבים נשמרים לפי היכולת שנמדדה. כשמדיניות הפרויקט מאפשרת זאת, מועמד בתחום המאושר יכול להפוך ל־Champion של המחקר. קידום או ביטול נרשמים עם גרסה וראיות. שינויי ייצור נשארים במסלול השחרור של המפעיל. במסך הראשי של Relay משותפת, מנהל יכול לבחור רמה ולהתחיל מחזור של 15 דקות פעילות גם כשהמחשב בשימוש, להשהות ולחדש אותו, ולהמשיך ניסוי חלקי במחזור חדש. סינון ראשוני מצמצם את העבודה על מועמדים חלשים. מדיניות ביצוע צרה יכולה לחול על משימות דינמיות מסווגות לאחר אימות עצמאי ואישור מפעיל. [מדיניות ביצוע פעילה](docs/RUNTIME_POLICY.md) · [הפעלה ומדיניות למידה](docs/CONTINUOUS_LEARNING.md) · [תהליך המעבדה](docs/LAB.md)

<details>
<summary>כרטיס הלמידה הרציפה במובייל</summary>

![מחזור למידה שהסתיים, תוצאות ראשוניות והגדרות למחזור הבא](docs/screenshots/continuous-learning-mobile-he.png)

הצילום מציג את ממשק המובייל מול Coordinator ו־PostgreSQL זמני. תשובת המודל בתרחיש זה מסונתזת לצורך הבדיקה. [שחזור הצילום והבדיקה](docs/CONTINUOUS_LEARNING.md#verification)

</details>

<a id="distributed-workers"></a>

## מחשבים מורשים ולמידה מבוזרת

```mermaid
sequenceDiagram
    participant O as מנהל Relay
    participant W as המחשב המצטרף
    participant C as Coordinator
    participant D as PostgreSQL
    O->>C: יוצר הזמנה מוגבלת לפרויקט וסוגי עבודה
    W->>C: מממש הזמנה ומקבל זהות Worker
    W->>C: מדווח מלאי מודלים ויכולות חומרה
    W->>C: מבקש עבודה מתאימה
    C->>D: שומר חכירה וניסיון תואם
    C-->>W: מוסר עבודה עם מגבלות ומזהה חכירה
    W->>C: מחזיר מדדים ותוצאה מוגבלת
    C->>D: שומר תוצאה לאחר בדיקת חכירה וזהות
```

מצרפים מחשב ממסך **Relay משותפת** או דרך Worker עצמאי. מפתח העובד מוגבל לפרויקטים ולסוגי עבודה. מדידת החומרה והמלאי מאפשרת לבדוק CPU, זיכרון, GPU או Unified Memory ותגי מודלים מותקנים. Worker שמגדיר `RELAY_WORKER_LEARNING_PROFILE` יכול להשתתף כשהלמידה מופעלת גם בפרויקט. דרישות העבודה וההרשאות נבדקות לפני חכירה. המחשב מריץ את ההיסק מקומית ויכול לעבוד כשהדפדפן סגור. [צירוף עם Companion](docs/RABEN_SHARED_RELAY.md) · [Worker עצמאי, התאמת חומרה וגיבויים](docs/DISTRIBUTED_RELAY.md#add-a-computer)

| סביבת הפעלה | התאמה וצעד ראשון |
| --- | --- |
| `light` | מחשב חלש או מחשב פעיל ביום־יום. תקרת הפרופיל נמוכה מדרישות הניסוי הרשום הנוכחי, ולכן משימות הרקע האלה ממתינות למחשב מתאים יותר. |
| `balanced` | למידה ברקע על מחשב המשמש גם לעבודה. הניסוי זקוק למודל מותקן עם חלון הקשר של 8,192 טוקנים ומשאבים זמינים. |
| `dedicated` | מחשב שהוקצה למחקר. מדדו את הקיבולת בפועל. הרצות OCI במעבדה ההנדסית דורשות אכיפת משאבים מתאימה. |

[תאימות והערכת קיבולת](HARDWARE_REQUIREMENTS.md) · [בדיקות חומרה](docs/SERVER_ACCEPTANCE.md) · [צילום מסך של לוח האשכול במובייל](docs/screenshots/distributed-relay-mobile-he.png)

### זיכרון, ידע ומיומנויות

```mermaid
flowchart TD
    Input["הודעה שנשמרה, מסמך או לקח מניסוי"] --> Provenance["מקור, גרסה והרשאת פרויקט"]
    Provenance --> Private[("ידע מקומי")]
    Private --> Retrieve["אחזור מורשה לפי משימה"]
    Private --> Export{"רשומה נבחרה לפרסום?"}
    Export -->|אושרה| Shared[("ידע משותף מאומת")]
    Shared --> Retrieve
    Retrieve --> Context["הקשר מסומן לשיחה או למיומנות"]
```

ידע מקומי נשמר לפי פרויקט וכולל מקור וגרסה. פרסום לאשכול מעביר רק רשומות ותמציות מורשות. מיומנויות הן תהליכים בגרסאות שמפעילים פעולות רשומות במסגרת מדיניות הפרויקט. לקח שנשמר מהערכה יכול לתעד תוצאה חיובית, שלילית או בלתי מכרעת. [ידע ואחזור](docs/KNOWLEDGE.md) · [גרסאות מיומנויות](docs/PROJECT_SKILLS.md) · [שיתוף ופרובננס](docs/DISTRIBUTED_RELAY.md#knowledge-synchronization-and-improvement)

<a id="examples"></a><a id="engineering"></a><a id="models"></a><a id="api"></a>

## דוגמאות שימוש

- **מחקר**. שלחו ״מצא מקורות אמינים שמסבירים איך תנועת היבשות נמדדת כיום״. לאחר ההרצה פתחו את שורת **מקורות**, קראו את קטעי המקור והשוו אותם לטענות בתשובה. החיפוש כפוף להרשאות הפרויקט. [מקורות במחשב](docs/screenshots/chat-sources-he.png) · [הרשאות מחקר](docs/INTEGRATIONS.md#web-and-cited-research)
- **סקירת קוד**. חברו מאגר מקומי שאושר לפרויקט ובקשו ״סקור את טיפול השגיאות בנתיב השמירה ובדוק תיקון קטן״. מסך כלי הפרויקט מציג את המקור המוצמד, התיקון, בדיקות ומסלול הביקורת. [הפעלת broker ועבודה עם Git](docs/OPERATOR_GUIDE_HE.md#engineering)
- **השוואת דרכי עבודה**. פתחו את **הערכה דינמית**, בחרו קבוצה קבועה ובחנו Direct מול אסטרטגיה אדפטיבית. השוו מצב ביצוע בפועל, הצלחות מלאות, טוקנים וזמן. [ניסוי אסטרטגיה](docs/DYNAMIC_EVALUATION.md#strategy-experiments)
- **חיבור מתוך קוד**. הפעילו את המופע המקומי ובצעו את דוגמת ה־API עם מפתח מפעיל מתאים. [דוגמת API](docs/OPERATOR_GUIDE_HE.md#api) · [נקודות קצה](docs/EXTENDING.md#api-entry-points)

<details>
<summary>צילומי המסכים של תוכנית ריצה והערכה</summary>

![תוכנית ביצוע פתוחה בשיחת בדיקה בעברית עם תוצאות האימות](docs/screenshots/execution-plan-he.png)

דוגמאות ממסכי Relay עם נתוני בדיקה. [גרף עבודה אדפטיבי](docs/screenshots/adaptive-workflow-he.png) · [הערכה דינמית במובייל](docs/screenshots/dynamic-evaluation-mobile-he.png) · [Coordinator במובייל](docs/screenshots/vercel-control-plane-mobile-he.png)

</details>

<a id="repository-map"></a><a id="reference"></a><a id="checks"></a>

## פיתוח ומפת קוד

| תחום | נקודת ההתחלה |
| --- | --- |
| שיחות, API והתקנה | [`backend/`](backend), [`frontend/`](frontend), [`scripts/setup`](scripts/setup) |
| תכנון, סוכנים, כלים וניתוב | [`orchestration/`](orchestration), [`agents/`](agents), [`tools/`](tools), [`models/`](models) |
| ביצוע תוכנה והרשאות | [`execution/`](execution), [`security/`](security), [`integrations/`](integrations) |
| תזמון, זיכרון ולמידה מקומית | [`automation/`](automation), [`memory/`](memory), [`lab/`](lab) |
| תור מבוזר ו־Workers | [`relay_cluster/`](relay_cluster), [`backend/control_plane.py`](backend/control_plane.py) |
| התקנה והפעלה מקומית של הלמידה | [פקודת הפעלה](scripts/learning), [ניהול תהליכים ומסד מקומי](scripts/local_learning.py) |
| מחזורי למידה, סינון ומדיניות ביצוע | [מחזורים](relay_cluster/learning_sessions.py), [פרוטוקול ניסויים](relay_cluster/learning_protocol.py), [בקרת Worker](relay_cluster/learning_governor.py), [מדיניות ביצוע](relay_cluster/runtime_policy.py), [מסך הלמידה](frontend/cluster-learning.js) |
| בדיקות, CI וראיות | [`tests/`](tests), [בדיקות ב־GitHub](.github/workflows/checks.yml), [`docs/validation/`](docs/validation) |

כדי לתרום, צרו ענף ממוקד, שמרו על תאימות הנתונים ובדקו את השינוי בנקודת הכניסה הרגילה. בדקו מיגרציות על מצב זמני. גרסאות של משקלים, מפתחות, ראיות פרטיות ומבחנים מוגנים נשארים מחוץ ל־Git. [הנחיות למפתחים](AGENTS.md) · [הרחבת המערכת](docs/EXTENDING.md)

```sh
.venv/bin/python -m scripts.test_offline all
```

הבדיקות המלאות דורשות סביבת Linux ותלויות נוספות לפי השער. תרחישי דפדפן, PostgreSQL, OCI ומודלים מותקנים כוללים פקודות ודרישות משלהם. [הוראות בדיקה](TESTING.md#offline-regression) · [תיעוד האימות](docs/NEXT_ITERATION_STATUS.md)

<a id="roadmap"></a>

## אבטחה, מגבלות ומפת דרך

Relay מזהה פעולות מורשות לפי מפתח, תפקיד ופרויקט. כלי פיתוח פועלים דרך פרופיל ביצוע מוגדר. פרסום, שינוי בהרשאות, החלפת קוד הליבה ופריסה לייצור כפופים לביקורת המפעיל. תוצאות מודלים וקלטי רשת נשארים נתונים בלתי מהימנים גם כאשר מקורם ב־Worker מורשה. [אבטחה](SECURITY.md) · [גיבוי ושחזור](BACKUP_AND_RECOVERY.md)

- **קיים**. עבודה בשיחה וב־API, תור מבוזר, מודלים מקומיים, תזמונים, הערכה זוגית, לקחים ולמידת רקע לפרויקטים שהפעילו אותה.
- **נדרש אימות נוסף**. למידה ברקע לאורך זמן על כמה מחשבים פיזיים, שחזור במסד המאוחסן, וראיות הכללה על קבוצות מוגנות רחבות עם אותו מודל ואותו תקציב. מבחני תעבורה וריצה אמיתית קצרה בודקים היבטים שונים של המערכת.
- **בהמשך**. הרחבת ניסויים לתחומי מיומנויות, כלי תוכנה וניתוב עם מדידה עצמאית. התאמת LoRA או Fine-Tuning תיבחן במסגרת חומרה, נתונים והרשאות מתאימים.

[מצב נוכחי](STATUS.md) · [מפת דרך](ROADMAP.md) · [שערי קבלה פתוחים](docs/VALIDATION_BACKLOG.md) · [תיעוד באנגלית](ARCHITECTURE.md) · [עיצוב RABEN](docs/RABEN_BRAND.md)
