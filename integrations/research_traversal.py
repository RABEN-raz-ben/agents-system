"""Rank links found in retrieved documents for one bounded public research run."""

from dataclasses import dataclass
import re
from urllib.parse import unquote, urlsplit

from .research_destinations import MAX_LINK_DEPTH

_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = frozenset("""and are does for from how into online search the this what when where which who with
    חפש באינטרנט ברשת בדוק מידע מה מהם איזה איך כמה האם של על את""".split())
_REFERENCE = re.compile(r"\b(?:sources?|references?|citations?|reports?|papers?|stud(?:y|ies)|data(?:set)?|"
                        r"publications?|documentation|manual|guides?|faq|read more|מקור(?:ות)?|מחקר|נתונים|תיעוד|פרסום)\b", re.I)
_NAVIGATION = re.compile(r"\b(?:privacy|cookies?|sign in|log in|subscribe|advertis(?:ing|ement)|"
                         r"פרטיות|התחברות|הרשמה|עוגיות)\b", re.I)


def terms(text):
    return {word for word in _WORDS.findall(text.casefold()) if len(word) > 1 and word not in _STOP}


_QUERY_PREFIX = re.compile(r"^\s*(?:please\s+)?(?:search (?:the web|the internet|online)|look (?:it )?up|check online)"
                           r"(?:\s+for\b)?[\s:,-]+", re.I)
_IRREGULAR = {"won": "win", "winner": "win", "wrote": "write", "written": "write", "writer": "write",
              "built": "build", "held": "hold", "beat": "defeat", "beats": "defeat", "beaten": "defeat",
              "launched": "launch"}


def discovery_terms(value):
    """Normalize search scaffolding and verb inflections only when ranking navigation."""
    words = terms(_QUERY_PREFIX.sub("", value)) - {"did", "was", "were", "whom"}
    result = set()
    for word in words:
        if word.isascii() and len(word) > 3:
            if word.endswith("ies") and len(word) > 4:
                word = word[:-3] + "y"
            elif word.endswith("ed") and len(word) > 5 and word not in _IRREGULAR:
                word = word[:-2]
            elif word.endswith("s") and not word.endswith(("ss", "us", "is")) and word not in _IRREGULAR:
                word = word[:-1]
        result.add(_IRREGULAR.get(word, word))
    return result


@dataclass(frozen=True)
class Candidate:
    url: str
    parent: str
    depth: int
    score: int


class LinkFrontier:
    def __init__(self, query):
        self.words = discovery_terms(query)
        self.pending = {}

    def offer(self, parent, depth, links, *, citation_order=None):
        if depth >= MAX_LINK_DEPTH:
            return
        for link in links:
            label = link["title"]
            target = urlsplit(link["url"])
            path = unquote(target.path).replace("-", " ").replace("_", " ")
            if _NAVIGATION.search(label + " " + path):
                continue
            score = (3 * len(self.words & discovery_terms(label)) + len(self.words & discovery_terms(path))
                     + bool(_REFERENCE.search(label + " " + path) or re.fullmatch(r"\[?\d{1,3}\]?", label)))
            if citation_order and link["url"] in citation_order:
                # These references occur in the retrieved article, ordered by their
                # citation title and the surrounding text of their use in the article.
                score += max(0, 28 - 4 * citation_order[link["url"]])
            if score and target.hostname == urlsplit(parent).hostname and path.strip("/"):
                score += 1
            if not score:
                continue
            candidate = Candidate(link["url"], parent, depth + 1, score)
            previous = self.pending.get(candidate.url)
            if previous is None or (candidate.score, -candidate.depth) > (previous.score, -previous.depth):
                self.pending[candidate.url] = candidate

    def pop(self, attempted, *, independent=False, allowed=None):
        choices = (item for url, item in self.pending.items() if url not in attempted
                   and (allowed is None or url in allowed and item.depth == 1))
        attempted_hosts = {urlsplit(url).hostname for url in attempted} if independent else set()
        years = {word for word in self.words if re.fullmatch(r"(?:19|20)\d{2}", word)}
        def priority(item):
            target = urlsplit(item.url)
            score = item.score
            if independent:
                if target.hostname in attempted_hosts:
                    score -= 12
                if target.hostname == "web.archive.org" and "*" in target.path:
                    score -= 30
                explicit_years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", target.path))
                if years and explicit_years and not years.intersection(explicit_years):
                    score -= 18
            return score, -item.depth
        best = max(choices, key=priority, default=None)
        if best:
            del self.pending[best.url]
        return best
