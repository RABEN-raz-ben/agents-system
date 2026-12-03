"""Scope fetched evidence for time-sensitive news and weather questions."""

from datetime import date, timedelta
import re
from urllib.parse import urlsplit

from memory.bilingual import concepts, translated_keywords
from orchestration.web_intent import needs_web_research


_NEWS = re.compile(r"\b(?:news|headlines?|ה?חדשות|ה?כותרות)\b", re.I)
_WEATHER = re.compile(r"\b(?:weather|forecast|rain(?:fall|ing)?|ה?מזג (?:ה)?אוו?יר|תחזית|גשם)\b", re.I)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_URL = re.compile(r"https?://\S+", re.I)
_FILLER = set("""a an and are as at about by can check current daily did do find for from give has have how
    in internet is it latest look me most new of on online please recent report reports search show some
    compare calculate research summarize tell the today todays tomorrow yesterday up us was web were what whats which with world
    news headline headlines weather forecast rain rainfall raining s information sources official online web
    בבקשה תן תני לי לנו תביא תספר ספר תמצאי תמצא תבדוק בדוק חפש תחפש סכם הצג באינטרנט ברשת
    חדשות החדשות כותרות הכותרות חדשותי עדכניות העדכניות האחרונות אחרונות היום מהיום אתמול מחר
    מה האם איך על של את יש מזג המזג אוויר האוויר אויר האויר תחזית גשם ירד יורד קרה קורה בעולם מידע מקורות בגוגל""".split())
# A dated work listing or filmography is not a news dispatch about its subject.
_CATALOGUE = re.compile(r"\b(?:television series|tv series|tv show|filmography|film synopsis|episode guide|"
                        r"סדרת טלוויזיה|סדרת טלויזיה|סרט קולנוע|תקציר העלילה|רשימת פרקים)\b", re.I)
# Only use a literal, bounded reporting sentence for a model-free news answer.
_EVENT = re.compile(r"\b(?:announc(?:ed|es)|report(?:ed|s)|open(?:ed|s)|approv(?:ed|es)|"
                    r"launch(?:ed|es)|elect(?:ed|s)|resign(?:ed|s)|voted|signed|issued|closed|"
                    r"confirmed|released|published|won|struck|began|[וה]?(?:דיווח|הודיע|הכריז|"
                    r"אישר|פרסמ|פרסם|פתח|נפתח|נבחר|נסגר|השיק|חתמ|חתם|החל)[א-ת]*)\b", re.I)
_WEATHER_VALUE = re.compile(r"\d\s*(?:°\s*[CF]|degrees|מעלות|mm\b|מ[״\"׳']מ)|\b(?:rain fell|no rain|ירד גשם|לא ירד גשם)\b", re.I)
_EXPLICIT = re.compile(r"(?:\b(?:search|look up|check online|find online)\b|(?:חפש|תחפש|תמצא|בדוק באינטרנט))", re.I)


_WHEN = re.compile(r"\b(?:todays?|yesterday|tomorrow|now|current|latest|recent|daily|היום|מהיום|"
                   r"אתמול|מחר|כרגע|עכשיו|ה?עדכנ(?:י|ית|ים|יות)|ה?אחרונ(?:ה|ות))\b", re.I)
_DOCUMENTARY = re.compile(r"\b(?:history|historical|definition|etymology|film|novel|series|movie|"
                          r"היסטורי[אהת]?|ההיסטוריה|הסרט|סדרה|הרומן)\b", re.I)
_NEWS_REQUEST = re.compile(r"\b(?:news|headlines?|חדשות|כותרות) (?:in|about|from|on|for|of|על|מ[א-ת]+|ב[א-ת]+)\b", re.I)
_FORECAST_REQUEST = re.compile(r"\b(?:weather (?:forecast )?(?:in|for)|forecast for|ה?מזג (?:ה)?אוו?יר ב|תחזית (?:ל|ב))", re.I)

_NIQQUD = re.compile(r"[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]")
_TECH_SYMBOL = re.compile(r"(?<![\w+#])(?:[a-z][a-z0-9]*[+#]+|\.[a-z][a-z0-9]*)(?![\w+#])", re.I)
_HEBREW_DEFINITION = re.compile(
    r"(?:(?P<mechanism>(?:איך|כיצד) (?:עובד(?:ת|ים|ות)?|פועל(?:ת|ים|ות)?))"
    r"|מה זה(?: אומר)?|מה זאת|מהו|מהי|מהם|מהן|מי זה|מה פירוש|מה המשמעות של)\s+(?P<subject>.+)"
)
_TECH_TYPES = {
    "פרוטוקול": "protocol", "קוד": "code", "שפת התכנות": "programming language",
    "פורמט": "format", "תקן": "standard",
}
_TECH_NAME = r"(?:[A-Za-z]|\.[A-Za-z])[A-Za-z0-9.+#/-]*(?: [A-Za-z0-9][A-Za-z0-9.+#/-]*){0,4}"
_MIXED_NAME = re.compile(r"ה?(?P<kind>" + "|".join(_TECH_TYPES) + r")\s+(?P<name>" + _TECH_NAME + r")")
_QUALIFIER = re.compile(
    r"\b(?:latest|current|today|currently|without|versus|compared|vs|how|with|explained|"
    r"ללא|בלי|לעומת|בהשוואה|היום|כיום|כרגע|עכשיו|ה?עדכנ\w*|ה?אחרונ\w*)\b", re.I
)


