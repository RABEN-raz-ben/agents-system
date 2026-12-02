"""Read a bounded plain-text extract for one Wikipedia search result."""

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import re
import unicodedata
from urllib.parse import quote, unquote, urlencode, urlsplit

from .adapter_support import clean_text, http_request, json_response
from .net import host_of, public_resource_host
from .research_destinations import wiki_endpoint
from .research_links import MAX_LINKS, linked_url
from .sdk import IntegrationError
from .source_routes import fallback_query


_EXTRACT_CHARS = 1200
_RESEARCH_EXTRACT_CHARS = 6000
_FULL_TEXT_CHARS = 96_000
_FULL_RESPONSE_BYTES = 192_000


def topic_key(value):
    """Normalize a definition/mechanism question for exact article-title selection."""
    value = fallback_query(value).casefold()
    value = re.sub(r"^(?:איך (?:עובד(?:ת|ים|ות)?|פועל(?:ת|ים|ות)?)|מה[וי]|מי (?:הוא|היא))\s+", "", value)
    value = re.sub(r"^how (?:does|do) (.+) work$", r"\1", value)
    return " ".join(unicodedata.normalize("NFKC", value).replace("_", " ").split())


def select_results(items, subject):
    """Use the exact article when present; preserve the search order for open questions."""
    key = topic_key(subject)
    for item in items:
        if key and topic_key(item["title"]) == key:
            return [item]
    return items


def publisher_score(topic, english_title, source):
    """Rank the fetched passage and publisher title against locally known topic names."""
    def words(text):
        return " ".join(re.findall(r"[^\W_]+(?:[+#]+)?", unicodedata.normalize("NFKC", text).casefold()))

    title = " " + words(source.get("title", "")) + " "
    body = " " + words(source.get("excerpt", source.get("text", ""))[:12_000]) + " "
    score = 0
    for name in (topic, english_title):
        if not name or not (phrase := words(name)):
            continue
        needle = " " + phrase + " "
        count = body.count(needle)
        if count:
            score = max(score, 4 * (needle in title) + 2 + min(count, 3))
    return score


def _english_title(rows):
    # lllang and lllimit request exactly one English title in the article response.
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    title = rows[0].get("title")
    if (rows[0].get("lang") != "en" or not isinstance(title, str) or not 1 <= len(title) <= 240
            or not title.isprintable() or clean_text(title, 240) != title
            or not re.search(r"[A-Za-z]", title) or any(char in title for char in "#|[]{}<>")):
        return None
    return title


def _references(article_url, article_title, rows, english_title=None):
    if not isinstance(rows, list):
        return []
    links = []
    seen = {article_url}
    for row in rows[:MAX_LINKS]:
        if not isinstance(row, dict):
            continue
        url = linked_url("", row.get("url"), public_resource_host)
        if url and url not in seen:
            # MediaWiki returns URLs without citation titles. Keep the parent
            # topic and publisher available to the frontier as navigation hints.
            label = f"External reference · {host_of(url)} · {article_title}"
            links.append({"url": url, "title": label.encode()[:200].decode(errors="ignore")})
            seen.add(url)
    if english_title:
        # English URLs often name the topic in their path or publisher domain.
        # The alias ranks existing references locally, including for Hebrew queries.
        words = set(re.findall(r"[a-z0-9]+", english_title.casefold())) - {"a", "an", "the", "of", "in", "and"}

        def overlap(link):
            target = urlsplit(link["url"])
            publisher_path = target.hostname + " " + unquote(target.path)
            return len(words.intersection(re.findall(r"[a-z0-9]+", publisher_path.casefold())))

        links.sort(key=overlap, reverse=True)
    return links


async def read(language, item, capability, transport, activity, *, include_links=False, full_text=False):
    endpoint = wiki_endpoint(language)
    host = host_of(endpoint)
    title = item["title"]
    if (not isinstance(title, str) or not 1 <= len(title) <= 240 or not title.isprintable()
            or clean_text(title, 240) != title or any(char in title for char in "#|[]{}<>")):
        raise IntegrationError("invalid_response", "The search result had an invalid Wikipedia title")
    url = f"https://{host}/wiki/" + quote(title.replace(" ", "_"), safe="()")
    if item["url"] != url:
        raise IntegrationError("invalid_response", "The Wikipedia article did not match the selected result")
    pageid = item.get("pageid")
    if full_text and (include_links or type(pageid) is not int or pageid <= 0):
        raise IntegrationError("invalid_arguments", "A longer read requires the previously retrieved Wikipedia page ID")
    max_bytes = 32_768
    params = {
        "action": "query", "format": "json", "formatversion": 2, "prop": "extracts",
        "explaintext": 1, "titles": title,
    }
    if full_text:
        length = _FULL_TEXT_CHARS
        max_bytes = _FULL_RESPONSE_BYTES
    elif include_links:
        length = _RESEARCH_EXTRACT_CHARS
        params.update(prop="extracts|extlinks", exintro=1, ellimit=MAX_LINKS, elprotocol="https")
        if language == "he":
            params.update(prop="extracts|extlinks|langlinks", lllang="en", lllimit=1)
    else:
        length = _EXTRACT_CHARS
        params["exchars"] = length
    request_url = endpoint + "?" + urlencode(params)
    if activity:
        activity("fetch", host)
    response = await http_request(transport, replace(capability, destinations=(host,), max_bytes=max_bytes),
                                  "GET", request_url, headers={"Accept": "application/json"})
    if len(response.body) > max_bytes:
        raise IntegrationError("invalid_response", "The Wikipedia article exceeded the approved response size")
    if response.headers.get("content-type", "").partition(";")[0].lower().strip() != "application/json":
        raise IntegrationError("invalid_response", "Wikipedia did not return an article extract")
    payload = json_response(response)
    try:
        pages = payload["query"]["pages"]
        if type(pages) is not list or len(pages) != 1:
            raise ValueError
        page = pages[0]
        if (page["title"] != title or type(page["pageid"]) is not int or page["pageid"] <= 0
                or (full_text and page["pageid"] != pageid)
                or type(page["ns"]) is not int or page["ns"] != 0 or "missing" in page):
            raise ValueError
        cleaned = clean_text(page["extract"], length + 1)
        text = cleaned[:length].strip()
        if not text:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise IntegrationError("invalid_response", "Wikipedia returned no matching readable article") from None
    source = {
        "url": url, "title": title, "pageid": page["pageid"], "text": text,
        "truncated": not full_text or len(cleaned) > length,
        "sha256": hashlib.sha256(response.body).hexdigest(),
        "retrieved_at": datetime.now(timezone.utc).isoformat(), "media_type": "application/json",
    }
    if include_links:
        alias = _english_title(page.get("langlinks")) if language == "he" else None
        source["links"] = _references(url, title, page.get("extlinks"), alias)
        if alias:
            source["english_title"] = alias
    return source
