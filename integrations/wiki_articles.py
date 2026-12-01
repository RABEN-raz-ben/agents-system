"""Read a bounded plain-text extract for one Wikipedia search result."""

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from urllib.parse import quote, urlencode

from .adapter_support import clean_text, http_request, json_response
from .net import host_of, public_resource_host
from .research_destinations import wiki_endpoint
from .research_links import linked_url
from .sdk import IntegrationError


_EXTRACT_CHARS = 1200
_EXTLINK_LIMIT = 8
_RESEARCH_EXTRACT_CHARS = 6000
_FULL_TEXT_CHARS = 96_000
_FULL_RESPONSE_BYTES = 192_000


def _references(article_url, rows):
    if not isinstance(rows, list):
        return []
    links = []
    seen = {article_url}
    for row in rows[:_EXTLINK_LIMIT]:
        if not isinstance(row, dict):
            continue
        url = linked_url("", row.get("url"), public_resource_host)
        if url and url not in seen:
            links.append({"url": url, "title": "External reference"})
            seen.add(url)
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
        params.update(prop="extracts|extlinks", exintro=1, ellimit=_EXTLINK_LIMIT, elprotocol="https")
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
        source["links"] = _references(url, page.get("extlinks"))
    return source
