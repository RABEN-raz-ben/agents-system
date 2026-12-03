"""Fixed search providers and inert public webpage extraction."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import codecs
import hashlib
import html
import json
import re
from html.parser import HTMLParser
from urllib.parse import quote, urlencode

from .adapter_support import (
    clean_text, config_fields, http_request, json_response, list_schema, object_schema,
    require_config, text_schema,
)
from . import search_discovery, wiki_articles
from .net import MAX_RESPONSE_BYTES, NetworkDenied, domain, host_of, public_resource_host
from .research_cache import MAX_CACHE_AGE, origin_cache_seconds
from .research_links import ResearchLinks
from .sdk import Capability, IntegrationError, validate_value


_SEARCH_ENDPOINTS = {"brave": "https://api.search.brave.com/res/v1/web/search",
                     "duckduckgo": search_discovery.SEARCH_ENDPOINT}
_SKIP = {"script", "style", "template", "noscript", "svg", "iframe", "nav", "footer", "aside", "head"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_BLOCK = {"address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
          "header", "hr", "li", "main", "p", "pre", "section", "table", "tr"}
_CHARSETS = {"utf-8": "utf-8-sig", "utf8": "utf-8-sig", "us-ascii": "ascii", "ascii": "ascii",
             "windows-1255": "cp1255", "windows-1252": "cp1252", "iso-8859-8": "iso8859-8",
             "iso-8859-1": "iso8859-1"}
_TABLES = {"text/csv": "csv", "text/tab-separated-values": "tsv"}
_HTML = {"text/html", "application/xhtml+xml"}
_TEXT = {"text/plain", "text/markdown"}
_SOURCE_ERRORS = {
    202: ("partial_source", "The source has not returned a complete representation"),
    206: ("partial_source", "The source returned only part of the requested document"),
    401: ("blocked_source", "The source requires authorization or denies public access"),
    403: ("blocked_source", "The source requires authorization or denies public access"),
    429: ("rate_limited", "The source rate-limited this request"),
}
_DATE_FIELDS = {"article:published_time": "published_at", "datepublished": "published_at",
                "article:modified_time": "updated_at", "datemodified": "updated_at"}
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?)?\Z", re.I)
_CHALLENGE_TITLE = re.compile(r"(?:just a moment[. …]*|checking your browser[. …]*|access denied|"
                              r"verify (?:that )?you are human|security checkpoint|403 forbidden|404 not found|page not found)", re.I)
_PAYWALL = re.compile(r"(?:subscribe to (?:continue reading|read (?:the |this )?(?:full )?article)|"
                      r"sign in to (?:continue reading|read the full (?:article|story))|יש להתחבר כדי לקרוא את הכתבה המלאה)[.!]?", re.I)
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
     "media_type": text_schema(80, minimum=1), "truncated": {"type": "boolean"},
     "published_at": text_schema(40), "updated_at": text_schema(40),
     "locations": list_schema(object_schema({
         "label": text_schema(120), "start": {"type": "integer", "minimum": 0, "maximum": _TEXT_LIMIT},
         "end": {"type": "integer", "minimum": 1, "maximum": _TEXT_LIMIT},
     }, ("label", "start", "end")), 32),
     "cache_max_age_seconds": {"type": "integer", "minimum": 0, "maximum": MAX_CACHE_AGE}},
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
        self.dates = {}
        self._has_cell = False
        self._table_depth = 0
        self._table_headers = ""
        self._row_start = None
        self._cell_types = []
        self.password_field = False
        self.descriptions = []
        self.image_captions = []
        self.has_article_metadata = False
        self._article_json = False

    def _meta_date(self, attrs):
        props = dict(attrs)
        description_key = (props.get("property") or props.get("name") or "").lower()
        if description_key in {"description", "og:description"}:
            self._description(props.get("content"))
        tag = (props.get("property") or props.get("itemprop") or "").lower()
        field = _DATE_FIELDS.get(tag)
        value = props.get("content") or ""
        if field and _ISO_DATE.fullmatch(value):
            try:
                datetime.fromisoformat(value)
            except ValueError:
                return
            # Multiple incompatible dates are ambiguous.
            if field not in self.dates:
                self.dates[field] = value
            elif self.dates[field] != value:
                self.dates[field] = None

    def _description(self, value):
        if isinstance(value, str) and 20 <= len(value) <= 1500 and len(self.descriptions) < 3:
            text = " ".join(value.split())
            if text not in self.descriptions:
                self.descriptions.append(text)

    def _article_description(self, chunk):
        if len(chunk) > 48_000:
            return
        try:
            document = json.loads(chunk)
        except (ValueError, RecursionError):
            return
        if not isinstance(document, dict):
            return
        # Nested recommendations may describe a different article.
        if document.get("@type") in ("Article", "NewsArticle", "ReportageNewsArticle", "ScholarlyArticle"):
            self.has_article_metadata = True
            self._description(document.get("description"))
            images = document.get("image")
            images = images if isinstance(images, list) else [images]
        elif document.get("@context") in ("https://schema.org", "http://schema.org"):
            images = document.get("@graph")
            if not isinstance(images, list) or not images or len(images) > 24 or not all(
                    isinstance(image, dict) and image.get("@type") == "ImageObject" for image in images):
                return
        else:
            return
        # Standalone publisher galleries are used only on pages declaring an article.
        for image in images[:24]:
            if not isinstance(image, dict) or image.get("@type") != "ImageObject":
                continue
            caption = image.get("caption") or image.get("description")
            if isinstance(caption, str) and 20 <= len(caption) <= 1500 and len(self.image_captions) < 8:
                text = " ".join(re.sub(r"</?(?:p|em|strong|i|b)>", "", caption, flags=re.I).split())
                if text not in self.image_captions:
                    self.image_captions.append(text)

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._article_json = (self._excluded == ["head"] and
                                  (dict(attrs).get("type") or "").lower() == "application/ld+json")
        if tag == "meta" and self._excluded == ["head"]:
            self._meta_date(attrs)
        if tag == "input" and not self._excluded and (dict(attrs).get("type") or "").lower() == "password":
            self.password_field = True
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
        elif tag == "table":
            self._table_depth += 1
            self._table_headers = ""
            self._row_start = None
            self.body.append("\n")
        elif tag == "tr":
            self.body.append("\n")
            self._has_cell = False
            self._cell_types = []
            self._row_start = len(self.body) if self._table_depth == 1 else None
        elif tag in {"th", "td"}:
            if self._has_cell:
                self.body.append(" | ")
            self._has_cell = True
            if self._row_start is not None:
                if len(self._cell_types) >= 16 or any(name in {"rowspan", "colspan"} and value != "1" for name, value in attrs):
                    self._row_start = None
                    self._table_headers = ""
                else:
                    self._cell_types.append(tag)
            # Preserve explicit span information. A cell spanning two columns
            # must not look like a single value under the first column's heading.
            for name, value in attrs:
                if name in {"rowspan", "colspan"} and value != "1" and value and value.isdecimal() and len(value) <= 4:
                    self.body.append(f"[{name}={value}] ")
        elif tag == "a" and self.links is not None:
            self.links.start(attrs)
        elif tag in _BLOCK:
            self.body.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "script":
            self._article_json = False
        if tag == "title":
            self._title_depth = max(0, self._title_depth - 1)
        if self._excluded:
            if tag in self._excluded:
                closed = len(self._excluded) - 1 - self._excluded[::-1].index(tag)
                del self._excluded[closed:]
            return
        if tag == "a" and self.links is not None:
            self.links.end()
        if tag == "tr" and self._row_start is not None:
            if self._cell_types and all(cell == "th" for cell in self._cell_types):
                header = " ".join("".join(self.body[self._row_start:]).split())
                self._table_headers = (len(self._cell_types), header) if 0 < len(header) <= 160 else ""
            elif (self._table_headers and len(self._cell_types) == self._table_headers[0]
                  and all(cell == "td" for cell in self._cell_types)):
                self.body.insert(self._row_start, f"[Columns: {self._table_headers[1]}]\n")
            self._row_start = None
        if tag == "table":
            self._table_depth = max(0, self._table_depth - 1)
            self._table_headers = ""
            self._row_start = None
        if tag in _BLOCK:
            self.body.append("\n")

    def handle_data(self, text):
        if self._article_json:
            self._article_description(text)
        if self._title_depth:
            self.title.append(text)
        elif not self._excluded:
            self.body.append(text)
            if self.links is not None:
                self.links.text(text)


_PUBLISHER_TYPOGRAPHY = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "\u00a0": " "})


def _distinct_descriptions(descriptions, visible):
    def normalized(text):
        return " ".join(text.translate(_PUBLISHER_TYPOGRAPHY).casefold().split())

    body = normalized(visible)
    kept = []
    for value in sorted(descriptions, key=len, reverse=True):
        key = normalized(value)
        if key not in body and not any(other.startswith(key) for other, _ in kept):
            kept.append((key, value))
    return [value for _, value in kept]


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


def _source_text(payload, content_type, research, *, truncated=False):
    if not research:
        return payload.decode("utf-8", errors="replace")
    charset = re.search(r'(?:^|;)\s*charset\s*=\s*"?([a-z0-9_.-]+)', content_type)
    encoding = _CHARSETS.get(charset.group(1)) if charset else "utf-8-sig"
    if not encoding:
        raise IntegrationError("invalid_encoding", "The source declares an unsupported text encoding")
    try:
        return codecs.getincrementaldecoder(encoding)().decode(payload, final=not truncated)
    except UnicodeError:
        raise IntegrationError("invalid_encoding", "The source could not be decoded using its declared encoding") from None


def _document_passages(document, limit):
    parts, locations = [], []
    position = 0
    for section in document["sections"]:
        label = section["label"]
        part = f"[{label}]\n" + clean_text(section["text"], limit)
        locations.append((position, position + len(part), label))
        parts.append(part)
        position += len(part) + 1
    return "\n".join(parts), locations


def excerpt_location(source, excerpt):
    """Return the parser's original page/row groups overlapped by a stored quotation."""
    if not source.get("locations") or not excerpt:
        return None
    offset = source["text"].find(excerpt)
    if offset < 0:
        return None
    labels = [item["label"] for item in source["locations"]
              if item["end"] > offset and item["start"] < offset + len(excerpt)]
    if len(labels) > 1:
        return f"{labels[0]} … {labels[-1]}"
    return labels[0] if labels else None


