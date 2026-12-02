"""App-owned research limits, public query variants and ordering of discovery results."""

import asyncio
from dataclasses import dataclass
import re
from urllib.parse import unquote, urlsplit

from memory.bilingual import translated_keywords
from models import BudgetExceeded, RunBudget

from .net import PublicHTTP
from .research_traversal import terms
from .sdk import IntegrationError


@dataclass(frozen=True)
class ResearchLimits:
    searches: int = 3
    pages: int = 8
    model_tokens: int = 12_000
    model_calls: int = 6
    timeout_seconds: int = 85
    retries: int = 1
    concurrency: int = 2
    recovery_reads: int = 4

    @classmethod
    def from_env(cls, env):
        bounds = {"searches": (1, 3), "pages": (1, 8), "model_tokens": (1, 12_000),
                  "model_calls": (0, 10), "timeout_seconds": (2, 85), "retries": (0, 1), "concurrency": (1, 2),
                  "recovery_reads": (0, 4)}
        values = {}
        for name, (low, high) in bounds.items():
            key = "RELAY_RESEARCH_" + name.upper()
            default = 0 if name == "recovery_reads" and env.get("RELAY_RESEARCH_PAGES") else getattr(cls, name)
            raw = env.get(key, default)
            try:
                value = int(str(raw))
            except (ValueError, TypeError):
                raise ValueError(f"{key} must be an integer between {low} and {high}") from None
            if not low <= value <= high:
                raise ValueError(f"{key} must be between {low} and {high}")
            values[name] = value
        return cls(**values)


# A single equivalent keyword query may be reviewed for a multifactor question.
# It is computed before reading external content. A source cannot add terms to it.
_WORD = re.compile(r"[^\W_][\w.+/-]*", re.UNICODE)
_FILLER = frozenset("""and are according as at be by can check compare current currently do does for from
    how in is it me of on or please search show that the this to under versus what when where whether which who with
    would you your את אם איך אל או האם בה בין לפי לגבי מה מי מול עד על עם של שלי עבור בדוק בבקשה חפש מצא""".split())
_CONDITIONS = re.compile(r"\b(?:and|including|excluding|without|under|between|must|versus|except|"
                         r"כולל|ללא|לפי|בתנאי|לעומת|בהשוואה|פרט|בין|ועד)\b|[,;]|\bו[א-ת]{2,}", re.I)
_AUTHORITY = re.compile(r"(?:^|[./_-])(?:docs?|developer|support|releases?|changelog|filings?|"
                        r"notices?|standards?|register|procurement|statistics|terms|pricing)(?:$|[./_?-])", re.I)
_LOW_VALUE = re.compile(r"(?:^|[./_-])(?:affiliate|coupons?|sponsored|reviews?|deals)(?:$|[./_?-])", re.I)


def refinement(question, *, adaptive=False):
    if "://" in question or (not adaptive and not _CONDITIONS.search(question)):
        return None
    words = _WORD.findall(question)
    if not adaptive and len(words) < 12:
        return None
    keywords = []
    seen = set()
    for word in words:
        word = word.strip("./-")
        key = word.casefold()
        if key and key not in _FILLER and key not in seen:
            seen.add(key)
            keywords.append(word)
    if len(keywords) < (1 if adaptive else 3):
        return None
    # Keep original word boundaries, product identifiers and numeric qualifiers.
    # The fixed 'official' term biases discovery, never the acceptance of evidence.
    hebrew = [word for word in keywords if re.search(r"[א-ת]", word)]
    translations = translated_keywords(hebrew, limit=4) if hebrew else []
    # Only the fixed glossary is used here, never conversation or project memory.
    prefix = "official" if translations or not hebrew else "מקור רשמי"
    variant = " ".join([prefix, *translations])
    for word in keywords:
        if len(variant) + len(word) + 1 > 360:
            break
        variant += " " + word
    return variant if variant.casefold() != question.strip().casefold() else None


def refinement_scope(query):
    return f"Additional search query: {query}"


