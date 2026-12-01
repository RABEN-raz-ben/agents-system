"""Fixed search providers and inert public webpage extraction."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import html
from html.parser import HTMLParser
from urllib.parse import quote, urlencode

from .adapter_support import (
    clean_text, config_fields, http_request, json_response, list_schema, object_schema,
    require_config, text_schema,
)
from . import search_discovery
from .net import NetworkDenied, domain, host_of
from .research_links import ResearchLinks
from .sdk import Capability, IntegrationError, validate_value


_SEARCH_ENDPOINTS = {"brave": "https://api.search.brave.com/res/v1/web/search",
                     "duckduckgo": search_discovery.SEARCH_ENDPOINT}
_SKIP = {"script", "style", "template", "noscript", "svg", "iframe", "nav", "footer", "aside", "head"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK = {"address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
          "header", "hr", "li", "main", "p", "pre", "section", "table", "td", "tr"}
_TITLE_LIMIT = 240
_TEXT_LIMIT = 14_000
_SOURCE_URL_LIMIT = 2048
_SEARCH_ITEM = object_schema(
    {"url": text_schema(_SOURCE_URL_LIMIT, minimum=1), "title": text_schema(_TITLE_LIMIT, minimum=1), "snippet": text_schema(500)},
    ("url", "title", "snippet"),
)
_SOURCE = object_schema(
    {"url": text_schema(_SOURCE_URL_LIMIT, minimum=1), "title": text_schema(_TITLE_LIMIT, minimum=1),
     "text": text_schema(_TEXT_LIMIT, minimum=1), "retrieved_at": text_schema(50, minimum=1),
     "sha256": text_schema(64, minimum=64),
     "media_type": text_schema(80, minimum=1), "truncated": {"type": "boolean"}},
    ("url", "title", "text", "retrieved_at", "sha256", "media_type", "truncated"),
)


class _PageText(HTMLParser):
    def __init__(self, links=None):
        super().__init__(convert_charrefs=True)
        self.links = links
        self._excluded = []
        self._title_depth = 0
        self.title = []
        self.body = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._title_depth += 1
        if tag in _VOID:
            if tag in _BLOCK and not self._excluded:
                self.body.append("\n")
            return
        if self._excluded or tag in _SKIP or any(
            name == "hidden" or (name == "aria-hidden" and (value or "").lower() == "true") for name, value in attrs
        ):
            if len(self._excluded) >= 128:
                raise ValueError("Excessive hidden HTML nesting")
            self._excluded.append(tag)
        elif tag == "a" and self.links is not None:
            self.links.start(attrs)
        elif tag in _BLOCK:
            self.body.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self._title_depth = max(0, self._title_depth - 1)
        if self._excluded:
            if tag in self._excluded:
                closed = len(self._excluded) - 1 - self._excluded[::-1].index(tag)
                del self._excluded[closed:]
            return
        if tag == "a" and self.links is not None:
            self.links.end()
        if tag in _BLOCK:
            self.body.append("\n")

    def handle_data(self, text):
        if self._title_depth:
            self.title.append(text)
        elif not self._excluded:
            self.body.append(text)
            if self.links is not None:
                self.links.text(text)


def _lines(text):
    return "\n".join(line for raw in text.splitlines() if (line := " ".join(raw.split())))


def _excerpt(text, length):
    parser = _PageText()
    try:
        parser.feed(text)
        parser.close()
    except (ValueError, RecursionError):
        return ""
    return clean_text(_lines(" ".join(parser.body)), length)


class WebProvider:
    def __init__(self, config):
        config_fields(config, ("search_provider", "allowed_hosts"), ("language", "discover_sources"))
        provider = config["search_provider"]
        language = config.get("language", "en")
        allowed = config["allowed_hosts"]
        self.discover_sources = config.get("discover_sources", False)
        require_config(type(self.discover_sources) is bool)
        require_config(provider in ("brave", "wikimedia", "duckduckgo") and language in ("en", "he"))
        require_config(type(allowed) is list and len(allowed) <= 16 and (allowed or self.discover_sources))
        try:
            hosts = tuple(domain(part) for part in allowed)
        except NetworkDenied:
            raise IntegrationError("invalid_config", "Web retrieval requires exact public DNS hosts") from None
        require_config(len(hosts) == len(set(hosts)))
        self.search_provider = provider
        self.search_endpoint = _SEARCH_ENDPOINTS.get(provider, f"https://{language}.wikipedia.org/w/api.php")
        self.search_host = host_of(self.search_endpoint)
        self.config = {"search_provider": provider, "allowed_hosts": list(hosts), "language": language,
                       "discover_sources": self.discover_sources}
        self.capabilities = {
            "search": Capability("search", "Search public sources", object_schema(
                {"query": text_schema(360, minimum=1), "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
                ("query",),
            ), object_schema({"items": list_schema(_SEARCH_ITEM, 10)}, ("items",)), destinations=(self.search_host,),
                effect="external_communication", description=f"Send the approved public search query to GET {self.search_endpoint}."),
            "fetch": Capability("fetch", "Read a public webpage", object_schema(
                                {"url": text_schema(_SOURCE_URL_LIMIT, minimum=1)}, ("url",)),
                                _SOURCE, max_bytes=192_000, destinations=hosts or ("No configured source hosts",),
                                description="Send a credential-free GET to the exact approved URL and retain text with provenance."),
        }

    def approval_targets(self, name, args):
        if name == "search":
            self._search_query(args)
            return (f"GET {self.search_endpoint}",)
        if name == "fetch":
            self._source_host(args["url"])
            return (f"GET {args['url']}",)
        raise IntegrationError("capability_denied", "Web capability is unavailable")

    async def invoke(self, name, args, *, credential=None, transport=None):
        if name not in self.capabilities:
            raise IntegrationError("capability_denied", "Web capability is unavailable")
        validate_value(self.capabilities[name].input_schema, args)
        if name == "search":
            return await self._search(args, credential, transport)
        source, _ = await self._read(args["url"], transport)
        return source

    @staticmethod
    def _search_query(args):
        query = args["query"]
        if not query.strip() or clean_text(query, 360) != query:
            raise IntegrationError("invalid_arguments", "Invalid public search query")
        return query

    def _source_host(self, url, *, research=False):
        try:
            if isinstance(url, str) and len(url) <= _SOURCE_URL_LIMIT:
                host = host_of(url)
                if (research and self.discover_sources) or host in self.config["allowed_hosts"]:
                    return host
        except NetworkDenied:
            pass
        raise IntegrationError("destination_denied", "Web retrieval requires an approved public HTTPS URL")

    async def _search(self, args, credential, transport):
        query = self._search_query(args)
        limit = args.get("limit", 5)
        if self.search_provider == "duckduckgo":
            return await search_discovery.search(
                transport, self.capabilities["search"], query, limit,
                lambda url: self._source_host(url, research=True),
            )
        headers = {"Accept": "application/json"}
        if self.search_provider == "brave":
            if not credential:
                raise IntegrationError("credential_required", "Brave Search requires a scoped subscription token")
            headers["X-Subscription-Token"] = credential
            url = self.search_endpoint + "?" + urlencode({"q": query, "count": limit})
        else:
            url = self.search_endpoint + "?" + urlencode({
                "action": "query", "format": "json", "formatversion": 2, "list": "search",
                "srsearch": query, "srlimit": limit, "srnamespace": 0,
            })
        payload = json_response(await http_request(transport, self.capabilities["search"], "GET", url, headers=headers))
        try:
            rows = payload["web"]["results"] if self.search_provider == "brave" else payload["query"]["search"]
            if not isinstance(rows, list):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise IntegrationError("invalid_response", "The search provider returned no usable result list") from None
        items = []
        for row in rows[:limit]:
            if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                continue
            title = clean_text(html.unescape(row["title"]), _TITLE_LIMIT).strip()
            if not title:
                continue
            try:
                if self.search_provider == "wikimedia":
                    result_url = f"https://{self.search_host}/wiki/" + quote(row["title"].replace(" ", "_"), safe="()")
                else:
                    result_url = row.get("url", "")
                self._source_host(result_url, research=True)
            except (IntegrationError, UnicodeEncodeError):
                continue
            summary = row.get("snippet", "") if self.search_provider == "wikimedia" else row.get("description", "")
            snippet = _excerpt(summary[:4000], 500) if isinstance(summary, str) else ""
            items.append({"url": result_url, "title": title, "snippet": snippet})
        return {"items": items}

    async def read_research_source(self, url, *, transport=None, include_links=False, select_text=None):
        """Credential-free GET of one selected URL within an approved research run."""
        links = ResearchLinks(url, lambda candidate: self._source_host(candidate, research=True)) if include_links else None
        source, _ = await self._read(url, transport, research=True, links=links, select_text=select_text)
        if links is not None:
            source["links"] = links.items
        return source

    async def _read(self, url, transport, *, research=False, links=None, select_text=None):
        host = self._source_host(url, research=research)
        capability = replace(self.capabilities["fetch"], destinations=(host,))
        response = await http_request(
            transport, capability, "GET", url,
            headers={"Accept": "text/html,application/xhtml+xml,text/plain,text/markdown"},
        )
        content_type = response.headers.get("content-type", "").lower()
        media = content_type.partition(";")[0].strip()
        if media not in {"text/html", "application/xhtml+xml", "text/plain", "text/markdown"}:
            raise IntegrationError("unsupported_content", "The approved URL did not return a supported webpage")
        text = response.body.decode("utf-8", errors="replace")
        try:
            if media in {"text/html", "application/xhtml+xml"}:
                parser = _PageText(links)
                parser.feed(text)
                parser.close()
                title = _lines(" ".join(parser.title))
                visible = _lines("".join(parser.body))
            else:
                visible = _lines(text)
                title = visible.split("\n", 1)[0]
        except (ValueError, RecursionError):
            raise IntegrationError("invalid_response", "The document could not be extracted safely") from None
        visible = clean_text(visible, capability.max_bytes if select_text is not None else _TEXT_LIMIT + 1)
        if not visible:
            raise IntegrationError("empty_source", "The approved page had no extractable text")
        truncated = len(visible) > _TEXT_LIMIT
        if truncated and select_text is not None:
            passage = select_text(visible)
            if isinstance(passage, str) and passage.strip() and passage in visible:
                visible = passage
        source = {
            "url": url, "title": clean_text(title, _TITLE_LIMIT) or host, "text": visible[:_TEXT_LIMIT],
            "retrieved_at": datetime.now(timezone.utc).isoformat(), "sha256": hashlib.sha256(response.body).hexdigest(),
            "media_type": media, "truncated": truncated,
        }
        return source, text

    async def snapshot(self, url, *, transport=None):
        source, text = await self._read(url, transport)
        if source["media_type"] in {"text/html", "application/xhtml+xml"}:
            markup = text
        else:
            markup = f"<pre>{html.escape(text)}</pre>"
        # Intended only for the network-disabled browser broker, not Relay's own origin.
        return {"url": source["url"], "title": source["title"], "html": markup}
