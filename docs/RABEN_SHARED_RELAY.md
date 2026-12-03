# חיבור לסביבת Relay המשותפת של RABEN

לארכיטקטורה עם האתר המרכזי ב־Vercel השתמשו ב[הוראות ההפעלה והצירוף של ה־Coordinator ב־Vercel](VERCEL_CONTROL_PLANE.md). הדף הנוכחי מתאר גם אירוח עצמאי.

Coordinator אחד מחזיק את פרטי הגישה למסד PostgreSQL הקיים בפרנקפורט. כל מחשב שומר את סביבת העבודה האישית ב־SQLite ומצטרף לאותו אשכול דרך HTTPS. PostgreSQL מחזיק הרשאות, משימות, ידע שנבחר לשיתוף, לקחים מאומתים ותוצאות שהמנהל אישר.

## הפעלת ה־Coordinator

1. במסך המסד הקיים ב־Render, פתחו **Connect**. בחרו בכתובת שמתאימה למיקום ה־Coordinator.
2. שמרו את הכתובת המלאה ב־`DATABASE_URL` במנהל הסודות של ה־Coordinator בלבד. בהפעלה ידנית אפשר לטעון קובץ פרטי מחוץ למאגר עם הרשאות לבעלים בלבד. הגדירו `RELAY_CLUSTER_ENABLED=1`, את `RELAY_CLUSTER_EXPECTED_DB_HOST` לשם המארח שבחרתם, ואת `RELAY_CLUSTER_EXPECTED_DB_NAME` לשם המסד ב־Render. שתי ההגדרות מונעות התחברות מקרית ליעד אחר.
3. בהפעלה מחוץ לרשת Render השתמשו ב־**External Database URL** וב־`RELAY_CLUSTER_DB_TRANSPORT=external`. Relay מאמתת את שם השרת ותעודתו באמצעות `verify-full`. בשירות מתאים בתוך Render באותו חשבון ובאזור Frankfurt, השתמשו ב־**Internal Database URL** וב־`RELAY_CLUSTER_DB_TRANSPORT=render-private`. הפרופיל הפנימי מחייב שם פנימי מוצמד ו־TLS במצב `require`, בהתאם לתעודה הפנימית של Render. [אפשרויות החיבור ותעודות Render](https://render.com/docs/postgresql-creating-connecting#connect-to-your-database)

```sh
./scripts/setup
.venv/bin/python -m pip install -r requirements-cluster.txt
.venv/bin/python -m relay_cluster probe
```

`probe` בודקת חיבור ומצב TLS בתוך טרנזקציה לקריאה בלבד ומדווחת על הסכמה ומזהה האשכול אם הם קיימים. אחרי אישור מפורש להחלת הסכמה במסד הקיים, הפעילו פעם אחת עם חשבון בעל הסכמה.

```sh
.venv/bin/python -m relay_cluster migrate
.venv/bin/python -m relay_cluster ready
.venv/bin/python -m relay_cluster probe
```

להפעלה ישירה ב־HTTPS, ספקו תעודה התואמת לשם המארח וקובץ מפתח מחוץ למאגר.

```sh
.venv/bin/python -m uvicorn backend.app:create_app --factory --host 0.0.0.0 --port 8780 \
  --workers 1 --no-access-log --no-proxy-headers \
  --ssl-certfile /secure/fullchain.pem --ssl-keyfile /secure/server.key
```

מאחורי פרוקסי בשליטתכם אפשר לסיים TLS בפרוקסי ולהפעיל את Uvicorn על loopback עם `--proxy-headers --forwarded-allow-ips 127.0.0.1,::1` עבור פרוקסי מקומי. בשירות מנוהל הגדירו רק את כתובות הפרוקסי המהימנות של סביבת ההפעלה. מסרו למחשבים המצטרפים את כתובת ה־HTTPS של ה־Coordinator.

למסלול החינמי הגדירו `RELAY_CLUSTER_EXPIRES_AT` לפי תאריך התפוגה ב־Render עם אזור זמן מפורש. הלוח מציג נפח, התראת תפוגה ומועד גיבוי. המסלול החינמי מספק 1GB ותוקף של 30 יום, ללא גיבויים מנוהלים. [Render Free](https://render.com/docs/free#free-postgres) · [גיבוי מוצפן, שחזור והחלפת מסד](DISTRIBUTED_RELAY.md#backup-restore-and-switch-providers)

## צירוף המחשב שלך והמחשב של בן

1. ב־Coordinator פתחו **כלי עבודה → אשכול מחשוב** עם הרשאת מנהל. הפעילו שיתוף לפרויקטים המתאימים והנפיקו הזמנה לכל מחשב עם מזהה חבר ומזהה Worker ייחודיים, לדוגמה `raz` ו־`raz-mac`, או `ben` ו־`ben-laptop`. בחרו פרויקטים והרשאות שליחה ושיתוף לפי הצורך. מסרו את הקוד בערוץ פרטי. ההזמנה תקפה 30 דקות.
2. בכל מחשב התקינו את אותה גרסת Relay. השתמשו בתיקיית הנתונים ובמפתח המנהל המקומיים שלו. הגדירו את כתובת ה־Coordinator ואת מזהה האשכול שמופיע בלוח. הוסיפו את שמות מודלי Ollama שמותקנים ומורשים במחשב הזה.

```sh
export RELAY_SHARED_URL='https://REPLACE_WITH_COORDINATOR_ORIGIN'
export RELAY_SHARED_CLUSTER_ID='REPLACE_WITH_CLUSTER_ID'
export RELAY_SHARED_WORKER=1
export RELAY_WORKER_MODELS='REPLACE_WITH_INSTALLED_MODEL_NAMES'
./scripts/start
```

החליפו את ערכי הדוגמה ושמרו אותם ב־`.env` המקומי של Relay או במנהל הסודות שטוען אותם בכל הפעלה. ב־Windows אפשר להשתמש בהתקנה דרך WSL2. להתקנה שמשמשת לעיון ולשיתוף בלבד הגדירו `RELAY_SHARED_WORKER=0`. `DATABASE_URL` נשאר בסביבת ה־Coordinator.

3. בכל אחד מהמחשבים פתחו **כלי עבודה → Relay משותפת**, בדקו את הכתובת ומזהה האשכול והזינו את הקוד. Relay יוצרת מפתחות נפרדים למשתמש ולעובד ושומרת אותם בכספת המקומית, בספרייה נגישה לבעלים בלבד. במצב **מחובר** יוצגו הפרויקטים המורשים. ה־Worker ידווח ללוח המרכזי על המודלים, החומרה והזמינות.
4. צרפו את השרת העתידי ומחשבים נוספים באותו מסלול, עם הזמנה ומגבלות ייחודיות. אם השרת מחליף את ה־Coordinator, העבירו אליו את האשכול לפי מסלול השחזור והפעילו סמכות מרכזית אחת בכל רגע.

[מסך הזמנות למנהל](screenshots/raben-shared-administrator-he.png) · [מסך Relay משותפת במחשב מצטרף](screenshots/raben-shared-companion-he.png)

## שיתוף, ניתוק וביטול גישה

ניתן לשתף רשומות מקומיות שנבחרו ידנית. הלוח המשותף מציג ידע, משימות ותוצאות הערכה לפי ההרשאות. הגדירו `RELAY_SHARED_LAB_HOME` כדי לבחור גם הרצת Dynamic Evaluation מקומית לשיתוף. המנהל בודק ומאשר את תקציר ההערכה לפי חתימתו. לקח מאומת זמין למשימות בפרויקט שהותר ל־Worker.

בעת ניתוק, העבודה הפרטית ב־SQLite ממשיכה ורשומות שנבחרו לשיתוף נשמרות בתור פרטי. תפיסה ושליחה של משימות משותפות מחייבות חיבור. לפני שידור חוזר Relay מאמתת את מזהה האשכול, והתור נשאר קשור לחברות המקורית גם אחרי הצטרפות בזהות אחרת.

שלילת חברות פוסלת גם את מפתח ה־Worker ואת החכירות שלו. שחזור גיבוי שומר על מזהה האשכול ועל המידע המשותף, ומבטל הזמנות ומפתחות של חברים ששוחזרו. אחרי המעבר הנפיקו הזמנות חדשות עם מזהים ייחודיים, לדוגמה `raz-v2` ו־`raz-mac-v2`. עבודה שהייתה בחכירה מקבלת סטטוס לא ודאי לבדיקה. [העברות, הרשאות ושחזור](DISTRIBUTED_RELAY.md)
