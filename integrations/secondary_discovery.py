"""Bounded public web discovery through the Mwmbl index."""

from dataclasses import replace
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from memory.bilingual import concepts, translated_keywords

from .adapter_support import clean_text, http_request, json_response
from .net import NetworkDenied
from .sdk import IntegrationError
from .research_traversal import terms
from .source_routes import fallback_query


SEARCH_HOST = "mwmbl.org"
SEARCH_ENDPOINT = "https://mwmbl.org/api/v1/search/"
_MAX_BYTES = 131_072

# Only a complete subject can be rendered in English. A qualifier outside that
# grammar remains part of the original public question shown in the approval.
_GENERIC_TERMS = {"פרוטוקול": "protocol", "קוד": "code", "שפת התכנות": "programming language",
                  "פורמט": "format", "תקן": "standard"}
_NAME = r"[A-Za-z][A-Za-z0-9.+#/-]*(?: [A-Za-z0-9][A-Za-z0-9.+#/-]*){0,4}"
_MIXED_SUBJECT = re.compile(r"(?:ה)?(?P<term>" + "|".join(_GENERIC_TERMS) + r")\s+(?P<name>" + _NAME + ")")
_HEBREW_INTENT = re.compile(
    r"(?:(?P<mechanism>(?:איך|כיצד) (?:עובד|עובדת|עובדים|עובדות|פועל|פועלת|פועלים|פועלות))"
    r"|מה זה(?: אומר)?|מה זאת|מהו|מהי|מהם|מהן|מי זה|מה פירוש|מה המשמעות של)\s+(?P<subject>.+)"
)
_SYMBOL_NAME = re.compile(r"(?<![a-z0-9])(?:[a-z]+[+#]+|\.[a-z][a-z0-9]*)(?![a-z0-9+#])", re.I)
_NIQQUD = re.compile(r"[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]")


def search_query(primary):
    if not re.search("[א-ת]", primary):
        return primary
    text = _NIQQUD.sub("", primary.strip()).rstrip(" ?!؟")
    intent = _HEBREW_INTENT.fullmatch(text)
    subject = intent["subject"] if intent else text
    english = None
    if mixed := _MIXED_SUBJECT.fullmatch(subject):
        english = f"{mixed['name']} {_GENERIC_TERMS[mixed['term']]}"
    elif intent and re.fullmatch(_NAME, subject):
        english = subject
    elif intent and re.fullmatch(r"[א-ת]+", subject) and len(concepts([subject])[1]) == 1:
        translations = translated_keywords([subject], limit=2)
        if len(translations) == 1:
            english = translations[0]
    if english:
        variant = f"how does {english} work" if intent and intent["mechanism"] else english
        return variant if len(variant) <= 360 else primary
    if (intent and not intent["mechanism"] and len(subject.split()) <= 4
            and re.fullmatch(r"[א-ת][א-ת '׳״־-]*", subject)):
        return subject
    return primary


def query_scope(text):
    return f"Mwmbl search query: {text}"


def topic_words(query):
    # Strip query scaffolding before comparing publisher pages with the subject.
    subject = re.sub(r"^מהן התוצאות העדכניות של\s+", "", fallback_query(query))
    subject = re.sub(r"^how does (.+) work[?]?$", r"\1", subject, flags=re.I)
    return (terms(_NIQQUD.sub("", subject)) | set(_SYMBOL_NAME.findall(subject.casefold()))) - {
        "about", "information", "please", "tell", "why", "causes", "did", "was", "were",
        "זה", "זאת", "היא", "הוא", "אפשר", "תמצא", "תסביר", "בבקשה",
    }


