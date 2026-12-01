"""Project-filtered, bounded lexical and local semantic retrieval."""

from __future__ import annotations

import asyncio
from collections import Counter
import math
import re
import sqlite3
import unicodedata
from dataclasses import dataclass

from .embeddings import BATCH_SIZE, EmbeddingSettings, EmbeddingUnavailable, OllamaEmbeddings, decode_vector, encode_vector
from .retrieval import STOPWORDS, WORDS
from . import bilingual as terminology

MAX_CANDIDATES = 384
MAX_COLD_VECTORS = 64
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_HEBREW_MARKS = re.compile(r"[\u0591-\u05bd\u05bf-\u05c2\u05c4-\u05c5\u05c7]")
_HEBREW_WORD = re.compile(r"[\u05d0-\u05ea]+")
_HEBREW_PREFIXES = frozenset("והבכלמש")
_QUESTION = frozenset("can could does did has have how should was were what when where which who will why would איזה איך כיצד מתי האם למה מדוע".split())


def _words(text):
    plain = _HEBREW_MARKS.sub("", unicodedata.normalize("NFKC", text).casefold())
    return terminology.personal_name_terms(match.group() for match in WORDS.finditer(plain)
                 if 1 < len(match.group()) <= 80 and match.group() not in STOPWORDS)


def _variant(word):
    if len(word) >= 5 and word[0] in _HEBREW_PREFIXES and _HEBREW_WORD.fullmatch(word):
        return word[1:]
    if len(word) >= 5 and word.isascii() and word.isalpha():
        if word.endswith("ies"):
            return word[:-3] + "y"
        if word.endswith("s") and not word.endswith(("ss", "us", "is")):
            return word[:-1]
    return None


def _counts(words, title_weight):
    exact = Counter(words)
    approximate = {word: float(value) * title_weight for word, value in exact.items()}
    for word, value in exact.items():
        alternate = _variant(word)
        if alternate is not None:
            approximate[alternate] = max(approximate.get(alternate, 0), 0.6 * value * title_weight)
    return approximate


def _frequency(term, counts):
    primary = counts.get(term, 0)
    similar = counts.get(_variant(term), 0)
    return max(primary, 0.6 * similar)


def _truncate(text, size):
    return text.encode("utf-8")[:size].decode("utf-8", errors="ignore")


def _similarity(query, vector):
    return math.fsum(a * b for a, b in zip(query, vector, strict=True))


@dataclass(frozen=True)
class Match:
    score: float
    coverage: float
    title: float
    phrase: bool


def _lexical(query_words, documents):
    """Score exact and normalized term matches with corpus rarity and title weights."""
    terms = tuple(dict.fromkeys(word for word in query_words if word not in _QUESTION))[:40]
    if not terms:
        return [Match(0.0, 0.0, 0.0, False)] * len(documents)
    phrase = " ".join(terms)
    corpus = []
    frequencies = Counter()
    for title_words, body_words in documents:
        title_counts, body_counts = _counts(title_words, 2.5), _counts(body_words, 1.0)
        title_hits = [_frequency(term, title_counts) for term in terms]
        hits = [heading + _frequency(term, body_counts) for term, heading in zip(terms, title_hits, strict=True)]
        frequencies.update(term for term, hit in zip(terms, hits, strict=True) if hit)
        coverage = sum(hit > 0 for hit in hits) / len(terms)
        title_coverage = sum(hit > 0 for hit in title_hits) / len(terms)
        exact_phrase = len(terms) > 1 and (
            f" {phrase} " in f" {' '.join(title_words)} " or f" {phrase} " in f" {' '.join(body_words)} "
        )
        corpus.append((hits, coverage, title_coverage, exact_phrase))
    weights = [1 + math.log((1 + len(documents)) / (1 + frequencies[term])) for term in terms]
    results = []
    for hits, coverage, title_coverage, exact_phrase in corpus:
        raw = math.fsum(weight * (hit / (1.25 + hit)) for weight, hit in zip(weights, hits, strict=True))
        results.append(Match(raw / (raw + 2.2), coverage, title_coverage, exact_phrase))
    return results


def _prepare(query, candidates, limit, rerank, bilingual):
    if (not isinstance(query, str) or not query.strip() or len(query) > 500
            or len(candidates) > MAX_CANDIDATES or type(limit) is not int or not 1 <= limit <= 32
            or type(rerank) is not bool):
        raise ValueError("Invalid retrieval limits")
    query = _truncate(query.strip(), 1600)
    titles = [_truncate(row.get("title") or "", 600) for row in candidates]
    excerpts = [_truncate(row.get("excerpt", row.get("content")) or "", 3200) for row in candidates]
    words = _words(query)
    documents = [(_words(title), _words(excerpt)) for title, excerpt in zip(titles, excerpts, strict=True)]
    lexical = _lexical(words, documents)
    translations = terminology.score(words[:40], documents) if bilingual else [0.0] * len(candidates)
    return query, titles, excerpts, lexical, translations


