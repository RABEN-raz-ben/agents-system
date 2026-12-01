"""Deterministic retrieval tests. The benchmark's loopback mode measures real embeddings."""

import asyncio
from hashlib import sha256
import json
import unittest

import httpx

from memory.embeddings import EmbeddingSettings, decode_vector, encode_vector
from memory.hybrid import Hybrid, MAX_COLD_VECTORS
from scripts.benchmark_memory import FIXTURE, FixtureCache, measure

URL = "http://127.0.0.1:11434/api/embed"
MODEL = "local-test:latest"
SETTINGS = {"MEMORY_EMBED_URL": URL, "MEMORY_EMBED_MODEL": MODEL}
SEMANTIC_DOCS = [
    {"id": "matching", "chunk_id": "matching-1", "project": "one", "category": "decision",
     "trust": "user", "title": "גיבויים", "excerpt": "עותק לשחזור", "source": {"kind": "note"},
     "revision": 2, "embedding_fingerprint": sha256(b"matching-1-v2").hexdigest()},
    {"id": "wrong", "chunk_id": "wrong-1", "project": "one", "category": "issue",
     "trust": "observed", "title": "מודעות", "excerpt": "שינוי תצוגה", "source": {"kind": "task"},
     "revision": 1, "embedding_fingerprint": sha256(b"wrong-1").hexdigest()},
]


class FakeOllama:
    def __init__(self, *, inventory=None, embed_response=None):
        self.calls = []
        self.digest = "a" * 64
        self.inventory = inventory
        self.embed_response = embed_response

    def __call__(self, request):
        self.calls.append(request)
        if request.url.path == "/api/tags":
            inventory = self.inventory if self.inventory is not None else [{"name": MODEL, "digest": self.digest}]
            return httpx.Response(200, json={"models": inventory})
        assert request.url.path == "/api/embed" and request.method == "POST"
        payload = json.loads(request.content)
        assert payload["model"] == MODEL and payload["truncate"] is False
        assert request.headers.get("authorization") is None
        if self.embed_response is not None:
            return self.embed_response
        embeddings = [[0.0, 1.0] if "מודעות" in value else [1.0, 0.0] for value in payload["input"]]
        return httpx.Response(200, json={"model": MODEL, "embeddings": embeddings})


