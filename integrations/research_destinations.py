"""Deterministic destinations shared by built-in research review and execution."""

import re

from . import sports, weather
from .source_routes import official_sources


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