def _rank(candidates, limit, rerank, lexical, translations, semantic, reason):
    method = "bilingual_lexical" if any(translations) else "lexical"
    if semantic:
        method = "hybrid"
    elif reason:
        method = "lexical_fallback"
    ranked = []
    for index, match in enumerate(lexical):
        cosine = max(-1.0, min(1.0, semantic[index])) if index in semantic else None
        strength = max(0.0, (cosine - 0.42) / 0.58) if cosine is not None else 0.0
        local = max(match.score, translations[index])
        if not local and not strength:
            continue
        score = 0.72 * local + 0.28 * strength if semantic else local
        if rerank and match.score:
            score += 0.1 * match.coverage + 0.045 * match.title + 0.06 * match.phrase
        ranked.append((score, index, cosine))
    ranked.sort(key=lambda entry: (-entry[0], -lexical[entry[1]].score, entry[1]))
    result = []
    for score, index, cosine in ranked[:limit]:
        # Index-only identifiers stay within the storage and retrieval layers.
        row = {key: value for key, value in candidates[index].items() if key != "embedding_fingerprint"}
        result.append({**row, "score": round(min(score, 1.0), 6),
                       "lexical_score": round(lexical[index].score, 6),
                       "bilingual_score": round(translations[index], 6),
                       "semantic_score": round(cosine, 6) if cosine is not None else None})
    return {"method": method, "items": result, "embedded": len(semantic), "candidates": len(candidates),
            "degraded": reason}


def search_local(query, candidates, *, limit=5, bilingual=True, rerank=False):
    """Rank a bounded collection already filtered by the caller, without I/O or inference."""
    _, _, _, lexical, translations = _prepare(query, candidates, limit, rerank, bilingual)
    return _rank(candidates, limit, rerank, lexical, translations, {}, None)


class Hybrid:
    def __init__(self, provider=None, *, cache=None, bilingual=False):
        self.provider = provider
        self.cache = cache
        self.bilingual = bilingual
        self._slot = asyncio.Lock()

    @classmethod
    def from_env(cls, env, *, cache=None, transport=None, bilingual=False):
        settings = EmbeddingSettings.from_env(env)
        return cls(OllamaEmbeddings(settings, transport=transport) if settings else None, cache=cache, bilingual=bilingual)

    @property
    def available(self):
        """Whether the administrator configured a local embedding provider."""
        return self.provider is not None

    def _cache_load(self, model_key, keys):
        if self.cache is None or not keys:
            return {}
        try:
            return self.cache.load_embeddings(model_key, keys)
        except sqlite3.Error:
            return {}

    def _cache_save(self, model_key, entries):
        if self.cache is not None and entries:
            try:
                self.cache.save_embeddings(model_key, entries)
            except sqlite3.Error:
                pass

    async def _semantic(self, query, texts, candidates, local_scores):
        if self._slot.locked():
            return {}, "embedding_busy"
        fingerprints = [row.get("embedding_fingerprint") for row in candidates]
        identifiers = {index: key for index, key in enumerate(fingerprints)
                       if isinstance(key, str) and _FINGERPRINT.fullmatch(key)}
        similarities = {}
        reason = None
        async with self._slot:
            try:
                async with asyncio.timeout(self.provider.settings.timeout):
                    async with self.provider.client() as client:
                        model_key = await self.provider.model_key(client)
                        query_vector, = await self.provider.embed(client, [query])
                        if model_key != await self.provider.model_key(client):
                            return {}, "embedding_model_changed"
                        dimensions = len(query_vector)
                        cached = self._cache_load(model_key, list(dict.fromkeys(identifiers.values())))
                        for index, key in identifiers.items():
                            vector = decode_vector(cached.get(key), dimensions)
                            if vector is not None:
                                similarities[index] = _similarity(query_vector, vector)
                        cold = sorted(
                            (index for index in range(len(texts)) if index not in similarities and texts[index]),
                            key=lambda index: (-local_scores[index], index),
                        )[:MAX_COLD_VECTORS]
                        for offset in range(0, len(cold), BATCH_SIZE):
                            indices = cold[offset:offset + BATCH_SIZE]
                            vectors = await self.provider.embed(client, [texts[index] for index in indices])
                            if any(len(vector) != dimensions for vector in vectors):
                                raise EmbeddingUnavailable("Local embedding model changed dimensions")
                            if model_key != await self.provider.model_key(client):
                                return {}, "embedding_model_changed"
                            saved = {}
                            for index, vector in zip(indices, vectors, strict=True):
                                similarities[index] = _similarity(query_vector, vector)
                                if index in identifiers:
                                    saved[identifiers[index]] = encode_vector(vector)
                            self._cache_save(model_key, saved)
            except TimeoutError:
                reason = "embedding_timeout"
            except EmbeddingUnavailable:
                reason = "embedding_unavailable"
        if len(similarities) < len(texts) and reason is None:
            reason = "embedding_partial"
        return similarities, reason

    async def search(self, query, candidates, *, limit=8, rerank=False):
        """Rank authorized candidates. The store owns access checks and status filtering."""
        query, titles, excerpts, lexical, translations = _prepare(query, candidates, limit, rerank, self.bilingual)
        semantic, reason = {}, None
        if self.provider and candidates:
            texts = [_truncate(title + "\n" + excerpt if title else excerpt, 3600).strip()
                     for title, excerpt in zip(titles, excerpts, strict=True)]
            local_scores = [max(match.score, translated) for match, translated in zip(lexical, translations, strict=True)]
            semantic, reason = await self._semantic(query, texts, candidates, local_scores)
        return _rank(candidates, limit, rerank, lexical, translations, semantic, reason)
