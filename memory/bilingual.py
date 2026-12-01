"""Small English–Hebrew engineering glossary used only for opposite-language lookup.

Entries are vocabulary, independent of projects, document identifiers, queries or expected ranks.
The first field contains English spellings, the second contains Hebrew spellings.
"""

from collections import Counter
import math
import re


_VOCABULARY = """
access|גישה,גישות
name,names|שם,שמי,שמך,קוראים לי
account,accounts|חשבון,חשבונות
admin,administrator,administrators|מנהל מערכת,מנהלי מערכת
alert,alerts,alerting|התראה,התראות,התרעה,התרעות
api,interface,interfaces|ממשק,ממשקים
application,applications,app,apps|יישום,יישומים,אפליקציה,אפליקציות
approval,approvals,approve|אישור,אישורים,לאשר
architecture,architectural|ארכיטקטורה,ארכיטקטוני,ארכיטקטונית
archive,archives|ארכיון,ארכיונים
artifact,artifacts|תוצר,תוצרים
audit,auditing|ביקורת
auth,authentication,authenticate,login|אימות,הזדהות,התחברות
authorization,permission,permissions|הרשאה,הרשאות
availability|זמינות
backup,backups|גיבוי,גיבויים,גיבויי
batch,batches|אצווה,אצוות
branch,branches|ענף,ענפים
budget,budgets|תקציב,תקציבים
build,builds|בנייה,בניה,בניית
cache,caches,caching|מטמון,מטמונים
capacity|קיבולת
certificate,certificates|תעודה,תעודות
change,changes|שינוי,שינויים
check,checks|בדיקה,בדיקות
client,clients|לקוח,לקוחות
code|קוד
column,columns|עמודה,עמודות
commit,commits|קומיט,קומיטים
component,components|רכיב,רכיבים
concurrency,concurrent|מקביליות,מקבילי
configuration,config,settings|תצורה,הגדרות
connection,connections|חיבור,חיבורים
constraint,constraints|אילוץ,אילוצים
container,containers|מכולה,מכולות,קונטיינר,קונטיינרים
cost,costs|עלות,עלויות
credential,credentials|פרטי גישה,אישורי גישה
dashboard,dashboards|לוח מחוונים,לוח בקרה
database,databases|מסד נתונים,מסד הנתונים,בסיס נתונים,בסיס הנתונים
deadline,deadlines|מועד סיום,מועד אחרון
decision,decisions|החלטה,החלטות,החלטת
delete,deletion,remove|מחיקה,למחוק,הסרה
dependency,dependencies|תלות,תלויות
deploy,deployment,deployments|פריסה,פריסות,פריסת
directory,directories,folder,folders|תיקייה,תיקיה,תיקיות
disk,disks|דיסק,דיסקים,כונן,כוננים
document,documents|מסמך,מסמכים
documentation|תיעוד
download,downloads|הורדה,הורדות
duration|משך
email,mail|דואר אלקטרוני,מייל
encrypt,encryption,encrypted|הצפנה,מוצפן,מוצפנת
endpoint,endpoints|נקודת קצה,נקודות קצה
environment,environments|סביבה,סביבות
error,errors|שגיאה,שגיאות
event,events|אירוע,אירועים
execution,execute,run|ביצוע,הרצה,הפעלה
export|ייצוא,יצוא
failure,failures,failed|כשל,כשלים,כישלון,נכשל
feature,features|תכונה,תכונות,יכולת,יכולות
field,fields|שדה,שדות
file,files|קובץ,קבצים,קובצי,קבצי
filter,filters|סינון,מסנן,מסננים
format,formats|תבנית,פורמט,פורמטים
gateway,gateways|שער,שערים
health|תקינות,בריאות
history|היסטוריה
host,hosts|מארח,מארחים
identifier,identifiers|מזהה,מזהים
image,images|תמונה,תמונות
import,ingest,ingestion|ייבוא,יבוא,קליטה
incident,incidents,outage,outages|תקלה,תקלות,השבתה,השבתות
index,indexing,indexes,indices|אינדקס,אינדוקס,מפתח חיפוש
input,inputs|קלט
installation,install|התקנה,להתקין
integration,integrations|שילוב,אינטגרציה
interface design,frontend|ממשק משתמש,צד לקוח
isolation,isolated|בידוד,מבודד
job,jobs,task,tasks|משימה,משימות
key,keys|מפתח,מפתחות
language,languages|שפה,שפות
latency,delay,delays|השהיה,השהייה,זמן תגובה
library,libraries|ספרייה,ספריה,ספריות
limit,limits,quota,quotas|מגבלה,מגבלות,מכסה,מכסות,הגבלה,הגבלות
load|עומס
local|מקומי,מקומית
lock,locking,locks|נעילה,נעילות,מנעול
log,logs,logging|יומן,יומנים,יומני,לוגים,רישום
memory|זיכרון,זכרון
message,messages|הודעה,הודעות
metric,metrics,measurement|מדד,מדדים,מדידה
migrate,migration,migrations|הגירה,הסבה,מיגרציה,מיגרציות
model,models|מודל,מודלים
module,modules|מודול,מודולים,יחידה,יחידות
monitor,monitoring|ניטור
network,networks|רשת,רשתות
offline|לא מקוון,ללא חיבור
output|פלט
owner,ownership|בעלות,בעלים
package,packages|חבילה,חבילות
parameter,parameters|פרמטר,פרמטרים
password,passwords|סיסמה,סיסמאות,סיסמא
path,paths|נתיב,נתיבים
pattern,patterns|דפוס,דפוסים
performance|ביצועים
persistence,persistent|התמדה,מתמשך,קבוע
pipeline,pipelines|צינור עיבוד,תהליך בנייה
policy,policies|מדיניות
port,ports|פורט,פורטים,פתחה,פתחות
priority,priorities|עדיפות,עדיפויות,קדימות
privacy,private|פרטיות,פרטי,פרטית
process,processes|תהליך,תהליכים
processor,cpu|מעבד,מעבדים
production|ייצור,ייצורית
project,projects|פרויקט,פרויקטים,מיזם
protocol,protocols|פרוטוקול,פרוטוקולים
provider,providers|ספק,ספקים
public|ציבורי,ציבורית
query,queries|שאילתה,שאילתות
queue,queues,queuing|תור,תורים
record,records|רשומה,רשומות
recovery,restore,restoration|שחזור,שיקום,התאוששות,לשחזר
release,releases,version,versions|גרסה,גרסאות,גירסה
remote|מרוחק,מרוחקת
replica,replication|שכפול,עותק משוכפל
report,reports|דוח,דוחות,דיווח,דיווחים
repository,repositories|מאגר קוד,מאגר,מאגרים
request,requests|בקשה,בקשות
requirement,requirements|דרישה,דרישות
resource,resources|משאב,משאבים
response,responses|תגובה,תגובות,מענה
restart,reboot|אתחול,הפעלה מחדש
retention|שימור,שמירה
retry,retries|ניסיון חוזר,ניסיונות חוזרים,ניסיון נוסף
review,reviews|סקירה,סקירת
role,roles|תפקיד,תפקידים
rollback,revert|החזרה לאחור,חזרה לאחור,שחזור גרסה
route,routing|ניתוב,מסלול
sandbox|ארגז חול
schedule,scheduler,scheduling|תזמון,מתזמן,לוח זמנים
schema,schemas|סכמה,סכימה,סכמות
search,retrieval|חיפוש,אחזור,איתור
secret,secrets|סוד,סודות
security,secure|אבטחה,אבטחת,מאובטח
server,servers|שרת,שרתים,שרתי
service,services|שירות,שירותים,שירותי
session,sessions|הפעלה,הפעלות
setting,settings|הגדרה,הגדרות
snapshot,snapshots|תמונת מצב,תצלום מצב
solution,solutions|פתרון,פתרונות
source|מקור
storage|אחסון,אחסנת
synchronization,sync|סנכרון
table,tables|טבלה,טבלאות
test,testing,tests|בדיקה,בדיקות,מבחן,מבחנים
threshold,thresholds|סף,ספים
timeout,timeouts|פסק זמן,זמן קצוב
token,tokens|אסימון,אסימונים
transaction,transactions|עסקה,עסקאות,טרנזקציה
update,updates|עדכון,עדכונים
upload,uploads|העלאה,העלאות
user,users|משתמש,משתמשים
validation,validate,verification,verify|אימות,תיקוף,בדיקת תקינות
variable,variables|משתנה,משתנים
worker,workers|עובד,עובדים,תהליך רקע
workflow,workflows|זרימת עבודה,תהליך עבודה,תהליכי עבודה
"""
_HEBREW = re.compile("[א-ת]+")
_PREFIX = re.compile("^(?:ו?[בכלמשה]|ו)(?=[א-ת]{3,}$)")


