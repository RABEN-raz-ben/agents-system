"""Collect bounded, visible link labels without issuing requests."""

import re
from urllib.parse import quote, urljoin, urlsplit

from .adapter_support import clean_text
from .net import NetworkDenied
from .sdk import IntegrationError


MAX_LINKS = 32
_LABEL_LIMIT = 200
_GENERIC_WORDS = frozenset("""the a of to for next previous prev back up down home index read click here
    more view details page link go to continue main menu navigation table contents
    הבא הקודם הבאה הקודמת חזרה עוד קרא קראו כאן לחץ לחצו עמוד דף הבית תוכן עניינים""".split())


def _label_score(title):
    words = set(re.findall(r"[^\W\d_]+", title.casefold())) - _GENERIC_WORDS
    return min(len(words), 8)


def linked_url(page_url, href, validate_url):
    if not isinstance(href, str) or not 1 <= len(href) <= 2048:
        return None
    path = href.partition("#")[0]
    # Query strings can carry tracking or signed access parameters. Fragments
    # alone point back into the document already retrieved.
    if not path or "?" in path or "\\" in path or any(not c.isprintable() or c.isspace() for c in path):
        return None
    try:
        url = urljoin(page_url, path)
        if not url.isascii():
            url = quote(url, safe=":/%[]@!$&'()*+,;=-._~")
        if len(url) > 2048:
            return None
        validate_url(url)
        return url
    except (IntegrationError, NetworkDenied, ValueError):
        return None


def publisher_url(value, validate_url, *, upgrade_http=False):
    if upgrade_http and isinstance(value, str) and value.startswith("http://"):
        try:
            target = urlsplit(value)
            if target.port is not None or target.username is not None or target.password is not None or target.query:
                return None
        except ValueError:
            return None
        value = "https://" + value[len("http://"):]
    return linked_url("", value, validate_url)


class ResearchLinks:
    def __init__(self, page_url, validate_url):
        self.page_url = page_url
        self.validate_url = validate_url
        self.items = []
        self._by_url = {}
        self._url = None
        self._label = ""

    def start(self, attrs):
        self._url, self._label = None, ""
        hrefs = [value for key, value in attrs if key == "href"]
        if len(hrefs) == 1:
            url = linked_url(self.page_url, hrefs[0], self.validate_url)
            if url != self.page_url and (url in self._by_url or len(self.items) < MAX_LINKS):
                self._url = url

    def text(self, value):
        if self._url and len(self._label) < _LABEL_LIMIT:
            self._label += value[:_LABEL_LIMIT - len(self._label)]

    def end(self):
        title = clean_text(" ".join(self._label.split()), _LABEL_LIMIT)
        title = title.encode("utf-8")[:_LABEL_LIMIT].decode("utf-8", errors="ignore").rstrip()
        if self._url and title:
            existing = self._by_url.get(self._url)
            if existing is None:
                row = {"url": self._url, "title": title}
                self.items.append(row)
                self._by_url[self._url] = row
            elif _label_score(title) > _label_score(existing["title"]):
                existing["title"] = title
        self._url, self._label = None, ""
