"""Read a bounded plain-text extract for one Wikipedia search result."""

from dataclasses import replace
from datetime import datetime, timezone
from collections import Counter, defaultdict
import hashlib
import re
from urllib.parse import quote, urlencode

from .adapter_support import clean_text, http_request, json_response
from .net import MAX_RESPONSE_BYTES, NetworkDenied, NetworkUnavailable, PublicHTTP, host_of, public_resource_host
from .research_destinations import wiki_endpoint
from .research_links import MAX_LINKS, linked_url, publisher_url
from .research_relevance import technical_identifiers
from .research_traversal import discovery_terms
from .sdk import IntegrationError


_EXTRACT_CHARS = 1200
_EXTLINK_LIMIT = 8
_RESEARCH_EXTRACT_CHARS = 6000
_FULL_TEXT_CHARS = 96_000
_FULL_RESPONSE_BYTES = 192_000
WIKIMEDIA_HEADERS = {
    "Accept": "application/json",
    "User-Agent": "RelayWorkbench/1.0 (+https://github.com/RABEN-raz-ben/agents-system)",
}
WIKIMEDIA_STATUS_ERRORS = {429: ("provider_http_error", "Wikimedia rate-limited this request.")}


def wikimedia_json(response):
    """Translate MediaWiki error envelopes without exposing provider error text."""
    data = json_response(response)
    if not isinstance(data, dict) or not (data.get("error") or data.get("errors")):
        return data
    errors = [data["error"]] if data.get("error") else data["errors"]
    codes = [item.get("code") for item in errors[:16] if isinstance(item, dict)] if isinstance(errors, list) else []
    if "ratelimited" in codes:
        raise IntegrationError(*WIKIMEDIA_STATUS_ERRORS[429])
    if any(code in ("maxlag", "readonly", "cirrussearch-too-busy", "cirrussearch-backend-error") for code in codes):
        raise IntegrationError("provider_http_error", "Wikimedia temporarily could not serve this request.")
    raise IntegrationError("invalid_response", "Wikimedia returned an API error.")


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


# Article markup is untrusted navigation metadata. Extract only public citation URLs;
# their labels and surrounding article text never enter the ledger as publisher evidence.
_MARKUP_BYTES = MAX_RESPONSE_BYTES
_CITATION = re.compile(r"\{\{\s*(?:cite [^|}\n]+|citation)\s*\|", re.I)
_FIELD = re.compile(r"(?:^|\|)\s*(title|url)\s*=\s*([^|}\n]+)", re.I)
_REF = re.compile(r"""<ref\b[^>]*?\bname\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s/>]+))[^>]*>""", re.I)
_FUTURE = re.compile(r"\b(?:delay\w*|preview|upcoming|scheduled|postpon\w*|plan(?:ned|s)?)\b", re.I)


def _context(markup, pos):
    line = markup[max(0, pos - 400):pos].rsplit("\n", 1)[-1]
    return re.sub(r"<[^>]{0,240}>|\{\{[^}]{0,200}\}\}", " ", line)[-320:]


def _stems(value):
    return {w[:6] if w.isascii() and len(w) > 6 else w for w in discovery_terms(value)}



def rank_articles(items, question, subject):
    """Prefer the edition covering the requested subject over a qualified subtopic."""
    wanted = _stems(question + " " + subject)
    identifiers = technical_identifiers(question)
    def score(item):
        words = _stems(item["title"])
        # Unknown years often identify exactly the edition the question asks about.
        extras = {w for w in words - wanted if not w.isdigit()}
        title_score = 4 * len(words & wanted) - 3 * len(extras)
        snippet_score = len(wanted & _stems(item.get("snippet", "")))
        technical_matches = len(identifiers & technical_identifiers(item["title"]))
        return technical_matches, title_score, snippet_score
    return sorted(items, key=score, reverse=True)


