"""Deterministic destinations shared by built-in research review and execution."""

import re

from . import sports, weather
from .source_routes import official_sources

MAX_LINK_READS = 4
MAX_LINK_DEPTH = 2
LINKED_SOURCE_SCOPE = (f"GET up to {MAX_LINK_READS} additional public HTTPS reads in total for linked pages "
                       f"({MAX_LINK_DEPTH} link levels within the integration's source host policy) "
                       "and optionally a longer extract of one Wikipedia search result")


def adaptive_scope(pages):
    return f"Continue gathering evidence up to {pages} search-result page reads in total"


def fallback_routes(provider, query):
    if provider.search_provider != "duckduckgo" or not provider.discover_sources:
        return (), None
    if weather.location(provider, query) or sports.selection(query):
        return (), None
    official = official_sources(query)
    if official:
        return official, None
    return (), "he" if re.search(r"[א-ת]", query) else "en"


def wiki_endpoint(language):
    return {"en": "https://en.wikipedia.org/w/api.php", "he": "https://he.wikipedia.org/w/api.php"}[language]
