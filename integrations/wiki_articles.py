"""Read a bounded plain-text extract for one Wikipedia search result."""

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from urllib.parse import quote, urlencode

from .adapter_support import clean_text, http_request, json_response
from .net import host_of
from .research_destinations import wiki_endpoint
from .sdk import IntegrationError


_EXTRACT_CHARS = 1200


async def read(language, item, capability, transport, activity):
    endpoint = wiki_endpoint(language)
    host = host_of(endpoint)
    title = item["title"]
    if (not isinstance(title, str) or not 1 <= len(title) <= 240 or not title.isprintable()
            or clean_text(title, 240) != title or any(char in title for char in "#|[]{}<>")):
        raise IntegrationError("invalid_response", "The search result had an invalid Wikipedia title")
    url = f"https://{host}/wiki/" + quote(title.replace(" ", "_"), safe="()")
    if item["url"] != url:
        raise IntegrationError("invalid_response", "The Wikipedia article did not match the selected result")
    request_url = endpoint + "?" + urlencode({
        "action": "query", "format": "json", "formatversion": 2, "prop": "extracts",
        "explaintext": 1, "exchars": _EXTRACT_CHARS, "titles": title,
    })
    if activity:
        activity("fetch", host)
    response = await http_request(transport, replace(capability, destinations=(host,), max_bytes=32_768),
                                  "GET", request_url, headers={"Accept": "application/json"})
    if response.headers.get("content-type", "").partition(";")[0].lower().strip() != "application/json":
        raise IntegrationError("invalid_response", "Wikipedia did not return an article extract")
    payload = json_response(response)
    try:
        pages = payload["query"]["pages"]
        if type(pages) is not list or len(pages) != 1:
            raise ValueError
        page = pages[0]
        if (page["title"] != title or type(page["pageid"]) is not int or page["pageid"] <= 0
                or type(page["ns"]) is not int or page["ns"] != 0 or "missing" in page):
            raise ValueError
        text = clean_text(page["extract"], _EXTRACT_CHARS).strip()
        if not text:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise IntegrationError("invalid_response", "Wikipedia returned no matching readable article") from None
    return {
        "url": url, "title": title, "text": text, "truncated": True,
        "sha256": hashlib.sha256(response.body).hexdigest(),
        "retrieved_at": datetime.now(timezone.utc).isoformat(), "media_type": "application/json",
    }
