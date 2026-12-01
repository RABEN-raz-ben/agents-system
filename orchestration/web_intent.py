"""Decide when to propose public-source research for a single chat message."""

import re
import unicodedata
from typing import Literal
from urllib.parse import parse_qsl, unquote, urlsplit

from integrations.net import NetworkDenied, host_of


_OPT_OUT = re.compile(
    r"\b(?:offline|from memory only|without (?:(?:using|accessing) )?(?:the )?(?:web|internet|browsing|searching)|"
    r"(?:do not|don't|never|no) (?:use (?:the )?(?:web|internet)|go online|look online|look .*?up|browse|browsing|search|check online|web search|internet))\b|"
    r"(?:בלי|ללא) (?:גישה ל|שימוש ב|בדיקה ב)?(?:חיפוש|גלישה|אינטרנט|רשת|מקורות חיצוניים)|"
    r"(?:בלי|ללא|אין צורך|אין) (?:לבדוק|לחפש|לגלוש)\b|אל (?:תבדוק|תבדקי|תחפש|תגלוש|תשתמש|תשלח|תעשה חיפוש)(?:י)?\b|מהידע שלך בלבד"
)
_PRIVATE_CONTEXT = re.compile(
    r"@|```|(?:^|\s)(?:~/|/(?:users|home|private|etc|tmp)/)|"
    r"\b(?:localhost|127\.0\.0\.1|password|bearer|api[_ -]?key|access[_ -]?token|secret|"
    r"(?:sk-|ghp_|github_pat_)\w+|private|internal|confidential|this (?:chat|file|repo(?:sitory)?|project)|"
    r"(?:my|our) (?:app(?:lication)?|project|repo(?:sitory)?|files?|documents?|code|account|calendar|server|branch|messages?))\b|"
    r"(?:סיסמ[הא]|מפתח (?:גישה|api)|אסימון גישה|חסוי|פנימי|פרטי|(?:הקוד|הפרויקט|הקובץ|הקבצים|המסמך|המסמכים|השרת|החשבון|היומן) (?:שלי|שלנו|הזה))\b"
)
_PERSONAL_CONTEXT = re.compile(
    r"\b(?:my|our|i (?:am|live|work)|i'm|call me)\b|\b(?:שלי|שלנו|שמי|קוראים לי|אני גר(?:ה)?)\b|"
    r"\b\d{7,}\b|\b0(?:5\d|[23489])[- ]?\d{7}\b|"
    r"\b(?:\+?1[- .]?)?\(?\d{3}\)?[- .]\d{3}[- .]\d{4}\b"
)
_EXPLICIT = re.compile(
    r"^(?:please )?(?:look up|search for|research (?:whether|why|how|the)|find sources (?:on|for|about))\b|"
    r"^(?:בבקשה )?(?:חקור|חקרי|תחקור|תחקרי|(?:מצא|מצאי|תמצא|תמצאי|חפש|חפשי) (?:לי )?מקורות)\s+|"
    r"\b(?:search|check|verify|look up|find) (?:.{0,64}? )?(?:online|on (?:the )?(?:web|internet)|"
    r"(?:the )?(?:web|internet)|official (?:sources?|docs|documentation))\b|\b(?:browse the web|cite (?:your |the )?sources)\b|"
    r"(?:חפש|חפשי|בדוק|בדקי|תבדוק|תבדקי|לחפש|לבדוק|תמצא|אמת) (?:.{0,64}? )?"
    r"(?:באינטרנט|ברשת|בגוגל|בוויקיפדיה|מול מקורות)\b|(?:צרף|הבא|תן) מקורות\b"
)
_PRODUCT_DISCOVERY = re.compile(
    r"^(?:(?:please |בבקשה )?(?:find|list|compare|show me|what are|which .*? are|"
    r"תמצא|מצא|מצאי|חפש|חפשי|הצג|תן|מהם|מהן|מי|אילו|איזה)\s+)"
    r"(?:.{0,48}?\s+)?(?:alternatives (?:to|for)|competitors (?:to|of|for)|"
    r"(?:ה)?(?:מתחרים|מתחרות|חלופות|אלטרנטיבות) (?:של |ל))"
)
_INFORMATION_REQUEST = re.compile(
    r"^(?:(?:please|בבקשה)\s+)?(?:what|which|who|when|where|how|is|are|has|have|does|did|will|"
    r"show|give|tell|find|compare|list|check|מה(?:ו|י|ם|ן)?|כמה|איז[הו]|אילו|מתי|איפה|מי|האם|"
    r"איך|תן|הצג|בדוק|תבדוק)\b"
)
_LOCAL_TASK = re.compile(
    r"^(?:please )?(?:calculate|solve|compute|simplify|factorize|compose|proofread|generate code|how (?:do|can) i (?:search|browse|cite)|(?:can|could|will) you (?:write|draft|translate|rewrite)|"
    r"what should i (?:write|cook|draw)|(?:write|draft|translate|rewrite)\b)|"
    r"^(?:בבקשה )?(?:חשב|חשבי|תחשב|פתור|פתרי|צייר|סכם את הטקסט|איך (?:אפשר )?(?:לחפש|לגלוש)|(?:כתוב|כתבי|תכתוב|נסח|תרגם|תרגמי)\b)"
)
_TIMELY = re.compile(
    r"\b(?:latest|newest|most recent|currently|right now|today|yesterday|tomorrow|this (?:week|month|year)|as of now|"
    r"what(?:'s| is) new|מה חדש|recent(?:ly)?|upcoming|still|this season|"
    r"in stock|tickets available|on sale|out of stock|"
    r"(?:last|next|previous) (?:match|game|round|race|vote|election|release|update|meeting|launch|flight|train|season)|"
    r"(?:ב|ל|מ)?(?:ה)?[א-ת]+ (?:האחרו(?:ן|נה|נים|נות)|הקרוב(?:ה|ים|ות)?|הבא(?:ה|ים|ות)?)|"
    r"לאחרונה|עדיין|בתוקף|במלאי|אזלו הכרטיסים|"
    r"היום|הערב|אתמול|מחר|כרגע|כעת|השבוע|נכון לעכשיו|(?:ה)?(?:עדכני|נוכחי)(?:ת|ות|ים)?|"
    r"(?:ה)?(?:גרס[הא]|מהדורה|חדשות|עדכונים) (?:הכי חדש(?:ה|ות|ים)|(?:ה)?אחרונ(?:ה|ות|ים)))\b|"
    r"\bcurrent (?:price|version|release|rate|law|guidelines?|president|prime minister|ceo)\b"
)
_LIVE_TOPIC = re.compile(
    r"\b(?:weather (?:like in|in|for|forecast)|forecast for|(?:stock price|exchange rate|score|opening hours) (?:of|for|in|between)|"
    r"(?:the )?(?:president|prime minister|ceo) of|"
    r"(?:ה)?(?:תחזית מזג האוויר|מזג (?:ה)?אוויר) ב\S+|(?:ה)?שער (?:הדולר|האירו)|"
    r"כמה עולה|מי(?:הו|הי)? (?:ה)?נשיא(?:ת)? \S+|ראש (?:הממשלה|ממשלת \S+))\b"
)
_TOPIC_QUERY = re.compile(
    r"^(?:latest news|weather (?:in|for)|exchange rate (?:for|between)|תחזית מזג האוויר|"
    r"מזג (?:ה)?אוויר ב\S+|שער (?:הדולר|האירו))\b"
)
_FOLLOW_UP = re.compile(
    r"^(?:and (?:who|when|how|what|where|which)|what about|how about|against whom|"
    r"who (?:scored|won)(?: it| that| (?:in )?(?:the|their) (?:last )?(?:match|game))?(?=[?.!]*$)|"
    r"(?:who|when|where) (?:was|were) (?:it|that|they)|"
    r"ומה (?:עם|לגבי)|ומ(?:י|תי|ול מי)|ו(?:כמה|איפה|איזה|באיזה)|מול מי|מי (?:כבש|הבקיע|ניצח)(?: במשחק(?: האחרון)?)?(?=[?.!]*$)|מתי זה)\b"
)
_URL = re.compile(r"\b[a-z][a-z\d+.-]*://[^\s<>\"'`]+", re.I)
_SOURCE_REQUEST = re.compile(r"\b(?:read|summari[sz]e|verify|check|review|compare|cite|סכם|תסכם|סכמי|בדוק|תבדוק|קרא|השווה)\b")
_CREDENTIAL_PARAM = re.compile(r"auth|token|key|secret|password|sign|credential|session|^sig$|^code$", re.I)


