"""Deterministic destinations shared by built-in research review and execution."""

import re

from . import sports
from .source_routes import official_sources
from .research_relevance import live_topic

DEDICATED_FIRST = "Check the listed specialist provider before general search"
CITATION_READ_SCOPE = "Read further first-level publisher citations from the retrieved Wikipedia article within the shared page budget; HTTP citation and index result links may be requested only as HTTPS on the identical hostname and path"
REDIRECT_SCOPE = "Read up to 512 KiB of publisher HTML and follow at most two credential-free HTTPS redirects on the same publisher host or its www alias per result, within the page budget"
MAX_LINK_READS = 4
MAX_LINK_DEPTH = 2
LINKED_SOURCE_SCOPE = (f"GET up to {MAX_LINK_READS} additional public HTTPS reads in total for linked pages "
                       f"({MAX_LINK_DEPTH} link levels within the integration's source host policy) "
                       "and optionally a longer extract of one Wikipedia search result")


def recovery_scope(reads):
    return (f"Replace failed publisher reads with up to {reads} additional HTTPS requests to unvisited "
            "first-level citations from the retrieved Wikipedia article, within the same time and usable-source limits")


def adaptive_scope(pages):
    return f"Continue gathering evidence up to {pages} search-result page reads in total"


def fallback_routes(provider, query):
    if provider.search_provider != "duckduckgo" or not provider.discover_sources:
        return (), None
    if live_topic(query) or sports.selection(query):
        return (), None
    official = official_sources(query)
    if official:
        return official, None
    return (), "he" if re.search(r"[א-ת]", query) else "en"


def wiki_endpoint(language):
    return {"en": "https://en.wikipedia.org/w/api.php", "he": "https://he.wikipedia.org/w/api.php"}[language]
