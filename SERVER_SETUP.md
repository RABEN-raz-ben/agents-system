# התקנת Relay על שרת Ubuntu חדש

המסלול מיועד לשרת ייעודי עם Ubuntu Server 24.04 LTS ו־systemd. אפשר להתחיל עם Mock ולבדוק כניסה, שמירה והתאוששות לפני שמורידים מנוע או מעבירים משקלי מודל. ההתקנה דורשת גישה למאגרי חבילות, לתמונות Docker ולתלויות הבנייה. אתחול רגיל משתמש בתמונות המקומיות. [Ubuntu Server](https://ubuntu.com/server/docs/how-to/installation/) · [Docker Engine ל־Ubuntu](https://docs.docker.com/engine/install/ubuntu/)

## הכנת המארח והגרסה

1. התקינו את מערכת ההפעלה מהמדיה הרשמית. קבעו במפורש את דיסק היעד, ההצפנה וגודל המחיצות. שמרו מפתח שחזור מחוץ לשרת. שרת עם הצפנה הדורשת סיסמה ימתין לפתיחת הדיסק לפני ש־systemd יוכל להעלות שירותים.
2. השתמשו בחשבון ניהול אישי עם sudo. אם דרוש SSH, העדיפו מפתח ואמתו כניסה נוספת לפני שינוי כללי הגישה. ודאו שאין הפניית פורטים בנתב. בדקו את השירותים המאזינים עם `sudo ss -lntup` ואת מדיניות החומה עם `sudo ufw status verbose`. הגדירו חסימת כניסות כברירת מחדל והיתר ניהול ממקור מורשה דרך מסוף מקומי. Docker מנהל גם כללי חומת אש, לכן החיבור ל־loopback והבדיקה ממכשיר נוסף חיוניים. [חומת האש של Ubuntu](https://ubuntu.com/server/docs/how-to/security/firewalls/) · [פרסום פורטים ב־Docker](https://docs.docker.com/engine/network/port-publishing/)
3. בדקו מקום פנוי באזור הנתונים של Docker וביעד המשקלים. מודל, תמונת מנוע ושכבות פרוסות דורשים מקום במקביל. בדקו עדכוני אבטחה לשרת וקבעו חלון תחזוקה לעדכוני kernel ודרייבר. [מידות חומרה ומדידה](HARDWARE_REQUIREMENTS.md)
4. הכינו ב־`/opt/relay` עותק בבעלות root של הקומיט שבדקתם. בדקו את תיקיית האב ואת כתובות המאגרים לפני הרצת קוד בהרשאות ניהול. לדוגמה, העבירו git bundle בערוץ מאומת. בדקו את ה־commit ID מול המקור, במיוחד כשאין remote משותף.

על מחשב המקור, מתוך המאגר ובענף השחרור הרצוי:

```sh
git rev-parse HEAD
git bundle create "$HOME/relay-release.bundle" HEAD
```

על השרת, החליפו את הערך בדוגמה בקומיט המלא הרשום. הפעילו רק כאשר `/opt/relay` פנויה.

```sh
release_commit=REPLACE_WITH_VERIFIED_FULL_COMMIT
sudo git clone --no-checkout "$HOME/relay-release.bundle" /opt/relay
sudo git -C /opt/relay checkout --detach "$release_commit"
cd /opt/relay
sudo git rev-parse HEAD
./scripts/server-install --dry-run --profile mock
sudo ./scripts/server-install --apply --profile mock
```

הסקריפט מסרב ליישום במערכת אחרת, בנתיב אחר, בעץ קוד שניתן לכתיבה על ידי משתמש אחר או כאשר יחידת Relay פעילה. המתקין יוצר לכלי ניהול המארח סביבה פרטית ב־`/opt/relay-admin-venv` ומאמת את גיבובי חבילות Python מול קובץ הדרישות. שמרו קבצים אישיים ומשקלים מחוץ לעץ ש־systemd מריץ כ־root. במארח חדש הוא מתקין Docker CE,‏ Buildx ותוסף Compose דרך מאגר APT חתום. אם Docker כבר מותקן נבדקים התוספים והגרסה. מנוע מגרסה 28 נדרש כי בגרסאות ישנות שירות שפורסם על localhost היה עשוי להיות נגיש מאותו מקטע רשת. המתקין אינו מצרף משתמש לקבוצת docker. [אבטחת daemon](https://docs.docker.com/engine/security/protect-access/) · [גישה לפורט מקומי לפי גרסה](https://docs.docker.com/engine/network/port-publishing/)

## בחירת מנוע

| פרופיל | השירות שמופעל לצד app | הכנה על השרת |
| --- | --- | --- |
| `mock` | האפליקציה בלבד | בדיקת תפעול ראשונית ללא מודל |
| `cpu` | `ollama-cpu` | בשלב הבא טענו מודל לכרך weights ובדקו שהתג מופיע |
| `gpu` | `ollama-gpu` | NVIDIA פעיל, Toolkit ותג מקומי ב־weights |
| `vllm` | `vllm` | NVIDIA פעיל, Toolkit, תמונת מנוע ותיקיית safetensors עם tokenizer ותבנית שיחה |

לפני שינוי מנוע המתינו לסיום עבודות פעילות. עצרו את היחידה ואז הפעילו את המתקין עם הפרופיל החדש. הדוגמה מכינה דרייבר ו־Toolkit לשרת Ollama עם NVIDIA. לבחירת CPU החליפו את שני הדגלים ב־`--profile cpu`.

```sh
cd /opt/relay
sudo systemctl stop relay-workbench
sudo ./scripts/server-install --apply --profile gpu --nvidia
sudo nvidia-smi
sudo python3 -B -m scripts.model_admin list --profile gpu
```

`--nvidia` מתקין לפי הצורך דרייבר שרת מומלץ ואת ה־Container Toolkit, ומגדיר את Docker בעזרת `nvidia-ctk`. כאשר אין דרייבר פעיל לאחר ההתקנה, השלימו אתחול מאושר ו־Secure Boot enrollment לפי הצורך, הריצו `nvidia-smi` והפעילו שוב את אותה פקודה. אם הגדרת ה־runtime מחייבת אתחול Docker, הסקריפט דורש ששאר הקונטיינרים יהיו עצורים. בדקו GPU, צריכת VRAM וקצב בזמן משימה אמיתית. [דרייברים ל־Ubuntu Server](https://ubuntu.com/server/docs/how-to/graphics/install-nvidia-drivers/) · [התקנה והגדרת NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)

Ollama יכול לעלות עם רשימת מודלים ריקה. העבירו משקלים לפי מדריך הפריסה, או בצעו הורדה מפורשת באמצעות כלי ניהול המודלים. בחרו את התג שהופיע ברשימה, ואתחלו את היחידה לאחר סיום עבודות. [העברה לא מקוונת ורישיון המודל](DEPLOYMENT.md#provision-local-weights)

```sh
sudo python3 -B -m scripts.model_admin switch --profile gpu --model qwen2.5:7b
sudo systemctl restart relay-workbench
```

ל־vLLM התחילו מהתקנת Mock. העבירו לתיקייה ייעודית מחוץ ל־checkout עותק של מודל אמין ותואם. אמתו את קובצי המשקלים מול המקור והתאימו את מגבלות הזיכרון וההקשר ב־`.env` לחומרה. פקודת stage שומרת הפניה לתיקייה ובודקת את מבנה הקבצים. נעילת ההרשאות שלה מונעת החלפה לאחר הבדיקה. בדוגמה, `local-chat` יהיה שם המודל ב־API.

```sh
sudo systemctl stop relay-workbench
sudo python3 -B -m scripts.model_admin stage --profile vllm --source /srv/models/my-chat
sudo python3 -B -m scripts.model_admin switch --profile vllm --model local-chat
sudo ./scripts/server-install --apply --profile vllm --nvidia
sudo python3 -B -m scripts.model_admin list --profile vllm
```

## בדיקה לאחר התקנה ואתחול

```sh
cd /opt/relay
sudo systemctl is-enabled docker relay-workbench
sudo systemctl status relay-workbench --no-pager
sudo docker compose --profile '*' ps
curl --fail http://127.0.0.1:8780/healthz
sudo docker compose port app 8780
sudo stat -c '%a %U:%G %n' .env
```

כתובת הפרסום הצפויה היא `127.0.0.1:8780`. בדקו שלמנוע אין פורט מפורסם ושכתובת ה־LAN של השרת בפורט הזה אינה נגישה ממכשיר נוסף. `.env` צריך להיות בבעלות root ובמצב 0600. הוא מכיל מפתחות נפרדים ל־admin,‏ operator ו־viewer. פתחו את המסוף בשרת או דרך הערוץ הפרטי למטה והיכנסו עם תפקיד מתאים. אם שיניתם את `RELAY_PORT` השתמשו בפורט המעודכן גם בבדיקות וב־Serve. ברירת המחדל לשם פרויקט Compose היא `relay-workbench`. לפני החלפת `COMPOSE_PROJECT_NAME` ב־`.env`, עצרו את היחידה תחת השם הקודם. השם קובע באילו כרכי נתונים ומשקלים משתמשים. [גיבוי ושחזור](BACKUP_AND_RECOVERY.md)

בפרופיל Mock הריצו מתוך /opt/relay את `sudo /opt/relay-admin-venv/bin/python -B -m scripts.smoke` ושמרו את מזהה המשימה וגיבוב התוצאה. לאחר אתחול אותה פקודה עם `--verify-task ID --result-sha256 DIGEST` בודקת את התוצאה השמורה. בפרופיל מקומי שלחו משימה סינתטית ושמרו את מזהה המשימה ואת התוצאה. בדקו ששימוש מקומי מתועד באירועי המודל כאשר נבחר GPU או CPU. רק לאחר שמירת עבודות פתוחות ובחלון מוסכם, אתחלו את המארח, פתחו הצפנה אם נדרש וחזרו על הבדיקות. אמתו שהתוצאה הקודמת עדיין זמינה והריצו משימה חדשה. `systemctl status` אמור לדווח `active (exited)` ליחידת ה־oneshot. את מצב התהליכים עצמם תראו ב־Compose. לאחר כשל בדקו `sudo journalctl -u relay-workbench -b -n 80` ו־`sudo docker compose --profile '*' logs --tail 60`. בדקו שהכרכים והתמונות קיימים, ואז הפעילו `sudo systemctl restart relay-workbench`. בעת כשל בהכנת תמונה הריצו שוב את המתקין כשהשירות עצור. עצירת היחידה משאירה את הכרכים והתמונות בדיסק.

## גישה פרטית דרך Tailscale

הדגל `--tailscale` מתקין מהמאגר החתום עבור Ubuntu Noble ומפעיל את tailscaled. אפשר לצרף אותו לפקודת ההתקנה הראשונית. ההצטרפות לחשבון וחשיפת המסוף ל־tailnet הן פעולות נפרדות. הגדירו תחילה במדיניות ה־tailnet הרשאה לזהות או לקבוצת ניהול מוגבלת אל TCP 443 בשרת. מדיניות המתירה לכל חברי הרשת גישה רחבה מחייבת צמצום לפני ההפעלה. בצעו את ההרשמה מהמסוף המקומי והשתמשו באימות האינטראקטיבי. [חבילות Tailscale](https://pkgs.tailscale.com/stable/#ubuntu-noble) · [בקרת גישה](https://tailscale.com/docs/features/access-control/grants)

```sh
sudo tailscale up
tailscale status
sudo tailscale serve status
sudo tailscale funnel status
```

ודאו שפורט 443 פנוי וש־Funnel כבוי. לאחר אישור HTTPS ב־tailnet, הגדירו Serve. בדקו את הכתובת שהוא מדפיס ממכשיר מורשה. בדקו גם שמכשיר בלתי מורשה אינו מגיע אליה ושהמסוף עדיין דורש מפתח תפקיד. הדגל `--bg` שומר את הגדרת Serve אחרי אתחול. [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)

```sh
sudo tailscale serve --bg --https=443 http://127.0.0.1:8780
sudo tailscale serve status
```

להסרת המאזין הייעודי הריצו `sudo tailscale serve --bg --https=443 off`. לתחזוקת השרת ניתן לעצור ולבטל הפעלה אוטומטית של היחידה עם `sudo systemctl disable --now relay-workbench`. השיבו אותה עם `sudo systemctl enable --now relay-workbench`.

## היקף האימות

במחשב הפיתוח נבדקו תוכנית ההתקנה ללא רשת והרשאות, תחביר Bash, ארבעת הפרופילים מול פלט Compose, מניעת חשיפה ציבורית בקונפיגורציה, שמירת הבחירה לאחר כשל בהורדת תמונה וטיפול במנוע מתחרה באתחול. התקנה נקייה של Ubuntu, אתחול פיזי, דרייבר ו־GPU, משקלי vLLM וגישת tailnet דורשים הרצה על השרת.

## בדיקת קבלה לאחר ההפעלה

מתוך /opt/relay הריצו `sudo /opt/relay-admin-venv/bin/python -B -m scripts.check_server`. הפקודה קוראת מהמסד עם הרשאת Viewer ומציגה כמה משימות פעילות וממתינות. לאחר בחירת מודל מקומי והרשאת מפעיל, הוסיפו `--inference` כדי להגיש משימת בדיקה ולבדוק אילו מודלים באמת ענו. השוו את התשובה המודפסת לתוצאה הצפויה, 15. מדדו משימות אמיתיות לפני בחירת מודל המנהל. [איכות וניטור](BENCHMARK_GUIDE.md)
