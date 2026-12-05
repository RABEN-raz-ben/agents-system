"""Recognize explicit requests for the project broker at the chat boundary."""

import re

from orchestration.delivery_intent import delivery_mode


_REQUEST = r"^(?:(?:please|can you|could you|בבקשה|אנא)\s+)?"
_BUILD = _REQUEST + r"(?:build|create|implement|make|בנה|בני|תבנה|צור|צרי|תיצור|פתח|תפתח)\s+"
_ARTICLE = r"(?:(?:me|a|an|the|new|simple|small|private|לי|את)\s+)*"
_MANAGED = re.compile(_BUILD + _ARTICLE + r"(?:crm|inventory (?:app|tracker)|managed app(?:lication)?|"
                      r"app(?:lication)? for (?:inventory|customer management)|"
                      r"מערכת (?:crm|ל?ניהול (?:לקוחות|מלאי))|אפליקצי[הת] (?:ל?מלאי|ל?ניהול (?:לקוחות|מלאי)))\b", re.I)
_SOURCE_APP = re.compile(_BUILD + _ARTICLE + r"(?:(?:web|python|node|static|full[- ]stack|flask|javascript)\s+){0,2}"
                         r"(?:app(?:lication)?|website|webpage|אתר|אפליקציה|יישום)\b", re.I)
# A local demo can name its deliverable in the following sentence rather
# than use the word “website”. Do not infer permission from filenames alone.
_ENTRY_FILE = (r"(?:`index\.html`|index\.html)(?=$|[\s,;:!?]|\.(?![\w./]))")
_CREATE_ENTRY = (r"(?:create|make|צור|צרי|תיצור)\s+"
                 r"(?:(?:a|an|the|file|קובץ)\s+){0,3}" + _ENTRY_FILE)
_ENTRY_REQUEST = re.compile(_REQUEST + _CREATE_ENTRY, re.I)
_DEMO_ENTRY_REQUEST = re.compile(
    _BUILD + _ARTICLE + r"(?:(?:local |small )?demo|דמו)\b[^.!?:;\n`\"]{0,140}(?:[.!?:;]\s+|\n\s*)"
    r"(?:(?:אל תכתוב לי תוכנית בלבד|do not (?:just )?give me (?:a )?plan):\s+)?" + _CREATE_ENTRY,
    re.I,
)
_NO_FILE_WRITE = re.compile(
    r"\b(?:(?:do not|don't) (?:create|write|edit|modify) (?:any |the |a )?(?:files?|index\.html)|"
    r"(?:אל|לא) (?:תיצור|תצרי|תכתוב|תכתבי|תשנה) (?:שום |את )?(?:ה?קובץ|ה?קבצים|index\.html))\b", re.I)
_REPOSITORY = re.compile(_REQUEST + r"(?:fix|repair|refactor|update|implement|modify|תקן|תתקן|תקני|עדכן|שנה|ממש)\s+"
                         r"[^\n.:;!?]{0,120}\b(?:in (?:this|the|my|our) (?:repository|repo|codebase)|"
                         r"במאגר(?: הקוד)? (?:הזה|שלי|שלנו)|בקוד הפרויקט)\b", re.I)


_ADVICE = re.compile(r"\b(?:do not (?:build|implement|modify|edit)|don't (?:build|implement|modify|edit)|"
                     r"(?:plan|explanation|advice|example) only|without (?:building|changing|editing)|"
                     r"(?:website|app(?:lication)?|crm) (?:design brief|plan|tutorial|outline)|"
                     r"(?:בלי|ללא) (?:מימוש|שינוי|שינויים|כתיבת קוד)|(?:רק|בלבד) (?:הסבר|תכנון|דוגמה))\b", re.I)


def broker_strategy(prompt):
    prompt = prompt.strip()
    if _ADVICE.search(prompt):
        return None
    if _MANAGED.match(prompt):
        return "application"
    explicit = delivery_mode("auto", prompt)
    if explicit != "auto":
        return explicit
    if not _NO_FILE_WRITE.search(prompt) and (
            _ENTRY_REQUEST.match(prompt) or
            _DEMO_ENTRY_REQUEST.match(prompt)):
        return "engineering"
    if _SOURCE_APP.match(prompt):
        return "engineering"
    if _REPOSITORY.match(prompt):
        return "repository"
    return None


# An editing instruction can continue the most recent successful project action.
# Only the user's current message and stored strategy identity select that path.
_EDIT = re.compile(_REQUEST + r"(?:add|remove|rename|change|update|replace|fix|extend|"
                   r"הוסף|הוסיפי|תוסיף|תוסיפי|שנה|שני|תשנה|הסר|עדכן|תקן|החלף)\s+", re.I)


_PROJECT_TARGET = re.compile(
    r"\b(?:fields?|columns?|forms?|buttons?|filters?|functions?|methods?|tests?|modules?|endpoints?|"
    r"components?|pages?|schemas?|interfaces?|files?|classes?|validation|the (?:application|app|website|repo)|"
    r"(?:ה|ל|ב)?(?:שדה|שדות|עמודה|כפתור|טופס|טבלה|מסנן|סינון|פונקציה|בדיקה|בדיקות|רכיב|עמוד|קובץ|יישום|אפליקציה|אתר))\b",
    re.I,
)


def continues_project_work(prompt):
    instruction = prompt.strip().splitlines()[0] if prompt.strip() else ""
    return bool(_EDIT.match(instruction) and not _ADVICE.search(prompt)
                and _PROJECT_TARGET.search(instruction.partition(":")[0]))