def _article_references(page, question, *, upgrade_http=False):
    revs = page.get("revisions", [])
    if not isinstance(revs, list) or not revs or not isinstance(revs[0], dict):
        return []
    slots = revs[0].get("slots")
    main = slots.get("main") if isinstance(slots, dict) else None
    markup = main.get("content") if isinstance(main, dict) else None
    if not isinstance(markup, str):
        return []
    # A lead can cite a named reference whose URL is defined later in the article.
    by_name = defaultdict(list)
    for ref in _REF.finditer(markup):
        name = next(value for value in ref.groups() if value)
        if len(by_name[name]) < 4:
            by_name[name].append(_context(markup, ref.start()))
    words = _stems(question)
    candidates = []
    frequencies = Counter()
    seen = set()
    for match in _CITATION.finditer(markup):
        end = markup.find("}}", match.end(), match.end() + 5000)
        if end < 0:
            continue
        fields = {key.casefold(): value.strip() for key, value in _FIELD.findall(markup[match.end():end])}
        url = publisher_url(fields.get("url"), public_resource_host, upgrade_http=upgrade_http)
        title = clean_text(fields.get("title"), 200)
        if not url or not title or url in seen:
            continue
        seen.add(url)
        preceding = markup[max(0, match.start() - 128):match.start()].strip()
        ref = _REF.search(preceding)
        if ref and ref.end() == len(preceding):
            name = next(value for value in ref.groups() if value)
            context = " ".join(by_name[name])
        else:
            context = _context(markup, match.start())
        title_hits = words & _stems(title)
        context_hits = words & _stems(context)
        path_hits = words & _stems(url.replace("-", " ").replace("_", " "))
        frequencies.update(title_hits | context_hits | path_hits)
        candidates.append((url, title, title_hits, context_hits, path_hits))
    def rank(item):
        url, title, title_hits, context_hits, path_hits = item
        score = sum((4 * (word in title_hits) + 3 * (word in context_hits) + (word in path_hits))
                    / frequencies[word] ** .5 for word in title_hits | context_hits | path_hits)
        return score - 3 * bool(_FUTURE.search(title))
    candidates.sort(key=rank, reverse=True)
    return [{"url": url, "title": title} for url, title, *_ in candidates[:MAX_LINKS]]


async def read(language, item, capability, transport, activity, *, include_links=False, full_text=False, citation_question=None, upgrade_http=False):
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
        if citation_question:
            # Named citations can be defined elsewhere in the article, beyond the lead.
            params.update(prop="extracts|extlinks|revisions", rvprop="content", rvslots="main",
                          ellimit=MAX_LINKS)
            max_bytes = _MARKUP_BYTES
    else:
        length = _EXTRACT_CHARS
        params["exchars"] = length
    request_url = endpoint + "?" + urlencode(params)
    if activity:
        activity("fetch", host)
    if citation_question and include_links:
        # This separately disclosed, fixed MediaWiki request can include full citation
        # metadata. The ordinary fetch capability keeps its original byte ceiling.
        client = transport if transport is not None else PublicHTTP()
        try:
            response = await client.request("GET", request_url, allowed_hosts=(host,), headers=WIKIMEDIA_HEADERS,
                                            body=None, max_bytes=max_bytes, timeout=capability.timeout)
        except NetworkDenied:
            raise IntegrationError("destination_denied", "The article was outside the approved source policy") from None
        except NetworkUnavailable:
            raise IntegrationError("provider_unavailable", "The article could not be read within the approved budget") from None
        if response.status in WIKIMEDIA_STATUS_ERRORS:
            raise IntegrationError(*WIKIMEDIA_STATUS_ERRORS[response.status])
        if response.status != 200:
            raise IntegrationError("provider_http_error", f"The approved provider returned HTTP {response.status}")
    else:
        response = await http_request(transport, replace(capability, destinations=(host,), max_bytes=max_bytes),
                                      "GET", request_url, headers=WIKIMEDIA_HEADERS, status_errors=WIKIMEDIA_STATUS_ERRORS)
    if len(response.body) > max_bytes:
        raise IntegrationError("invalid_response", "The Wikipedia article exceeded the approved response size")
    if response.headers.get("content-type", "").partition(";")[0].lower().strip() != "application/json":
        raise IntegrationError("invalid_response", "Wikipedia did not return an article extract")
    payload = wikimedia_json(response)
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
        leads = _article_references(page, citation_question, upgrade_http=upgrade_http) if citation_question else []
        known = {row["url"] for row in leads}
        if leads:
            source["citation_links"] = leads
        source["links"] = (leads + [row for row in _references(url, page.get("extlinks"))
                                    if row["url"] not in known])[:MAX_LINKS]
    return source
