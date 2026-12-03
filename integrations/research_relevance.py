"""Scope fetched evidence for time-sensitive news and weather questions."""

from datetime import date, timedelta
import re
from urllib.parse import urlsplit

from orchestration.web_intent import needs_web_research


_NEWS = re.compile(r"\b(?:news|headlines?|ה?חדשות|ה?כותרות)\b", re.I)
_WEATHER = re.compile(r"\b(?:weather|forecast|rain(?:fall|ing)?|ה?מזג (?:ה)?אוו?יר|תחזית|גשם)\b", re.I)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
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


def live_topic(question):
    prose = re.sub(r"https?://\S+", "", question)
    changing = _WHEN.search(prose) or _DATE.search(prose)
    if _DOCUMENTARY.search(prose) and not changing:
        return None
    if _NEWS.search(prose) and (changing or _NEWS_REQUEST.search(prose)):
        return "news"
    if _WEATHER.search(prose) and (changing or _FORECAST_REQUEST.search(prose)):
        return "weather"
    return None


def subject_words(question):
    prose = re.sub(r"https?://\S+", "", _DATE.sub("", question.casefold()))
    return {w for w in _WORD.findall(prose) if len(w) > 1 and w not in _FILLER and not w.isdigit()}


def _matches(words, text):
    tokens = set(_WORD.findall(text.casefold()))
    # Hebrew attaches articles and prepositions to proper names, e.g. באשדוד.
    forms = tokens | {w[1:] for w in tokens if len(w) > 3 and w[0] in "לבמהו"}
    return {w for w in words if w in forms or len(w) > 3 and w[0] in "לבמהו" and w[1:] in forms}


def discovery_match(question, row, *, allow_translation=False):
    """Screen explicit and time-sensitive lookups against the fetched page itself."""
    words = subject_words(question)
    if not words or not (_EXPLICIT.search(question) or _WHEN.search(question) or needs_web_research(question)):
        return True
    content = row["title"] + " " + row["excerpt"]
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