def rank_results(items, question):
    """Rank navigational leads; title and snippet do not become evidence."""
    sought = terms(question)
    ranked = []
    for item in items:
        parts = urlsplit(item["url"])
        host = parts.hostname or ""
        path = unquote(parts.path)
        location = host + path
        overlap = len(sought & terms(item["title"] + " " + path + " " + item.get("snippet", "")))
        official_hint = bool(_AUTHORITY.search(location) or re.search(r"\.gov(?:\.[a-z]{2})?$", host))
        score = min(overlap, 8) + 3 * official_hint - 4 * bool(_LOW_VALUE.search(location))
        ranked.append((item["url"], host, score))
    # Prefer another publisher when equally pertinent hits repeat one host.
    result = []
    seen_hosts = set()
    while ranked:
        index = max(range(len(ranked)), key=lambda i: ranked[i][2] - 2 * (ranked[i][1] in seen_hosts))
        url, host, _ = ranked.pop(index)
        if url not in result:
            result.append(url)
            seen_hosts.add(host)
    return result


class ResearchModelBudget(RunBudget):
    """Apply a call ceiling to the same ledger that the gateway uses to reserve tokens."""

    def __init__(self, limits, remaining):
        super().__init__(max_tokens=limits.model_tokens, max_cost_usd=0, timeout_seconds=remaining)
        self.max_calls = limits.model_calls
        self.exhausted = False

    def reserve(self, estimate):
        try:
            if self.calls >= self.max_calls:
                raise BudgetExceeded("Research model call limit reached")
            super().reserve(estimate)
        except BudgetExceeded:
            self.exhausted = True
            raise


class ResearchTrace:
    """Count read attempts before dispatch and give in-flight reads the remaining wall time."""

    def __init__(self, limits, transport, on_activity, *, expires_at=None):
        self.limits = limits
        self.transport = transport if transport is not None else PublicHTTP()
        self.on_activity = on_activity
        if expires_at is None:
            expires_at = asyncio.get_running_loop().time() + limits.timeout_seconds
        self.deadline = expires_at - min(3, limits.timeout_seconds / 5)
        self.searches = self.page_reads = self.refinements = self.cache_hits = 0
        self.failures = {}
        self.stop = None
        self.expanded_reads = 0
        self.failed_publisher_reads = 0
        self.recovery_limit = 0
        self.recovering = False
        self.model = None

    def activity(self, stage, host=None):
        if stage in ("search", "fetch"):
            if asyncio.get_running_loop().time() >= self.deadline:
                self.stop = "time_budget"
                raise IntegrationError("research_budget", "The research time budget was exhausted")
            counter, maximum = ("searches", self.limits.searches) if stage == "search" else ("page_reads", self.limits.pages)
            if stage == "fetch" and self.recovering:
                maximum += min(self.recovery_limit, self.failed_publisher_reads)
            count = getattr(self, counter)
            if count >= maximum:
                self.stop = "search_budget" if stage == "search" else "page_budget"
                raise IntegrationError("research_budget", "The approved research read budget was exhausted")
            setattr(self, counter, count + 1)
        if self.on_activity:
            if host is None:
                self.on_activity(stage)
            else:
                self.on_activity(stage, host)

    async def request(self, method, url, **options):
        try:
            async with asyncio.timeout_at(self.deadline):
                return await self.transport.request(method, url, **options)
        except TimeoutError:
            self.stop = "time_budget"
            raise IntegrationError("research_budget", "The research time budget was exhausted") from None

    def failed(self, error):
        self.failures[error.code] = self.failures.get(error.code, 0) + 1

    def snapshot(self, reason):
        return {"stop_reason": reason, "searches": self.searches, "page_reads": self.page_reads,
                "refinements": self.refinements, "expanded_reads": self.expanded_reads, "cache_hits": self.cache_hits,
                "recovery_reads": max(0, self.page_reads - self.limits.pages),
                "failed_publisher_reads": self.failed_publisher_reads, "errors": self.failures, "model_usage": self.model.snapshot() if self.model else None}
