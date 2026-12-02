"""Bounded public web discovery through the Mwmbl index."""

from dataclasses import replace
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from .adapter_support import clean_text, http_request, json_response
from .net import NetworkDenied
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


def search_query(primary):
    match = _MIXED_SUBJECT.fullmatch(primary.strip())
    if not match:
        return primary
    return f"{match['name']} {_GENERIC_TERMS[match['term']]}"


def query_scope(text):
    return f"Mwmbl search query: {text}"


def topic_words(query):
    # Strip query scaffolding before comparing publisher pages with the subject.
    subject = re.sub(r"^מהן התוצאות העדכניות של\s+", "", fallback_query(query))
    return terms(subject) - {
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
    observed = {stem(word) for word in terms(path + " " + text)}
    # A Hebrew preposition can attach to a subject noun, as in במפקד / מפקד.
    matches = {word for word in words if word in observed or
               (re.fullmatch(r"[א-ת]{3,}", word) and "ב" + word in observed)}
    return bool(matches) and len(matches) >= min(3, (len(words) + 2) // 2)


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
