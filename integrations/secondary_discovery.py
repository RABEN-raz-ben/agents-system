"""Bounded public web discovery through the Mwmbl index."""

from dataclasses import replace
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from .adapter_support import clean_text, http_request, json_response
from .research_links import publisher_url
from .sdk import IntegrationError
from .research_traversal import terms
from .source_routes import fallback_query


SEARCH_HOST = "mwmbl.org"
SEARCH_ENDPOINT = "https://mwmbl.org/api/v1/search/"
_MAX_BYTES = 131_072

# Only rewrite complete noun phrases. Unrecognized qualifiers, dates or comparisons
# keep the original public question intact for both disclosure and retrieval.
_GENERIC_TERMS = {"פרוטוקול": "protocol", "קוד": "code", "שפת התכנות": "programming language"}
_MIXED_SUBJECT = re.compile(
    r"(?:(?:מה זה|מהו|מהי|איך (?:עובד|עובדת|פועל|פועלת))\s+)?"
    r"(?:ה)?(?P<term>פרוטוקול|קוד|שפת התכנות)\s+"
    r"(?P<name>[A-Za-z][A-Za-z0-9.+#/-]*(?: [A-Za-z0-9][A-Za-z0-9.+#/-]*){0,4})[?]?"
)


_QUESTION_WORDS = frozenset("""a an about and as at be beat by can check country did do does for from how
    in is it me of on online please search tell that the their to was web what when where which who whom why year""".split())
_REQUEST_PREFIX = re.compile(r"^\s*(?:search (?:the web|online)|look (?:it )?up|check online)\s*[:,-]?\s*", re.I)
_PART = r"(?:[A-Z][\w-]*(?:\.[A-Z][\w-]*)*|\d{4})"
_NAME = re.compile(rf"(?<![\w-]){_PART}(?: (?:of (?:the )?|de |van )?{_PART})*")
_MULTIPLE = re.compile(r"\b(?:between|compare|compared|versus|vs\.?|difference|across|both)\b", re.I)


def _question(primary):
    return _REQUEST_PREFIX.sub("", primary).strip(" ?!.")


def entity_query(primary):
    """Choose the named subject for article lookup, retaining event qualifiers."""
    question = _question(primary)
    names = []
    for match in _NAME.finditer(question):
        words = match.group().split()
        while (words and words[0].casefold() in _QUESTION_WORDS
               and not (words[0] == "The" and len(words) > 1)):
            words.pop(0)
        if words:
            names.append((" ".join(words), match.end()))
    if not names:
        return fallback_query(question)
    prefix = question[:question.rfind(names[-1][0])].rstrip()
    # A place or period can qualify an earlier event or work. Searching the last
    # name alone would turn a question about that event into a location lookup.
    if len(names) == 1 and re.search(r"\b(?:in|at|near|during|from)\s*$", prefix, re.I):
        return " ".join(w for w in question.split() if w.casefold() not in _QUESTION_WORDS)
    if len(names) > 1 and _MULTIPLE.search(question):
        return " ".join(w for w in question.split() if w.casefold() not in _QUESTION_WORDS)
    if len(names) > 1 and re.search(r"\b(?:in|at|near|during)\s+$",
                                     question[:question.rfind(names[-1][0])], re.I):
        return " ".join(name for name, _ in names)
    subject, end = names[-1]
    # Preserve a stage of an event when that stage is the subject.
    if re.search(r"\bfinal\b", question[end:], re.I):
        subject += " final"
    return subject


def search_query(primary):
    question = _question(primary)
    match = _MIXED_SUBJECT.fullmatch(question)
    if match:
        return f"{match['name']} {_GENERIC_TERMS[match['term']]}"
    if not question.isascii():
        return primary
    words = re.findall(r"[\w.+/-]+", question)
    if len(words) <= 5:
        return primary
    # A public index matches concise subjects more reliably than conversational clauses.
    # Keep the named subject plus adjacent qualifiers for discovery only. The original
    # question and all its constraints still govern evidence selection and verification.
    subject = entity_query(primary)
    pieces = question.rpartition(subject)
    tail = pieces[2] if pieces[1] else ""
    if not pieces[1] and subject.endswith(" final"):
        return subject
    words = [w for w in re.findall(r"[\w.+/-]+", tail) if w.casefold() not in _QUESTION_WORDS]
    if pieces[1]:
        # When a person or organization acts on another named subject, keep the
        # connecting action for the general index as well as the target's name.
        before = re.findall(r"\b[a-z]+\b", pieces[0].rstrip())
        has_actor = _NAME.search(pieces[0])
        verb = before[-1:] if has_actor and before and before[-1] not in _QUESTION_WORDS else []
        return " ".join([*verb, subject, *words[:4]])[:360]
    return subject


def wiki_query_scope(text):
    return f"Wikipedia search query: {text} (read up to 512 KiB of article and citation metadata)"


def query_scope(text):
    return f"Mwmbl search query: {text}"


def is_search_page(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host == SEARCH_HOST or host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
        return True
    keys = {key.casefold() for key, _ in parse_qsl(parts.query)}
    return bool({"q", "query", "search", "search_query"} & keys and parts.path.rstrip("/") in ("", "/search", "/results"))


_COLLECTION = re.compile(r"/(?:topics?|tags?|category|section|search)(?:/|$)", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_PROSPECTIVE = re.compile(r"\b(?:anticipat\w*|ahead|delay\w*|preview|scheduled|upcoming|will|postpone\w*)\b", re.I)


def lead_score(item, query):
    """Rank article-level leads ahead of listings and previews for historical questions."""
    parts = urlsplit(item["url"])
    title = item["title"]
    path = unquote(parts.path).replace("-", " ").replace("_", " ")
    words = terms(query)
    wanted_years = set(_YEAR.findall(query))
    years = set(_YEAR.findall(title + " " + path))
    has_date = bool(wanted_years & years)
    other_event = bool(wanted_years and years and not has_date)
    generic = parts.path in ("", "/") or bool(_COLLECTION.search(parts.path))
    return (4 * len(words & terms(title)) + 2 * len(words & terms(path))
            + len(words & terms(item.get("snippet", ""))) + 4 * has_date - 15 * other_event
            - 18 * generic - 10 * bool(_PROSPECTIVE.search(title + " " + path)))


def _highlighted_text(parts, maximum):
    if not isinstance(parts, list):
        return ""
    pieces = [part["value"][:maximum] for part in parts[:128]
              if isinstance(part, dict) and isinstance(part.get("value"), str)]
    return clean_text(" ".join("".join(pieces).split()), maximum)


async def search(transport, capability, query, limit, validate_url, *, upgrade_http=False):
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
        url = publisher_url(row["url"], validate_url, upgrade_http=upgrade_http)
        title = _highlighted_text(row.get("title"), 240)
        if not url or not title or url in seen or is_search_page(url):
            continue
        seen.add(url)
        items.append({"url": url, "title": title, "snippet": _highlighted_text(row.get("extract"), 500)})
    items.sort(key=lambda item: lead_score(item, query), reverse=True)
    return {"items": items[:limit]}