def hebrew_definition(question):
    """Return a compact Hebrew definition/mechanism subject and an optional English equivalent."""
    if not re.search("[א-ת]", question):
        return "", "", False
    clean = _NIQQUD.sub("", question.strip()).rstrip(" ?!؟")
    match = _HEBREW_DEFINITION.fullmatch(clean)
    subject = match["subject"] if match else clean
    if len(subject) > 240 or _QUALIFIER.search(subject):
        return "", "", False
    if mixed := _MIXED_NAME.fullmatch(subject):
        return subject, f"{mixed['name']} {_TECH_TYPES[mixed['kind']]}", bool(match and match["mechanism"])
    if not match:
        return "", "", False
    mechanism = bool(match["mechanism"])
    if re.fullmatch(_TECH_NAME, subject):
        return subject, subject, mechanism
    if re.fullmatch(r"[א-ת]+", subject) and len(concepts([subject])[1]) == 1:
        translations = translated_keywords([subject], limit=2)
        if len(translations) == 1:
            return subject, translations[0], mechanism
    if not mechanism and len(subject.split()) <= 4 and re.fullmatch(r"[א-ת][א-ת '׳״־-]*", subject):
        return subject, "", False
    return "", "", False


def technical_identifiers(text):
    """Keep punctuation that distinguishes names such as C++, C# and .NET."""
    return {match.casefold() for match in _TECH_SYMBOL.findall(_URL.sub("", text))}


_EXPLANATORY = re.compile(
    r"\b(?:works? by|consists? of|refers? to|stands? for|is based on|is defined as|because|"
    r"whereas|which (?:allows?|lets?|means?)|means? that|so that)\b", re.I
)
_DEFINITION = re.compile(
    r"^\s+(?:is (?:an?|the|used|designed)|are (?:the|used|designed)|can be|works? by|"
    r"uses|consists? of|refers? to|stands? for)\b", re.I
)
_ANNOTATED_CITATION = re.compile(
    r"\bby [A-Z][\w’'.-]+(?: [A-Z][\w’'.-]+){1,4}\.\s+"
    r"[A-Z][^.!?\n]{1,100},\s+(?:[\w ,.-]{1,26} )?(?:18|19|20)\d{2}\b"
)
_NONEXPLANATION = re.compile(
    r"^(?:step\s+\d|\d+[.)]\s|click|tap|open|select|enter|download|sign in)\b|"
    r"\bfor (?:an? (?:explainer|explanation|overview)|more (?:information|details))\b[^.!?]{0,100}\bsee[:,]",
    re.I
)
_PARAGRAPH_BREAK = re.compile(
    r"(?:\r?\n){2,}|(?:(?<=[.!?:])\r?\n|\r?\n(?=[^a-z0-9(]))"
    r"(?![ \t]*(?i:although|but|except|however|nevertheless|only|unless|yet|in contrast)\b)"
)


def explanatory_excerpt(text, question, limit=900):
    """Prefer a literal English explanation for a compact Hebrew definition question."""
    clean = _NIQQUD.sub("", question.strip()).rstrip(" ?!؟")
    if not _HEBREW_DEFINITION.fullmatch(clean):
        return None
    subject, english, _ = hebrew_definition(question)
    if not english:
        return None
    mixed = _MIXED_NAME.fullmatch(subject)
    name = mixed["name"] if mixed else english
    literal = re.escape(name)
    phrase = re.compile(r"(?<![\w+#])" + literal + r"(?:s)?(?![\w+#])", re.I)
    heading = re.compile(r"(?:how (?:does|do) (?:the )?" + literal + r"s? work|"
                         r"what (?:is|are) (?:the )?" + literal + r"s?)\??", re.I)
    best = None
    best_score = 0
    follows_heading = False
    # Retain intact paragraphs including qualifiers and hard-wrapped continuation lines.
    for block in _PARAGRAPH_BREAK.split(text):
        paragraph = block.strip()
        under_heading = follows_heading
        follows_heading = bool(heading.fullmatch(paragraph))
        if (not 50 <= len(paragraph) <= limit or not paragraph.endswith((".", "!"))
                or _NONEXPLANATION.search(paragraph) or _ANNOTATED_CITATION.search(paragraph)):
            continue
        mentions = list(phrase.finditer(paragraph))
        if not mentions or technical_identifiers(name) - technical_identifiers(paragraph):
            continue
        signals = len({signal.casefold() for signal in _EXPLANATORY.findall(paragraph)})
        direct = any(_DEFINITION.match(paragraph, mention.end()) for mention in mentions)
        if not (under_heading or direct or signals):
            continue
        score = 6 * under_heading + 5 * direct + min(signals, 4)
        if score > best_score:
            best = paragraph
            best_score = score
    return best


