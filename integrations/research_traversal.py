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


@dataclass(frozen=True)
class Candidate:
    url: str
    parent: str
    depth: int
    score: int


class LinkFrontier:
    def __init__(self, query):
        self.words = terms(query)
        self.pending = {}

    def offer(self, parent, depth, links, *, topic_references=False):
        if depth >= MAX_LINK_DEPTH:
            return
        for link in links:
            label = link["title"]
            target = urlsplit(link["url"])
            path = unquote(target.path).replace("-", " ").replace("_", " ")
            if _NAVIGATION.search(label + " " + path):
                continue
            score = (3 * len(self.words & terms(label)) + len(self.words & terms(path))
                     + bool(_REFERENCE.search(label + " " + path) or re.fullmatch(r"\[?\d{1,3}\]?", label)))
            if topic_references:
                # A library catalogue describes the entity even when its URL contains
                # only an accession number. Social profiles often lead to login forms.
                if re.search(r"(?:^|[./_-])(?:catalog(?:ue)?|authorities)(?:[./_-]|$)", target.netloc + path, re.I):
                    score += 4
                if target.hostname.removeprefix("www.") in {"facebook.com", "instagram.com", "twitter.com", "x.com"}:
                    score -= 4
            if score > 0 and target.hostname == urlsplit(parent).hostname and path.strip("/"):
                score += 1
            if score <= 0:
                continue
            candidate = Candidate(link["url"], parent, depth + 1, score)
            previous = self.pending.get(candidate.url)
            if previous is None or (candidate.score, -candidate.depth) > (previous.score, -previous.depth):
                self.pending[candidate.url] = candidate

    def pop(self, attempted):
        choices = (item for url, item in self.pending.items() if url not in attempted)
        best = max(choices, key=lambda item: (item.score, -item.depth), default=None)
        if best:
            del self.pending[best.url]
        return best
