# ביקורת טכנית עצמאית · Relay

## Current Cloud review

Phase 14 inspected current ingress, scheduler defaults, broker isolation, SQLite recovery, returned model identity, integration approval bindings, browser roles and the management surface. The Phase 7 records below describe an earlier revision and machine. [Phase 14 security findings](SECURITY.md) · [Current capability matrix](docs/PHASE14_ACCEPTANCE.md)

## Phase 7 platform audit · 1 December 2026

Reviewed the Phase 6 baseline `6c9e873` as an integrated, single-owner deployment. Work covered browser and application APIs, task and conversation schedulers, SQLite and archives, broker operation and isolation, model routing, network and MCP permissions, deployment profiles and the separate improvement lab. Findings came from independent module reviews, reproduced defects and tests on new disposable state. Model inference used installed Apple Silicon Ollama weights. Browser acceptance used Google Chrome for the console and isolated Chromium for generated applications. The Docker Desktop VM supplied Linux ARM64 execution. [Final matrix](docs/PLATFORM_ACCEPTANCE.md) · [Reproduction commands](TESTING.md)

| Priority | Finding | Disposition |
|---|---|---|
| High before enabling vLLM | The optional vLLM 0.28.0 pin matched 19 reviewed records, four high. | Changed to the published immutable 0.32.0 manifest. Target image inventory and CUDA/runtime testing remain release gates. |
| Medium | A disconnected broker client could retain a queue slot or start later. Active disconnect also allowed the slot to be released before the job cleaned up. | Watch for disconnect through admission and await worker cleanup before reusing the slot. Real Unix socket regression reproduced the issue on the baseline and passed after correction. |
| Medium | Image/bootstrap pip and the development installer were behind published fixes. | Hash-pin pip 26.2, rebuild both ARM64 images, and exercise real offline wheel installation. Automated advisory matches are scoped to the inventoried versions. |
| Medium | Incomplete generated source consumed multiple verification rounds on a small website request. | Validate the source manifest before build and permit a bounded per-file fallback for a small new project. Real Qwen 14B completed the static acceptance. Preserve the unsuccessful 7B and dynamic attempts when reviewing model quality. |
| Medium | A valid Python extra named `dependencies` replaced the package's required dependency group in the inventory. | Preserve both groups. A test failed on the original module and passed against the reviewed patch in a separate Git worktree and actual OCI job. [PyPA specification](https://packaging.python.org/en/latest/specifications/pyproject-toml/#dependencies-optional-dependencies) |
| Medium | Restore instructions could start the rehearsal without holding automations. Archive publication also omitted directory synchronization. | Document the hold at startup and flush directories in publication. Native schema rollback and clean Compose volume restore passed with held automation. |
| Low | Browser boolean attributes could lose ARIA state. | Return explicit ARIA boolean values. Chrome verified navigation to the exact project task from the workspace. |

The evidence supports a supervised private deployment rehearsal. Production acceptance remains gated on the exact Ubuntu host and kernel, rootless broker, patched inference runtime, approved and revoked remote devices, separate backup media and sustained target measurements. Dependencies and OS advisories were reviewed on the actual local artifacts. An unavailable target or third-party service keeps its matrix row open. [Threat model and advisory inventory](docs/THREAT_MODEL.md) · [Server runbook](docs/SERVER_ACCEPTANCE.md)

## מעקב M9 לאחר המסירה · 30 בנובמבר 2026

בנייה נקייה ללא מטמון עברה ב־Linux ARM64 וב־AMD64 באמולציה. שש חבילות PAM,‏ libzstd ו־zlib נבדקות מול גרסאות התיקון המינימליות. Docker מקבל גרסאות חדשות יותר מהמאגר החתום, ולכן הוצאת גרסה ישנה מהמאגר אינה משביתה את תהליך הבנייה. דיגסט תמונת הבסיס נשאר קבוע.