def live_topic(question):
    prose = _URL.sub("", question)
    changing = _WHEN.search(prose) or _DATE.search(prose)
    if _DOCUMENTARY.search(prose) and not changing:
        return None
    if _NEWS.search(prose) and (changing or _NEWS_REQUEST.search(prose)):
        return "news"
    if _WEATHER.search(prose) and (changing or _FORECAST_REQUEST.search(prose)):
        return "weather"
    return None


def subject_words(question):
    prose = _URL.sub("", _DATE.sub("", _NIQQUD.sub("", question.casefold())))
    return {w for w in _WORD.findall(prose) if len(w) > 1 and w not in _FILLER and not w.isdigit()}


def _matches(words, text):
    tokens = set(_WORD.findall(_NIQQUD.sub("", text.casefold())))
    # Hebrew attaches articles and prepositions to proper names, e.g. באשדוד.
    forms = tokens | {w[1:] for w in tokens if len(w) > 3 and w[0] in "לבמהו"}
    return {w for w in words if w in forms or len(w) > 3 and w[0] in "לבמהו" and w[1:] in forms}


def discovery_match(question, row, *, allow_translation=False):
    """Screen explicit and time-sensitive lookups against the fetched page itself."""
    content = row["title"] + " " + row["excerpt"]
    identifiers = technical_identifiers(question)
    if identifiers and not identifiers & technical_identifiers(content):
        return False
    words = subject_words(question)
    if not words or not (_EXPLICIT.search(question) or _WHEN.search(question) or needs_web_research(question)):
        return True
    if allow_translation and bool(re.search("[א-ת]", content)) != bool(re.search("[א-ת]", question)):
        return True  # Keep the page available for local verification.
    # An exact named product or quoted entity outweighs synonyms for a requested
    # property (e.g. a page that says "costs" when the question asks for "price").
    identifiers = re.findall(r'["“]([^"”\n]{2,60})["”]|\b([A-Za-z]+[-.]?\d+[\w.-]*)\b', question)
    if identifiers:
        return any(re.search(r"(?<!\w)" + re.escape(quoted or code) + r"(?!\w)", content, re.I)
                   for quoted, code in identifiers)
    names = [subject_words(name) for name in re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b", question)]
    if names and not any(name and name <= _matches(name, content) for name in names):
        return False
    return len(_matches(words, content)) >= min(2, len(words))


def requested_day(question, today):
    days = _DATE.findall(question)
    if days:
        if len(set(days)) != 1:
            return None
        try:
            return date.fromisoformat(days[0])
        except ValueError:
            return None
    if re.search(r"\b(?:yesterday|אתמול)\b", question, re.I):
        return today - timedelta(days=1)
    if re.search(r"\b(?:tomorrow|מחר)\b", question, re.I):
        return today + timedelta(days=1)
    return today


def live_passage(question, row, today):
    topic = live_topic(question)
    target = requested_day(question, today)
    host = (urlsplit(row["url"]).hostname or "").lower()
    if not topic or target is None or host == "wikipedia.org" or host.endswith(".wikipedia.org"):
        return None
    if _CATALOGUE.search(row["title"] + " " + row["excerpt"]):
        return None
    day = target.isoformat()
    published = (row.get("published_at") or "")[:10]
    words = subject_words(question)
    rain = bool(re.search(r"\b(?:rain(?:fall|ing)?|גשם)\b", question, re.I))
    for match in re.finditer(r"[^\n]+?(?:[.!?](?=\s|$)|(?=\n|$))", row["excerpt"]):
        sentence = match[0].strip()
        dates = set(_DATE.findall(sentence))
        if len(sentence) > 450 or len(sentence.split()) < 3 or sentence.endswith("?"):
            continue
        years = set(re.findall(r"\b(?:19|20)\d{2}\b", sentence))
        if years - {day[:4]} or dates and dates != {day} or topic == "news" and published and published != day:
            continue
        # Match all named topic words in this finding, not in neighbouring results.
        if words - _matches(words, sentence):
            continue
        # A posting from today can quote an earlier observation or a forecast for tomorrow.
        relative = re.search(r"\b(?:yesterday|tomorrow|אתמול|מחר)\b", sentence, re.I)
        if relative:
            offset = -1 if relative[0].casefold() in {"yesterday", "אתמול"} else 1
            if published != (target - timedelta(days=offset)).isoformat():
                continue
        elif day not in dates and published != day:
            continue
        if re.search(r"\b(?:last (?:year|week|month)|אשתקד|בשנה שעברה)\b", sentence, re.I):
            continue
        if topic == "weather" and day not in dates and not relative and not re.search(
                r"\b(?:today|currently|now|היום|כעת|כרגע|עכשיו)\b", sentence, re.I):
            continue
        if rain and not re.search(r"\b(?:rain(?:fall|ed|ing)?|גשם|משקעים)\b", sentence, re.I):
            continue
        if (topic == "news" and _EVENT.search(sentence)
                or topic == "weather" and _WEATHER_VALUE.search(sentence)):
            return sentence
    return None