def _dictionary():
    lookup = [{}, {}]
    for concept, line in enumerate(_VOCABULARY.strip().splitlines()):
        for language, alternatives in enumerate(line.split("|")):
            for term in alternatives.split(","):
                lookup[language].setdefault(term, set()).add(concept)
    return lookup


_LOOKUP = _dictionary()


def concepts(words):
    """Extract exact domain terms or Hebrew terms with a recognized grammatical prefix."""
    matches = [set(), set()]
    for i, word in enumerate(words):
        language = int(bool(_HEBREW.fullmatch(word)))
        terms = _LOOKUP[language]
        starts = [word]
        if language and (prefix := _PREFIX.match(word)):
            starts.append(word[prefix.end():])
        for first in starts:
            for length in range(1, min(3, len(words) - i) + 1):
                value = " ".join((first, *words[i + 1:i + length]))
                if value in terms:
                    matches[language].update(terms[value])
    return matches


def score(query_words, documents):
    """Score opposite-language concept overlaps, weighting rare terms and heading matches."""
    query = concepts(query_words)
    if not any(query):
        return [0.0] * len(documents)
    counts = Counter()
    overlaps = []
    for title, body in documents:
        headings = concepts(title)
        texts = concepts(body)
        in_title = set()
        found = set()
        for language in (0, 1):
            in_title.update(query[language] & headings[1 - language])
            found.update(query[language] & texts[1 - language])
        found.update(in_title)
        counts.update(found)
        overlaps.append((found, in_title))
    total = len(query[0] | query[1])
    scores = []
    for found, in_title in overlaps:
        if not found:
            scores.append(0.0)
            continue
        weighted = sum(1 + math.log((1 + len(documents)) / (1 + counts[term])) for term in found)
        coverage = len(found) / total
        scores.append(.72 * weighted / (weighted + 2) * (.6 + .4 * coverage) + .06 * len(in_title) / total)
    return scores


def translated_keywords(words, limit=24):
    """Select opposite-language tokens for the store's bounded candidate shortlist."""
    found = concepts(words)
    keywords = {}
    # Cycle across concepts before adding alternate spellings for the same concept.
    alternatives = []
    for language in (0, 1):
        other = _LOOKUP[1 - language]
        for concept in sorted(found[language]):
            alternatives.append([word for term, entries in other.items() if concept in entries for word in term.split()])
    for offset in range(max(map(len, alternatives), default=0)):
        for terms in alternatives:
            if offset < len(terms):
                keywords[terms[offset]] = None
                if len(keywords) == limit:
                    return list(keywords)
    return list(keywords)


def personal_name_terms(words):
    """Map common Hebrew forms of self-introduction and name recall to a shared retrieval term."""
    words = tuple(words)
    pairs = zip(words, words[1:])
    if any(word in {"שמי", "שמך", "השם"} for word in words) or any(
        pair in {("קוראים", "לי"), ("השם", "שלי"), ("שם", "שלי")} for pair in pairs
    ):
        return (*words, "name")
    return words