def public_source_urls(message: str) -> list[str]:
    """Return literal public URL candidates. The Web provider enforces the project allowlist."""
    urls = []
    matches = list(_URL.finditer(message))
    if len(message) > 500 or len(matches) != message.count("://") or len(matches) > 4:
        return []
    for match in matches:
        url = match.group().rstrip(".,;!")
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        try:
            host_of(url)
        except NetworkDenied:
            return []
        params = parse_qsl(urlsplit(url).query, keep_blank_values=True)
        if _PRIVATE_CONTEXT.search(unquote(url).casefold()) or any(_CREDENTIAL_PARAM.search(key) for key, _ in params):
            return []
        if url not in urls:
            urls.append(url)
    return urls


def web_intent(message: str) -> Literal["local", "current", "followup", "ambiguous"]:
    """Select a public question for the project’s chat research policy."""
    query = message.strip()
    if query.casefold() in {"מתי?", "מי?", "when?", "who?", "where?"}:
        return "followup"
    if not 5 <= len(query) <= 500 or not query.isprintable():
        return "local"
    text = unicodedata.normalize("NFKC", query).casefold().replace("’", "'")
    prose = _URL.sub("", text)
    if _OPT_OUT.search(text) or _PRIVATE_CONTEXT.search(text) or _PERSONAL_CONTEXT.search(prose) or _LOCAL_TASK.search(text):
        return "local"
    if "://" in text:
        sources = public_source_urls(query)
        requests_sources = query in sources or _SOURCE_REQUEST.search(text) or _INFORMATION_REQUEST.search(text)
        return "current" if sources and requests_sources else "local"
    if len(query) > 360:
        return "local"
    if _EXPLICIT.search(text) or _TOPIC_QUERY.search(text) or _PRODUCT_DISCOVERY.search(text):
        return "current"
    if _FOLLOW_UP.search(text):
        return "followup"
    asks = bool(_INFORMATION_REQUEST.search(text) or text.endswith("?"))
    if asks and (_TIMELY.search(text) or _LIVE_TOPIC.search(text)):
        return "current"
    if asks or (2 <= len(text.split()) <= 10 and not text.endswith(("!", "."))):
        return "ambiguous"
    return "local"


def needs_web_research(message: str) -> bool:
    """Recognize definite public research requests without calling a model."""
    return web_intent(message) == "current"