class EmbeddingSettingsTests(unittest.TestCase):
    def test_literal_loopback_and_installed_model_syntax(self):
        self.assertIsNone(EmbeddingSettings.from_env({}))
        self.assertEqual(EmbeddingSettings(URL, "local-test").model, MODEL)
        self.assertEqual(EmbeddingSettings("http://[::1]:11500/api/embed", MODEL).timeout, 4)
        for invalid in (
            "https://127.0.0.1:11434/api/embed", "http://localhost:11434/api/embed", "http://127.0.0.1:65536/api/embed",
            "http://public.example/api/embed", "http://10.0.0.10/api/embed", "http://[::ffff:127.0.0.1]:11434/api/embed",
            "http://127.0.0.1/api/embed?url=http://example.com", "http://127.0.0.1@evil.example/api/embed",
            "http://127.0.0.1/api/tags", "http://127.0.0.1:11434/api/embed#x", "http://127.0.0.1/%61pi/embed",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                EmbeddingSettings(invalid, MODEL)
        for invalid in ("local-test:cloud", "local-test:7b-cloud", "hf.co/external", "cloud", ""):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                EmbeddingSettings(URL, invalid)
        for invalid in (float("nan"), float("inf"), .1, 31):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                EmbeddingSettings(URL, MODEL, invalid)
        with self.assertRaises(ValueError):
            EmbeddingSettings.from_env({"MEMORY_EMBED_URL": URL})

    def test_invalid_cached_vectors_are_ignored(self):
        self.assertEqual(decode_vector(encode_vector((0.0, 1.0)), 2), (0.0, 1.0))
        self.assertIsNone(decode_vector(encode_vector((1.0,)), 2))
        self.assertIsNone(decode_vector(encode_vector((1.0, 1.0)), 2))
        self.assertIsNone(decode_vector(encode_vector((0.0, float("nan"))), 2))


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def test_english_hebrew_fixture_offline_quality_gate(self):
        corpus = json.loads(FIXTURE.read_text(encoding="utf-8"))
        result = await measure(Hybrid(), corpus, rerank=True)
        self.assertEqual(result["methods"], {"lexical": 16})
        self.assertEqual(result["groups"]["en"]["top1"], 6)
        self.assertEqual(result["groups"]["he"]["top1"], 6)
        self.assertEqual(result["groups"]["cross"]["recall_at_3"], 0)

    async def test_redacted_cache_metadata_and_semantic_model_revision(self):
        service = FakeOllama()
        cache = FixtureCache()
        engine = Hybrid.from_env(SETTINGS, cache=cache, transport=httpx.MockTransport(service))
        self.assertTrue(engine.available)
        result = await engine.search("restore an offline backup", SEMANTIC_DOCS)
        self.assertEqual(result["method"], "hybrid")
        self.assertEqual(result["embedded"], len(SEMANTIC_DOCS))
        self.assertIsNone(result["degraded"])
        self.assertEqual(len(result["items"]), 1)
        hit = result["items"][0]
        self.assertEqual(hit["id"], "matching")
        self.assertEqual(hit["chunk_id"], "matching-1")
        self.assertEqual(hit["revision"], 2)
        self.assertEqual(hit["source"], {"kind": "note"})
        self.assertEqual(hit["trust"], "user")
        self.assertEqual(hit["lexical_score"], 0.0)
        self.assertEqual(hit["semantic_score"], 1.0)
        self.assertNotIn("embedding_fingerprint", hit)
        self.assertEqual(set(next(iter(cache.by_model.values()))),
                         {row["embedding_fingerprint"] for row in SEMANTIC_DOCS})
        self.assertEqual(sum(req.url.path == "/api/embed" for req in service.calls), 2)
        model_key = next(iter(cache.by_model))
        service.calls.clear()
        await engine.search("different query", SEMANTIC_DOCS)
        self.assertEqual(sum(req.url.path == "/api/embed" for req in service.calls), 1)
        self.assertEqual(len(cache.by_model), 1)
        service.digest = "b" * 64
        service.calls.clear()
        await engine.search("different query", SEMANTIC_DOCS)
        self.assertEqual(sum(req.url.path == "/api/embed" for req in service.calls), 2)
        self.assertEqual(len(cache.by_model), 2)
        self.assertIn(model_key, cache.by_model)

    async def test_missing_or_remote_inventory_forbids_embedding_text(self):
        for inventory in (
            [], [{"name": MODEL}],
            [{"name": MODEL, "digest": "c" * 64, "remote_host": "https://example.com"}],
            [{"name": MODEL, "digest": "c" * 64, "remote_model": "service"}],
        ):
            with self.subTest(inventory=inventory):
                service = FakeOllama(inventory=inventory)
                engine = Hybrid.from_env(SETTINGS, transport=httpx.MockTransport(service))
                result = await engine.search("גיבויים", SEMANTIC_DOCS)
                self.assertEqual(result["method"], "lexical_fallback")
                self.assertEqual(result["degraded"], "embedding_unavailable")
                self.assertEqual(result["items"][0]["id"], "matching")
                self.assertEqual([req.url.path for req in service.calls], ["/api/tags"])
                self.assertEqual(service.calls[0].content, b"")

    async def test_no_redirect_or_invalid_vectors(self):
        for response in (
            httpx.Response(307, headers={"location": "https://external.invalid"}),
            httpx.Response(200, json={"model": MODEL, "embeddings": [[False, 1]]}),
            httpx.Response(200, json={"model": MODEL, "embeddings": [[0, 0]]}),
            httpx.Response(200, content=b'{"model":"local-test:latest","embeddings":[[NaN,1]]}'),
            httpx.Response(200, json={"model": "other", "embeddings": [[1, 0]]}),
            httpx.Response(200, content=b"a" * (2 * 1024 * 1024 + 1)),
        ):
            with self.subTest(response=response):
                service = FakeOllama(embed_response=response)
                engine = Hybrid.from_env(SETTINGS, transport=httpx.MockTransport(service))
                result = await engine.search("גיבויים", SEMANTIC_DOCS)
                self.assertEqual(result["embedded"], 0)
                self.assertEqual(result["items"][0]["id"], "matching")
                self.assertEqual([req.url.path for req in service.calls], ["/api/tags", "/api/embed"])
                self.assertTrue(all(req.url.host == "127.0.0.1" for req in service.calls))

    async def test_whole_job_timeout_preserves_lexical_results(self):
        service = FakeOllama()

        async def slow(request):
            if request.url.path == "/api/embed":
                await asyncio.sleep(2)
            return service(request)

        settings = {**SETTINGS, "MEMORY_EMBED_TIMEOUT_SECONDS": "1"}
        engine = Hybrid.from_env(settings, transport=httpx.MockTransport(slow))
        result = await engine.search("גיבויים", SEMANTIC_DOCS)
        self.assertEqual(result["method"], "lexical_fallback")
        self.assertEqual(result["degraded"], "embedding_timeout")
        self.assertEqual(result["items"][0]["id"], "matching")

    async def test_completed_embedding_batches_survive_a_later_timeout(self):
        service = FakeOllama()
        cache = FixtureCache()
        rows = [{"id": str(i), "excerpt": f"candidate {i}",
                 "embedding_fingerprint": sha256(str(i).encode()).hexdigest()} for i in range(9)]

        async def slow_final(request):
            if b"candidate 8" in request.content:
                await asyncio.sleep(2)
            return service(request)

        settings = {**SETTINGS, "MEMORY_EMBED_TIMEOUT_SECONDS": "1"}
        engine = Hybrid.from_env(settings, cache=cache, transport=httpx.MockTransport(slow_final))
        result = await engine.search("candidate", rows)
        self.assertEqual(result["method"], "hybrid")
        self.assertEqual(result["degraded"], "embedding_timeout")
        self.assertEqual(result["embedded"], 8)
        self.assertEqual(len(next(iter(cache.by_model.values()))), 8)

    async def test_model_change_during_query_refuses_cached_vectors(self):
        cache = FixtureCache()
        service = FakeOllama()

        def change_after_embedding(request):
            response = service(request)
            if request.url.path == "/api/embed":
                service.digest = "b" * 64
            return response

        engine = Hybrid.from_env(SETTINGS, cache=cache, transport=httpx.MockTransport(change_after_embedding))
        result = await engine.search("גיבויים", SEMANTIC_DOCS)
        self.assertEqual(result["method"], "lexical_fallback")
        self.assertEqual(result["degraded"], "embedding_model_changed")
        self.assertEqual(cache.by_model, {})

    async def test_extra_concurrent_request_uses_lexical_without_waiting(self):
        started = asyncio.Event()
        proceed = asyncio.Event()
        service = FakeOllama()

        async def delayed(request):
            if request.url.path == "/api/embed":
                started.set()
                await proceed.wait()
            return service(request)

        engine = Hybrid.from_env(SETTINGS, transport=httpx.MockTransport(delayed))
        first = asyncio.create_task(engine.search("גיבויים", SEMANTIC_DOCS))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            second = await engine.search("גיבויים", SEMANTIC_DOCS)
            self.assertEqual(second["method"], "lexical_fallback")
            self.assertEqual(second["degraded"], "embedding_busy")
        finally:
            proceed.set()
        self.assertEqual((await first)["method"], "hybrid")

    async def test_bounds_and_partial_cold_coverage(self):
        service = FakeOllama()
        engine = Hybrid.from_env(SETTINGS, transport=httpx.MockTransport(service))
        result = await engine.search("restore", [])
        self.assertFalse(service.calls)
        self.assertEqual(result["method"], "lexical")
        rows = [{"id": str(i), "excerpt": "content"} for i in range(MAX_COLD_VECTORS + 1)]
        result = await engine.search("restore", rows, limit=1)
        self.assertEqual(result["embedded"], MAX_COLD_VECTORS)
        self.assertEqual(result["degraded"], "embedding_partial")
        self.assertEqual(len(result["items"]), 1)
        self.assertLessEqual(max(len(json.loads(req.content)["input"]) for req in service.calls if req.content), 8)
        with self.assertRaisesRegex(ValueError, "limits"):
            await engine.search("request", rows * 6)
        with self.assertRaisesRegex(ValueError, "limits"):
            await engine.search("request", rows, limit=33)