def matches_subject(words, url, text):
    path = unquote(urlsplit(url).path).replace("-", " ").replace("_", " ")
    # Compare ordinary English noun/verb inflections (storks, migrate/migration).
    def stem(word):
        if len(word) > 4 and word.isascii():
            if word.endswith("ation"):
                return word[:-3]
            if word.endswith("ate"):
                return word[:-1]
            if word.endswith("s") and not word.endswith(("ss", "is", "us")):
                return word[:-1]
        return word

    words = {stem(word) for word in words}
    observed_text = _NIQQUD.sub("", path + " " + text).casefold()
    observed = {stem(word) for word in terms(observed_text)} | set(_SYMBOL_NAME.findall(observed_text))
    if any(_SYMBOL_NAME.fullmatch(word) and word not in observed for word in words):
        return False
    matches = words & observed
    for word in words - matches:
        if re.fullmatch(r"[א-ת]{3,}", word):
            # Hebrew articles, conjunctions and prepositions attach to the noun.
            bare = word[1:] if word.startswith("ה") and len(word) > 3 else word
            if any(prefix + bare in observed for prefix in ("", "ה", "ב", "ל", "ו", "בה", "לה", "וה")):
                matches.add(word)
    return bool(matches) and len(matches) >= min(3, (len(words) + 2) // 2)


_EXPLANATION = re.compile(
    r"\b(?:works? by|consists? of|refers? to|stands? for|is based on|is defined as|because|"
    r"unlike|whereas|which (?:allows?|lets?|means?)|means? that|so that)\b", re.I)
# Annotated references commonly give “by Author. Publisher, date” before a summary.
_BIBLIOGRAPHY = re.compile(
    r"\bby [A-Z][\w’'.-]+(?: [A-Z][\w’'.-]+){1,4}\.\s+"
    r"[A-Z][^.!?\n]{1,100},\s+(?:[\w ,.-]{1,26} )?(?:18|19|20)\d{2}\b")
_INSTRUCTION = re.compile(r"^(?:step\s+\d|\d+[.)]\s|click|tap|open|select|enter|download|sign in)\b", re.I)


def _paragraph_windows(text, limit):
    """Keep short paragraphs intact; split oversized ones only at sentence boundaries."""
    # HTML text nodes may contain hard-wrapped prose. Keep the original newline
    # when a lower-case continuation follows an unfinished line.
    for block in re.split(r"(?:\r?\n){2,}|(?<=[.!?:])\r?\n|\r?\n(?=[^a-z0-9(])", text):
        paragraph = block.strip()
        if len(paragraph) <= limit:
            yield paragraph
            continue
        start = end = 0
        for match in re.finditer(r"""[.!?][”"']?(?=\s|$)|\Z""", paragraph):
            stop = match.end()
            if stop - start > limit:
                if end > start:
                    yield paragraph[start:end].strip()
                start = end
                if stop - start > limit:
                    start = stop
            end = stop
        if end > start:
            yield paragraph[start:end].strip()


def points_to_explainer(passage):
    """A short cross-reference names a question but supplies no explanatory passage."""
    return len(passage) <= 240 and bool(re.search(
        r"\bfor (?:an? (?:explainer|explanation|overview)|more (?:information|details))\b[^.!?]{0,100}\bsee[:,]", passage, re.I))


def explanatory_excerpt(text, question, subject, limit=900):
    """Select an exact English passage for a Hebrew definition or mechanism question."""
    if not subject or not _HEBREW_INTENT.fullmatch(_NIQQUD.sub("", question.strip()).rstrip(" ?!؟")):
        return None
    name = re.sub(r"^how does (.+) work$", r"\1", subject, flags=re.I).strip()
    if not name or len(name) > 240 or not name.isascii() or not re.search("[a-z]", name, re.I):
        return None
    phrase = re.compile(r"(?<!\w)" + re.escape(name) + r"(?:s)?(?!\w)", re.I)
    predicate = re.compile(r"^\s+(?:is (?:an? |the |used|designed)|are (?:the |used|designed)|"
                           r"can be|works? by|uses(?=\s+[a-z])|consists? of|refers? to|stands? for)\b", re.I)
    heading = re.compile(r"^(?:how (?:does|do) (?:the )?" + re.escape(name) + r"s? work|"
                         r"what (?:is|are) (?:the )?" + re.escape(name) + r"s?)\??$", re.I)
    best_score = 0
    best = None
    preceding_heading = False
    for paragraph in _paragraph_windows(text, limit):
        under_heading = preceding_heading
        preceding_heading = bool(heading.fullmatch(paragraph))
        if (len(paragraph) < 50 or not re.search(r'[.!?]', paragraph) or _INSTRUCTION.match(paragraph)
                or _BIBLIOGRAPHY.search(paragraph)
                or not (mentions := list(phrase.finditer(paragraph)))):
            continue
        signals = len({match[0].casefold() for match in _EXPLANATION.finditer(paragraph)})
        direct = any(predicate.match(paragraph[m.end():]) for m in mentions)
        if not direct and not signals and not under_heading:
            continue
        score = 6 * under_heading + 5 * direct + min(signals, 4) + min(2, len(mentions))
        if score > best_score:
            best_score, best = score, paragraph
    return best


def is_search_page(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host == SEARCH_HOST or host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
        return True
    keys = {key.casefold() for key, _ in parse_qsl(parts.query)}
    return bool({"q", "query", "search", "search_query"} & keys and parts.path.rstrip("/") in ("", "/search", "/results"))


def _highlighted_text(parts, maximum):
    if not isinstance(parts, list):
        return ""
    pieces = [part["value"][:maximum] for part in parts[:128]
              if isinstance(part, dict) and isinstance(part.get("value"), str)]
    return clean_text(" ".join("".join(pieces).split()), maximum)


async def search(transport, capability, query, limit, validate_url):
    if (not isinstance(query, str) or not query.strip() or clean_text(query, 360) != query
            or type(limit) is not int or not 1 <= limit <= 10):
        raise IntegrationError("invalid_arguments", "Invalid secondary web search")
    scoped = replace(capability, destinations=(SEARCH_HOST,), max_bytes=min(_MAX_BYTES, capability.max_bytes))
    response = await http_request(transport, scoped, "GET", SEARCH_ENDPOINT + "?" + urlencode({"s": query}),
                                  headers={"Accept": "application/json"})
    media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if response.status != 200 or media != "application/json" or len(response.body) > scoped.max_bytes:
        raise IntegrationError("invalid_response", "The secondary search index did not return a bounded JSON feed")
    rows = json_response(response)
    if not isinstance(rows, list):
        raise IntegrationError("invalid_response", "The secondary search index returned an invalid result list")
    seen = set()
    items = []
    for row in rows[:100]:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        url = row["url"].partition("#")[0]
        title = _highlighted_text(row.get("title"), 240)
        if not title or len(url) > 2048 or url in seen:
            continue
        try:
            validate_url(url)
        except (IntegrationError, NetworkDenied):
            continue
        if is_search_page(url):
            continue
        seen.add(url)
        items.append({"url": url, "title": title, "snippet": _highlighted_text(row.get("extract"), 500)})
        if len(items) >= limit:
            break
    return {"items": items}
