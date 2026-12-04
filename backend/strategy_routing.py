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
_REPOSITORY = re.compile(_REQUEST + r"(?:fix|repair|refactor|update|implement|modify|תקן|תתקן|תקני|עדכן|שנה|ממש)\s+"
                         r"[^\n.:;!?]{0,120}\b(?:in (?:this|the|my|our) (?:repository|repo|codebase)|"
                         r"במאגר(?: הקוד)? (?:הזה|שלי|שלנו)|בקוד הפרויקט)\b", re.I)


_ADVICE = re.compile(r"\b(?:do not (?:build|implement|modify|edit)|don't (?:build|implement|modify|edit)|"
                     r"(?:plan|explanation|advice|example) only|without (?:building|changing|editing)|"
                     r"(?:website|app(?:lication)?|crm) (?:design brief|plan|tutorial|outline)|"
                     r"(?:בלי|ללא) (?:מימוש|שינוי|שינויים|כתיבת קוד)|(?:רק|בלבד) (?:הסבר|תכנון|דוגמה))\b", re.I)


def review_only(prompt):
    return bool(re.search(
        r"\b(?:read[- ]only|review only|just explain|only explain|(?:do not|don['’]t) (?:change|edit|modify|write) (?:any (?:code|files)|the code|code)|רק תסביר|סקירה בלבד|לקריאה בלבד|"
        r"אל (?:תשנה|תערוך|תכתוב) (?:את )?(?:ה?קוד|ה?קבצים))\b", prompt, re.I))


def ambiguous_write_request(prompt):
    # Automatic broker dispatch accepts a single, unquoted directive. The user
    # can explicitly select a broker mode for a multi-line specification.
    if any(marker in prompt for marker in ('"', '“', '”', '‘', '’', '`', '\n', '«', '»')):
        return True
    if re.search(r"(?:^|\s)'[^']+'", prompt):
        return True
    return bool(_ADVICE.search(prompt) or review_only(prompt) or re.search(
        r"\b(?:do not|don['’]t|never|without|avoid|אל|בלי|ללא)\b", prompt, re.I))


def broker_strategy(prompt):
    prompt = prompt.strip()
    if ambiguous_write_request(prompt):
        return None
    if _MANAGED.match(prompt):
        return "application"
    explicit = delivery_mode("auto", prompt)
    if explicit != "auto":
        return explicit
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
    return bool(_EDIT.match(instruction) and not ambiguous_write_request(prompt)
                and _PROJECT_TARGET.search(instruction.partition(":")[0]))