def research_document_reader(broker, project):
    """Bind the one supported binary format to the existing project-scoped broker."""
    if broker is None:
        return None

    async def read_pdf(payload):
        from execution.protocol import ExecutionError
        from memory.ingestion import parse_document

        try:
            return await parse_document("source.pdf", payload, broker, project)
        except ExecutionError as error:
            raise IntegrationError(error.code, "The isolated parser could not read this PDF") from None

    return read_pdf


class WebProvider:
    def __init__(self, config):
        config_fields(config, ("search_provider", "allowed_hosts"), ("language", "discover_sources"))
        provider = config["search_provider"]
        language = config.get("language", "en")
        allowed = config["allowed_hosts"]
        self.document_reader = None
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
                host = public_resource_host(url) if research else host_of(url)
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
        if self.search_provider == "brave":
            if not credential:
                raise IntegrationError("credential_required", "Brave Search requires a scoped subscription token")
            headers = {"Accept": "application/json", "X-Subscription-Token": credential}
            url = self.search_endpoint + "?" + urlencode({"q": query, "count": limit})
            payload = json_response(await http_request(transport, self.capabilities["search"], "GET", url, headers=headers))
        else:
            url = self.search_endpoint + "?" + urlencode({
                "action": "query", "format": "json", "formatversion": 2, "list": "search",
                "srsearch": query, "srlimit": limit, "srnamespace": 0,
            })
            response = await http_request(transport, self.capabilities["search"], "GET", url,
                                          headers=wiki_articles.WIKIMEDIA_HEADERS,
                                          status_errors=wiki_articles.WIKIMEDIA_STATUS_ERRORS)
            payload = wiki_articles.wikimedia_json(response)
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

    async def read_research_source(self, url, *, transport=None, include_links=False, select_text=None, publisher_read=False):
        """Credential-free GET of one selected URL within an approved research run."""
        links = ResearchLinks(url, lambda candidate: self._source_host(candidate, research=True)) if include_links else None
        source, _ = await self._read(url, transport, research=True, links=links, select_text=select_text, publisher_read=publisher_read)
        if links is not None:
            source["links"] = links.items
        return source

    async def _read(self, url, transport, *, research=False, links=None, select_text=None, publisher_read=False):
        host = self._source_host(url, research=research)
        capability = replace(self.capabilities["fetch"], destinations=(host,))
        accept = "text/html,application/xhtml+xml,text/plain,text/markdown"
        if research:
            accept += ",text/csv,text/tab-separated-values"
            if self.document_reader is not None:
                accept += ",application/pdf"
        response = await http_request(transport, capability, "GET", url, headers={"Accept": accept},
                                      status_errors=_SOURCE_ERRORS if research else None)
        if research and response.url != url:
            final_host = self._source_host(response.url, research=True)
            if final_host != host and not (publisher_read and final_host.removeprefix("www.") == host.removeprefix("www.")):
                raise IntegrationError("destination_denied", "Publisher destination changed host")
            url = response.url
            if links is not None:
                links.page_url = url
        content_type = response.headers.get("content-type", "").lower()
        media = content_type.partition(";")[0].strip()
        input_limit = MAX_RESPONSE_BYTES if publisher_read and media in _HTML else capability.max_bytes
        if type(response.body) is not bytes or len(response.body) > input_limit:
            raise IntegrationError("limit", "The public source exceeded its input byte limit")
        truncated = response.truncated
        dates = {}
        locations = []
        text = ""
        if research and (media == "application/pdf" or media in _TABLES):
            if media == "application/pdf":
                if self.document_reader is None:
                    raise IntegrationError("parser_unavailable", "PDF research requires the isolated document parser")
                if not response.body.startswith(b"%PDF-"):
                    raise IntegrationError("invalid_document", "The source did not contain a PDF")
                document = await self.document_reader(response.body)
            else:
                from execution.document_parser import InvalidDocument, parse_text
                try:
                    header = re.search(r'(?:^|;)\s*header\s*=\s*"?(present|absent)\b', content_type)
                    context = {"present": "Columns", "absent": None}[header[1]] if header else "First record"
                    document = parse_text(response.body, _TABLES[media], header_context=context)
                except InvalidDocument:
                    raise IntegrationError("invalid_document", "The tabular source could not be extracted safely") from None
            title = host
            visible, locations = _document_passages(document, capability.max_bytes)
            truncated = document["truncated"]
        elif media in _TEXT | _HTML:
            text = _source_text(response.body, content_type, research, truncated=truncated)
            try:
                if media in _HTML:
                    parser = _PageText(links)
                    parser.feed(text)
                    parser.close()
                    title = _lines(" ".join(parser.title))
                    visible = _lines("".join(parser.body))
                    if research and (_CHALLENGE_TITLE.fullmatch(title)
                                     or (parser.password_field and title.casefold() in {"login", "log in", "sign in"})
                                     or (len(visible) < 2000 and any(_PAYWALL.fullmatch(line) for line in visible.splitlines()))):
                        raise IntegrationError("blocked_source", "The source returned an access or verification page")
                    dates = {key: value for key, value in parser.dates.items() if value is not None}
                    if research and select_text is not None and (response.truncated or parser.descriptions or parser.image_captions):
                        summaries = _distinct_descriptions(parser.descriptions, visible)
                        prefix = []
                        for label, value in [("Publisher headline", clean_text(title, _TITLE_LIMIT)),
                                             *[("Publisher description", value) for value in summaries],
                                             *[("Publisher image caption", value) for value in parser.image_captions if parser.has_article_metadata and value not in visible]]:
                            if value:
                                start = sum(len(line) + 1 for line in prefix)
                                line = f"{label}: {value}"
                                prefix.append(line)
                                locations.append((start, start + len(line), label))
                        if prefix:
                            visible = "\n".join([*prefix, visible])
                else:
                    visible = _lines(text)
                    title = visible.split("\n", 1)[0]
            except (ValueError, AssertionError, RecursionError):
                raise IntegrationError("invalid_response", "The document could not be extracted safely") from None
        else:
            raise IntegrationError("unsupported_content", "The approved URL did not return a supported document")
        visible = clean_text(visible, input_limit if select_text is not None else _TEXT_LIMIT + 1)
        if not visible:
            raise IntegrationError("empty_source", "The approved page had no extractable text")
        truncated |= len(visible) > _TEXT_LIMIT
        offset = 0
        if len(visible) > _TEXT_LIMIT and select_text is not None:
            passage = select_text(visible)
            if isinstance(passage, str) and passage.strip() and passage in visible:
                offset = visible.index(passage)
                visible = passage
        source = {
            "url": url, "title": clean_text(title, _TITLE_LIMIT) or host, "text": visible[:_TEXT_LIMIT],
            "retrieved_at": datetime.now(timezone.utc).isoformat(), "sha256": hashlib.sha256(response.body).hexdigest(),
            "media_type": media, "truncated": truncated,
        }
        if locations:
            end = offset + len(source["text"])
            source["locations"] = [{"start": max(start, offset) - offset, "end": min(stop, end) - offset, "label": label}
                                   for start, stop, label in locations if stop > offset and start < end]
        if research:
            source.update(dates, cache_max_age_seconds=origin_cache_seconds(response.headers))
        return source, text

    async def snapshot(self, url, *, transport=None):
        source, text = await self._read(url, transport)
        if source["media_type"] in {"text/html", "application/xhtml+xml"}:
            markup = text
        else:
            markup = f"<pre>{html.escape(text)}</pre>"
        # Intended only for the network-disabled browser broker, not Relay's own origin.
        return {"url": source["url"], "title": source["title"], "html": markup}