השווינו את 73 צמדי שם וגרסת חבילת המקור בכל ארכיטקטורה מול נתוני Bookworm. התקבלו אותם צמדים ואותן **170 רשומות ב־31 חבילות מקור**. מתוכן 168 פתוחות ושתיים במצב לא מוכרע. הדחיפות טרם נקבעה ל־121 רשומות, 48 מסווגות `unimportant` ואחת `low`. השוואת 1,095 גרסאות תיקון באמצעות `dpkg --compare-versions` לא מצאה גרסת תיקון רשומה חדשה יותר לגרסאות המותקנות. שיטת הספירה כאן מבוססת על סטטוס במעקב Debian, והמדידה ההיסטורית בהמשך מבוססת על התאמות OSV. [נתוני Debian](https://security-tracker.debian.org/tracker/data/json) · [אימות מאגרי APT](https://manpages.debian.org/bookworm/apt/apt-secure.8.en.html)

הממצא היחיד שסווג `low` עוסק בהפעלת `chroot` עם משתמש אחר. תהליך היישום פועל כמשתמש ללא הרשאות, ללא capabilities וללא מסוף, ואין מסלול יישום שמפעיל `chroot`. ב־SQLite נבדקו גבולות החשיפה של SQL מוגדר מראש והיעדר טבלאות FTS בתבנית מסד הייצור. שחזור מסד הוא פעולה מנהלית ממקור מהימן. הערכת החשיפה המלאה ליתר הספריות, לתמונות ההסקה ולליבת המארח נשארת פתוחה. [רישום הממצא ב־Debian](https://security-tracker.debian.org/tracker/CVE-2016-2781) · [תבנית מסד היישום](memory/schema.sql)

## הביקורת המקורית

30 בנובמבר 2026 · ענף `codex/private-ai-foundation` · גרסת הבסיס שנבדקה `dba543a`.

**החלטת קבלה** — מסלול העבודה המקומי עבר בדיקות קצה־לקצה עם Mock ועם מודל מקומי אמיתי. אין אישור לשימוש אוטונומי בתוצאות בעלות השלכות או לפריסת ייצור. נותר ממצא High באיכות התשובות, נדרש בירור חשיפת חבילות מערכת ההפעלה, ושרת היעד והגישה מרחוק טרם עברו בדיקות קבלה.

## היקף ושיטה

נבדקו 79 הקבצים שבמעקב בנקודת הפתיחה, כולל תצורת הסוכנים, שער המודלים, SQLite, כלי הקבצים, ממשק הדפדפן, תסריטי התחזוקה, Docker, CI, הבדיקות והתיעוד. צוותי ארכיטקטורה ואבטחה בדקו את הקוד וגבולות ההרשאה. צוות התפעול בנה התקנה נקייה ותרגל מעבר בין אמצעי אחסון. QA השווה התנהגות בדפדפן מול עותק נקי של גרסת הבסיס והריץ את התרחישים המתוקנים על שירות HTTP אמיתי.

בדיקות התוכן השתמשו במפתחות זמניים, בנתונים סינתטיים ובאחסון נפרד. בדיקה של אשף ההתקנה הופעלה גם בתיקיית העבודה הקיימת. התלויות כבר היו מותקנות. זמן שינוי התוכן של `.env` נשמר, והרשאות 0600 הוחלו מחדש. לא בוצע מעבר של מסד הנתונים האישי. כל ריצות ההסקה היו מקומיות.

## ממצאים לפי חומרה

הדירוג משקף את השפעת התקלה בתצורה הנתמכת של משתמש יחיד. Critical מציין פגיעה קריטית שהודגמה, High כולל פגיעה משמעותית בשלמות או באמינות, Medium כולל תקלת הגנה או תפעול בתנאים מזוהים, ו־Low מציין אי־דיוק או פער הגנתי עם השפעה מוגבלת.

### Critical

לא זוהה ממצא בדרגה זו בבדיקות שבוצעו. ההערכה אינה כוללת סקירה פרטנית של כל התראה בספריות מערכת ההפעלה.

### High

| מזהה | ממצא וראיה | תיקון ומצב |
|---|---|---|
| H1 | שני חיבורי SQLite יכלו לבדוק מצב קודם לפני קבלת נעילת כתיבה. הדבר השפיע על מכסת מסמכים, תפיסת אישור ויצירת הסכימה. בפתיחה בו־זמנית של קובץ חדש נכשלו 25 מתוך 30 ניסויים בגרסת הבסיס. | תוקן. בדיקת תנאי הקדם והעדכון מתבצעים בטרנזקציית `BEGIN IMMEDIATE`. לאחר השינוי התקבלו אפס כשלים ב־180 ניסיונות פתיחה. בדיקות רגרסיה פועלות עם חיבורים נפרדים. [אחסון](memory/store.py) · [בדיקות מקביליות](tests/test_memory.py) |
| H2 | פתיחת מסד קיים ושחזור ישיר של SQLite הסתמכו על מספר גרסת הסכימה. מסד סינתטי עם המספר הנכון וטבלאות חסרות התקבל. למאמת חבילת הגיבוי הייתה בדיקה נפרדת. | תוקן. פתיחה, העתק ושחזור בודקים את הסכימה מול הגדרת השחרור. בדיקות השחזור כוללות שלמות דפים, מפתחות זרים וטיפול בקובצי לוואי. טבלאות סטטיסטיקה תקינות ש־SQLite יוצר מתקבלות. [אחסון](memory/store.py) · [שחזור](scripts/archive.py) · [בדיקות גיבוי](tests/test_archive.py) |
| H3 | **פתוח.** המודל המקומי ענה בדיוק על 8/8 שאלות ישירות. במסלול משימה מלא התקבלו 4/8 תשובות מדויקות בסדרה אחת ו־5/8 בחזרה. בשתי רמות המקביליות בחזרה התקבל 7 במקום 10 בשאלת מיון. | נוסף `--require-exact` שמחזיר קוד כשל על תשובה שגויה, פורמט שגוי או משימה שלא הושלמה. הוא מונע קבלה מוטעית של המודל. לתוצאות בעלות השלכות נדרשת ביקורת אנושית עד להצלחה במבחן דו־לשוני מייצג. [מדידה](scripts/benchmark.py) · [בדיקת תנאי הקבלה](tests/test_benchmark.py) |

### Medium

| מזהה | ממצא | תיקון, ראיה או סיכון שנותר |
|---|---|---|
| M1 | משימה יכלה להתחיל אף שכתיבת רשומת הביקורת נכשלה. ביטול מקביל לכיבוי יכל לשנות את סיבת הסיום. | הקבלה לתור, האירוע הראשון, פרטי משימת המקור או התבנית והביקורת נכתבים לפני תזמון ההרצה. החלטת העצירה הראשונה נשמרת. בדיקה עם תקלה יזומה ביומן הותירה אפס משימות ואפס קריאות מודל. [מנוע](orchestration/engine.py) · [בדיקות מנוע](tests/test_engine.py) |
| M2 | חיפוש מסמכים סינכרוני חסם את לולאת האירועים. בדגימת פרויקט בגודל המכסה נמדדו כ־36 אלפיות שנייה לחיפוש בודד. | החיפוש הועבר לתהליכון. ביטול וכיבוי ממתינים לסיום קריאה שהחלה לפני שחרור המשאב וסגירת המסד. חלק מכתיבות האירועים עדיין סינכרוניות. מגבלת הזמן למשימה מתחילה בקבלת מקום לביצוע, וזמן ניקוי קריאה מתווסף במידת הצורך. [מימוש ובדיקת ניקוי](tests/test_engine.py) |
| M3 | במערכת קבצים שאינה מבדילה בין אותיות גדולות וקטנות, שני מזהי פרויקט כגון `Lab` ו־`lab` יכלו להתייחס לאותו קובץ. | הקריאה, הכתיבה ואישור המחיקה משתמשים בתיקיות נפרדות בעת התנגשות, עם תמיכה בתיקיות קיימות. נבדקו גם גיבוי ושחזור של שני השמות. אם שני פרויקטים חלקו תיקייה בעבר, יש לגבות ולבדוק בעלות היסטורית על הקבצים ידנית. [מרחב הקבצים](tools/workspace.py) · [בדיקות הרשאה](tests/test_tools.py) |
| M4 | קריאת תיקייה כקובץ וטיפול בחלקי ארכיון שגויים השאירו מתארי קבצים פתוחים. | הטיפול במתאר, כולל מתאר נעילת המופע, מבטיח סגירה גם אם האימות נכשל. בדיקות חוזרות על קלט מקומי לא תקין אימתו שאין הצטברות. [קבצים](tools/workspace.py) · [ארכיון](scripts/archive.py) · [נעילה](backend/runtime.py) |
| M5 | היישום קרא קובץ הגדרות שגם חשבונות אחרים יכלו לקרוא. ערכים כפולים או אסימונים בלתי תקינים יכלו להתגלות רק אחרי ההתקנה. | הטעינה המקומית דורשת קובץ רגיל פרטי בעל קישור אחד. ההתקנה מאמתת שלושה מפתחות שונים לפני פרסום ההגדרה. בדיקות מכסות הרשאות פתוחות, קישורים, כפילויות ושימור מפתחות. [הגדרות](scripts/config.py) · [בדיקות התקנה](tests/test_setup.py) |
| M6 | סכימת ה־API המירה ערכים כמו `"yes"` ו־`1` להחלטה חיובית בבקשה למחיקת קובץ. נדרש מפתח מנהל גם בגרסת הבסיס. | רק ערכי JSON בוליאניים מתקבלים. בדיקה שולחת בקשות עמומות, מאמתת תגובת 422 ואישור שעדיין ממתין, ואז בודקת החלטה מפורשת ושימוש חד־פעמי. [סכימה](backend/schemas.py) · [בדיקת API](tests/test_api.py) |
| M7 | הקשר הבנייה של Docker התיר העתקת קבצי פיתוח מקומיים מתיקיות המקור. הרשאות של checkout פרטי יכלו למנוע מהמשתמש שבקונטיינר לקרוא קוד. | הקשר הבנייה הוגבל לקבצי הריצה והנכסים הדרושים. ההרשאות ב־image מתאימות ל־UID 10001. הבנייה נבדקה עם קובצי פיתיון של הגדרות, מסד ומשקלים ועם קוד בהרשאות 0600. ההתקנה מאמתת SHA-256 של כל 17 תלויות Python הנעולות. [מסנן הבנייה](.dockerignore) · [Dockerfile](infrastructure/Dockerfile) |
| M8 | הדפדפן קיבל לעיתים תשובה ממשימה בפרויקט הקודם לאחר מעבר פרויקט. רענון משימה שהסתיימה מחק טיוטת שאלת המשך. דפדוף המסמכים לא הגיע לפריטים שמעבר ל־100 הראשונים מתוך 256. | עדכון התצוגה תלוי בפרויקט ובבקשה העדכניים. תצוגה סופית יציבה שומרת את הטיוטה. רשימת הידע מדופדפת. בדיקת API מאמתת הגעה לכל 101 פריטי המדגם, ו־Chrome בדק מעבר פרויקט במהלך בקשה, רענון, דפדוף וביטול. [ממשק](frontend/app.js) · [ספריית הידע](frontend/resources.js) · [תרחיש Chrome](tests/browser/console.js) |
| M9 | חבילות Debian ב־image הנעול כללו חמישה CVE שעבורם כבר פורסמו תיקונים ב־Bookworm. | הותקנו תיקוני PAM, libzstd ו־zlib. בסריקה חוזרת נותרו **159 התאמות ב־28 מתוך 73 חבילות מקור**. במעקב Debian יש 157 פתוחות ושתיים במצב לא מוכרע. הדחיפות ל־114 טרם נקבעה, 44 מסומנות unimportant ואחת low. **הערכת החשיפה של היישום פתוחה.** [עדכון PAM](https://security-tracker.debian.org/tracker/DLA-4941-1) · [עדכון libzstd](https://security-tracker.debian.org/tracker/DLA-4946-1) · [עדכון zlib](https://security-tracker.debian.org/tracker/DLA-4951-1) · [פרטי הפריסה](DEPLOYMENT.md) |
| M10 | לשירותי ההסקה האופציונליים ב־Compose לא הוגדרו תקרות CPU, זיכרון מערכת או מספר תהליכים. | הוגדרו לכל שירות ברירות מחדל ניתנות לשינוי של 4 מעבדים, 8 GiB RAM ו־256 תהליכים. בהפעלת פרופיל CPU אומתו מגבלות ה־cgroup בפועל. בדיקת Compose מאמתת גם ערכים חלופיים בשני הפרופילים. זיכרון גרפי דורש מדידה נפרדת. [תצורה](compose.yaml) · [בדיקות CI](.github/workflows/checks.yml) |

### Low

| מזהה | ממצא ותוצאה |
|---|---|
| L1 | הגבלת חיפוש הסוכנים לזיכרון משותף נאכפה במנוע. כעת גם גבול הכלי עצמו כופה `shared` בהשמטת פרמטר ודוחה הרחבת תחום. נבדקו חיפוש, דירוג, ייצוא והפרדה בין פרויקטים. [רישום כלים](tools/registry.py) · [בדיקות זיכרון](tests/test_memory.py) |
| L2 | השוואת המקור בדפדפן התעלמה מהבדל בפרוטוקול וכותרות הגנה חסרו בחלק מתגובות הסירוב. תוקנו ההתאמה, הטיפול בכותרת הזדהות כפולה והכותרות בתגובות מוקדמות. בקשות כתיבה דרך מסיים TLS פרטי דורשות עדות מקור תואמת מהדפדפן. [בקרת כניסה](security/ingress.py) · [בדיקות](tests/test_ingress.py) |
| L3 | אימות מזהה הפרויקט בדפדפן נכשל עקב תבנית HTML בלתי תקינה. Chrome קיבל בגרסת הבסיס ערך עם רווח. ה־API כבר דחה אותו. תוקנו גם תיעוד Bearer בסכימת API שמורה וקריאת פרופיל סוכנים מהגדרות המופע. [ממשק](frontend/app.js) · [מפעל היישום](backend/app.py) · [בדיקות API](tests/test_api.py) |
| L4 | בדיקת השחזור הישנה אימתה תוצאה לא ריקה, ומסד ששימש רק את פקודת הבעלים לא היה ניתן לגיבוי ללא תיקיית קבצים. כעת אפשר להשוות את התוכן המקורי לפי SHA-256 ולגבות מסד כזה באמצעות דגל מפורש. מסלול הגיבוי הרגיל עדיין מחייב תיקיית קבצים. [בדיקת התקנה](scripts/smoke.py) · [ארכיון](scripts/archive.py) |
| L5 | מדידת כמה כרטיסי GPU יכלה לשייך נתון לכרטיס השגוי כשחסרה דגימה. נשמר כעת האינדקס שמדווח מנהל ההתקן. נבדק בעזרת דגימות קלט, ומדידה פיזית ממתינה לשרת NVIDIA. [ניטור](monitoring/host.py) · [בדיקות מדידה](tests/test_benchmark.py) |
| L6 | תהליך ה־CI טען שתי פעולות חיצוניות מתגים שניתנים לשינוי. הן קובעו לקומיטים המתאימים לגרסאות המאומתות checkout v4.4.0 ו־setup-python v5.6.0. ההרשאה נשארה לקריאה בלבד. ריצת Actions בפועל ממתינה לחיבור הריפו ל־GitHub. [הגדרת CI](.github/workflows/checks.yml) |

## ראיות ביצוע

| בדיקה | תוצאה |
|---|---|
| חבילת הרגרסיה | בגרסת הבסיס עברו 68/68 ב־macOS. לאחר התיקונים עברו **89/89** ב־macOS עם Python 3.12.12 וגם ב־Linux ARM64, Debian 12 ו־Python 3.12.16, בתוך ה־image המתוקן. בדיקות `pip check`, תחביר JavaScript ותצורת שני פרופילי Compose עברו. |
| כיסוי Python של החבילה הלא־מקוונת | Coverage.py מדד את עשרת מודולי היישום, כולל scripts. כיסוי השורות הניתנות להרצה עלה מ־1,955/2,228 (87.75%) ל־2,143/2,393 (89.55%). כיסוי ההסתעפויות עלה מ־451/598 (75.42%) ל־522/666 (78.38%). הרצות הדפדפן והמכולה נמדדו בנפרד ולא נספרו בכיסוי. |
| Chrome דרך HTTP אמיתי | כניסה בעברית, בדיקת מזהי פרויקט, כתיבת מסמך משותף, דפדוף קדימה ואחורה, משימה עם ארבעה צמתים בעומק מרבי 2, שימור טיוטה ברענון, שאלת המשך וביטולה, החלפת פרויקט בזמן בקשה, שמירת תבנית והפעלתה, דחיית דיאלוג מחיקת קובץ ואימות שתוכנו נשמר, אישור בדיאלוג חוזר ואימות שהקובץ הוסר, וממשק אנגלי ברוחב 390 פיקסלים. אפס שגיאות Console בתרחיש הסופי. בדיקות הרווח והטיוטה נכשלו על גרסת הבסיס כצפוי. |
| Docker, הפעלה מחדש ומעבר | Build מתוך checkout פרטי, סירוב ל־Viewer, משימת Mock עם 4 צמתים בעלות ספק אפס, החלפת קונטיינר, גיבוי כשהשירות עצור, אימות ושחזור ל־volume נפרד. לאחר ההחלפה והשחזור נשמרו מזהה המשימה הסינתטית `d4e934c4eb1a452aaf2ffc1969ba33f0` וגיבוב התוצאה `c5bdfb0cf04d81677070dc05354ad1ca00babf3010732c48572a1943d733993f`. תוכן קובץ העבודה נבדק בנפרד. תיקיית הנתונים שוחזרה ב־0700, והמסד והקובץ ב־0600 עם UID/GID 10001. לפרוטוקול השחזור ראו [מדריך הפריסה](DEPLOYMENT.md). |
| קריסה ואתחול אמיתיים | בתהליך בדיקה מקומי הוגדרה משבצת ביצוע אחת. לאחר אימות שמשימה אחת פעילה ואחת בתור, התהליך הופסק בכוח. בהפעלה מחדש מול אותו מסד שתי המשימות סומנו כ־interrupted, אירוע הסיום נשמר לכל אחת ומשימה שלישית שהוגשה דרך HTTP הושלמה. |
| עומס מקומי | ברמות מקביליות 1, 2 ו־4 הושלמו 12/12 משימות Mock בכל רמה. סך הכול 36 משימות ו־144 קריאות מדומות. הבדיקה מכסה תור וביצוע מקביל ופועלת עם גבולות ניסוי מפורשים. |
| נתיב מודל מקומי | בקשת HTTP מאומתת חצתה את המנהל, העובדים, שער המודלים והאחסון עם `qwen2.5:7b` ו־Ollama 0.4.0 על Apple Silicon. המערכת החזירה 15 עבור 12 ועוד 3. נרשמו 5 קריאות מקומיות, 1,409 טוקנים, עומק 2 ועלות ספק אפס. |
| מודל אמיתי בפרופיל Docker CPU | בקשת HTTP הפעילה QA ומנהל דרך Ollama הפועל ברשת הפנימית. המודל המקומי קרא משקלים קיימים במצב קריאה בלבד, השלים שתי קריאות ב־24.21 שניות והחזיר תוצאה נכונה של חמש קופסאות. נמדדו 449 טוקני קלט ו־93 טוקני פלט, ועלות ספק אפס. בדגימה במהלך ההרצה נצפו 4.75 GiB RAM ו־25 תהליכים/תהליכונים. בזמן חילוץ ה־image שטח הדיסק הפנוי במארח ירד לכ־279 MiB. לאחר ניקוי משאבי הבדיקה חזר לכ־39 GiB. יש לתכנן מקום לתהליך הבנייה והחילוץ בנוסף לגודל המשקלים. |
| סודות ותלויות | בדיקת 11 קומיטים ו־114 אובייקטי תוכן נגישים ב־Git לא העלתה התאמה לדפוסי מפתחות פרטיים, אסימונים, פרטי הזדהות בכתובות או נתיבי נתונים פרטיים שנבדקו. בסריקה נפרדת של 84 קובצי המועמד לקומיט לא נמצאו התאמות לדפוסי הסודות שנבדקו. קבצים מקומיים וארטיפקטים מוחרגים. בדיקת מטא־נתוני PyPI עבור 17/17 הגרסאות הנעולות לא החזירה התראות רשומות. הסריקה הנפרדת של Debian מפורטת ב־M9. |

### תוצאות איכות של המודל המקומי

בכל סדרה הוצגו ארבע שאלות סינתטיות בכל רמת מקביליות. בכל משימה נבדקה שורת הסיכום שהמנהל אכן החזיר. p95 במדגם של ארבע תצפיות הוא התצפית האיטית ביותר.

| מסלול | מקביליות | הושלמו | מדויקות | p95 בשניות |
|---|---:|---:|---:|---:|
| ישיר | 1 | 4/4 | 4/4 | 0.19 |
| ישיר | 2 | 4/4 | 4/4 | 0.32 |
| משימה מלאה | 1 | 3/4 | 2/4 | 7.02 |
| משימה מלאה | 2 | 4/4 | 2/4 | 12.93 |
| משימה מלאה, חזרה | 1 | 4/4 | 2/4 | 8.73 |
| משימה מלאה, חזרה | 2 | 4/4 | 3/4 | 19.64 |

בסדרה הראשונה נשמרו מדדים מצרפיים בלבד ולכן סיבת הכשל התפעולי היחיד אינה ידועה. בחזרה נשמר פלט לפי שאלה. לצד טעות המיון נצפתה תשובה בעלת ערך מספרי נכון בכתב סיני כשהמשתמש ביקש ספרות. שינוי תשובת ייחוס, סילוק הדוגמה או התאמת ההנחיה לארבע שאלות בלבד לא היו מוכיחים פתרון לאמינות הסיכום.

## גבולות האמון ופערי קבלה

- **סוכנים וכלים.** תשעת התפקידים מופעלים דרך אותה ליבה. הם מחזירים הצעות וטקסט. הגרף נבנה מראש בקוד מהימן. ברירת המחדל היא עד שישה צמתים, עומק שניים, שלושה עובדים ראשיים, ניסיון תיקון פלט אחד, שתי משימות פעילות ושמונה ממתינות. קיימות בדיקות מחזורים, כשל ספק, מיצוי טוקנים, חריגת זמן וביטול תתי־משימות. פלט מודל אינו מקנה גישה לטרמינל, למפתחות או ל־Docker. תוכן משותף עדיין יכול להשפיע על נכונות המסקנה.
- **זיכרון והרשאות.** המסמכים, היסטוריית המשימות והאישורים אכן נשמרים. החיפוש לקסיקלי ומרחיב שאילתות לפי הופעות משותפות במסמכים גלויים. אין embeddings מאומנים. ה־Viewer רשאי לקרוא משימות בכל הפרויקטים של אותו בעלים. זה אינו גבול בין משתמשים שונים. הנתונים והגיבויים גלויים למי שיכול לקרוא את הדיסק. יומן הביקורת ניתן לשינוי בידי מנהל המסד. היסטוריה וקבצים יכולים לצמוח עד מכסת האחסון של המארח.
- **תפעול ומורכבות.** SQLite ותהליך ASGI אחד מתאימים למסלול שנבדק. משימות שהופסקו משאירות היסטוריה ומסומנות כמופסקות בהפעלה הבאה. עדיין אין חידוש אוטומטי של תהליך עבודה, בידוד תהליכי לכל סוכן או תור מבוזר. תבנית אוטומציה מריצה משימה בפועל. התזמון נעשה במארח. חיבור Git, הרצת קוד שרירותי, ניהול שירותים ו־MCP אינם כלים זמינים.
- **קבלה שנותרה.** בשרת היעד יש לבצע התקנה ושחזור, מדידת NVIDIA/VRAM ועומס מתמשך, אימות כל פרופיל הסקה שמתכוונים להפעיל וסריקת ה־images המדויקים לארכיטקטורת היעד. ה־image האופציונלי של Ollama מבוסס על Ubuntu 24.04. בחיפוש במטא־נתוני OCI ובנכסי השחרור לא נמצא SBOM שממנו ניתן לאמת את גרסאות החבילות. הרצה תפקודית של ה־CPU עברה. הרכיבים הבינריים, ספריות ה־GPU וחבילות ה־image הזה עדיין דורשים סריקה לפני פריסה. [קובץ הבנייה של Ollama](https://github.com/ollama/ollama/blob/v0.40.19/Dockerfile) · [נכסי השחרור](https://github.com/ollama/ollama/releases/tag/v0.40.19). גישה דרך Tailscale מחייבת בדיקה ממכשיר מורשה וממכשיר שנדחה. מסלול ספק חיצוני נבדק בתעבורה סינתטית בלבד. אין remote בריפו, ולכן לא נצפתה ריצה של GitHub Actions.
- **הצעד הבא.** להריץ ערכת משימות עברית ואנגלית המייצגת עבודה אמיתית, עם תשובות ייחוס, ביקורת אנושית והשוואה בין המודל הישיר לסיכום המנהל. לקדם פריסה לאחר בחינת H3, סגירת הערכת החשיפה של M9 והשלמת בדיקות היעד הרלוונטיות. [הוראות שחזור הבדיקות](TESTING.md) · [רשימת המשימות](TASKS.md)
