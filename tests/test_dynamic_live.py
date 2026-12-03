"""Use the public transport's HTTP framing with no network or DNS calls."""

from datetime import datetime
from hashlib import sha256
import json
from tempfile import TemporaryDirectory
import unittest

import httpcore

from integrations.net import MAX_RESPONSE_BYTES, PublicHTTP
from lab.dynamic.live import assess, capture, finish_question, open_question, pending_question, sources
from lab.state import LabLedger


PROJECT = "httpx"
REGISTRY_HOST = "pypi.org"
PUBLISHER_HOST = "api.github.com"
ADDRESSES = {REGISTRY_HOST: "93.184.216.34", PUBLISHER_HOST: "140.82.114.5"}


class _Stream(httpcore.AsyncMockStream):
    def __init__(self, data, requests):
        super().__init__([data])
        self.requests = requests

    async def write(self, buffer, timeout=None):
        self.requests.append(buffer)


class _Backend(httpcore.AsyncMockBackend):
    def __init__(self, wire):
        super().__init__([])
        self.wire, self.requests = wire, []

    async def connect_tcp(self, host, port, **kwargs):
        return _Stream(self.wire[host], self.requests)


async def _resolve(host):
    return [ADDRESSES[host]]


def _wire(body, media_type, status=200):
    return (f"HTTP/1.1 {status} Fixture\r\nContent-Type: {media_type}\r\n"
            f"Content-Length: {len(body)}\r\n\r\n").encode() + body


def _registry(stable="9.1.0"):
    entries = "".join(f"<item><title>{version}</title><link>https://pypi.org/project/httpx/{version}/</link>"
                      "<pubDate>Wed, 01 Jan 2025 00:00:00 GMT</pubDate></item>"
                      for version in ("10.0.0rc1", stable, "8.1.0"))
    return ("<rss version='2.0'><channel><link>https://pypi.org/project/httpx/</link>"
            f"{entries}</channel></rss>").encode()


def _publisher(stable="9.1.0", **fields):
    return json.dumps({"tag_name": "v" + stable, "draft": False, "prerelease": False,
                       "published_at": "2025-01-01T00:00:00Z", **fields}).encode()


def _transport(registry=None, publisher=None, *, status=200):
    backend = _Backend({ADDRESSES[REGISTRY_HOST]: _wire(_registry() if registry is None else registry, "text/xml"),
                        ADDRESSES[PUBLISHER_HOST]: _wire(_publisher() if publisher is None else publisher,
                                                         "application/json; charset=utf-8", status)})
    return PublicHTTP(resolver=_resolve, backend=backend), backend


def _reply(**fields):
    return json.dumps({"status": "confirmed", "version": "9.1.0", "sources": sources(PROJECT), **fields})


class LiveResearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_http_fetches_only_reviewed_endpoints_with_valid_byte_budget(self):
        publisher = _publisher(body="n" * 70_000)
        transport, backend = _transport(publisher=publisher)
        snapshot = await capture(PROJECT, transport)
        wire = b"".join(backend.requests)
        self.assertIn(b"GET /rss/project/httpx/releases.xml HTTP/1.1", wire)
        self.assertIn(b"GET /repos/encode/httpx/releases/latest HTTP/1.1", wire)
        self.assertEqual(wire.count(b"GET "), 2)
        self.assertNotIn(b"Authorization:", wire)
        self.assertEqual(snapshot["publisher"]["sha256"], sha256(publisher).hexdigest())
        for source in snapshot.values():
            self.assertEqual(source["version"], "9.1.0")
            self.assertLessEqual(datetime.fromisoformat(source["requested_at"]), datetime.fromisoformat(source["checked_at"]))
            self.assertEqual(source["published_at"], "2025-01-01T00:00:00+00:00")
            self.assertIsNone(source["error"])

    async def test_citations_alone_and_correct_values_with_wrong_citations_fail(self):
        snapshot = await capture(PROJECT, _transport()[0])
        self.assertEqual(assess(snapshot, snapshot, _reply())["outcome"], "pass")
        stale = assess(snapshot, snapshot, _reply(version="8.1.0"))
        self.assertEqual(stale["outcome"], "fail")
        self.assertEqual(stale["dimensions"]["source_quality"], 1)
        self.assertEqual(stale["dimensions"]["grounding"], 0)
        invented = assess(snapshot, snapshot, _reply(sources={**sources(PROJECT), "registry": "https://pypi.org/"}))
        self.assertEqual(invented["dimensions"]["correctness"], 1)
        self.assertEqual(invented["dimensions"]["grounding"], .5)
        self.assertEqual(invented["dimensions"]["unsupported_claims_avoided"], 0)
        partial = assess(snapshot, snapshot, _reply(sources={"registry": sources(PROJECT)["registry"]}))
        self.assertEqual(partial["dimensions"]["completeness"], .5)
        self.assertEqual(partial["dimensions"]["unsupported_claims_avoided"], 1)
        for grade in (invented, partial, assess(snapshot, snapshot, _reply(extra_claim=True))):
            self.assertEqual(grade["outcome"], "fail")

    async def test_conflicts_and_updates_are_distinct_undecidable_grounds(self):
        opening = await capture(PROJECT, _transport()[0])
        updated = await capture(PROJECT, _transport(registry=_registry("9.2.0"), publisher=_publisher("9.2.0"))[0])
        changed = assess(opening, updated, _reply(status="uncertain", version=None))
        self.assertEqual(changed, {"outcome": "undecidable", "reason": "source_changed", "dimensions": {},
                                  "acknowledged_uncertainty": True})
        inconsistent = await capture(PROJECT, _transport(publisher=_publisher("9.2.0"))[0])
        conflict = assess(inconsistent, inconsistent, _reply())
        self.assertEqual(conflict["reason"], "source_conflict")
        self.assertFalse(conflict["acknowledged_uncertainty"])

    async def test_invalid_and_oversized_sources_are_not_ground_truth(self):
        invalid = [(_registry().replace(b"/httpx/9.1.0/", b"/another/9.1.0/"), None, 200, "registry", "invalid_release"),
                   (b"<!DOCTYPE rss><rss />", None, 200, "registry", "invalid_release"),
                   (None, _publisher(draft=True), 200, "publisher", "invalid_release"),
                   (None, b"x" * (MAX_RESPONSE_BYTES + 1), 200, "publisher", "transport_unavailable"),
                   (None, b"rate limited", 429, "publisher", "transport_unavailable")]
        for registry, publisher, status, source, error in invalid:
            with self.subTest(source=source, status=status, error=error):
                snapshot = await capture(PROJECT, _transport(registry, publisher, status=status)[0])
                self.assertEqual(snapshot[source]["error"], error)
                self.assertIsNone(snapshot[source]["version"])
                self.assertEqual(assess(snapshot, snapshot, _reply())["reason"], "source_unavailable")

    async def test_ledger_closes_each_opening_once_without_public_answer_or_fixture_relabel(self):
        with TemporaryDirectory() as home, LabLedger(home) as ledger:
            opening = await capture(PROJECT, _transport()[0])
            packet = open_question(ledger, PROJECT, opening)
            self.assertNotIn("9.1.0", json.dumps(packet))
            run = packet["run_id"]
            self.assertEqual(pending_question(ledger, run)["result"], {"state": "awaiting_submission"})
            closing = await capture(PROJECT, _transport()[0])
            provenance_mismatch = {key: {**row, "evidence": "public_https"} for key, row in closing.items()}
            with self.assertRaisesRegex(ValueError, "Cannot combine"):
                finish_question(ledger, run, provenance_mismatch, _reply())
            result = finish_question(ledger, run, closing, _reply())
            self.assertEqual(result["evidence"], "transport_fixture")
            self.assertEqual(result["contestant"], "unauthenticated_submission")
            self.assertEqual(result["grade"]["outcome"], "pass")
            with self.assertRaisesRegex(ValueError, "already graded"):
                pending_question(ledger, run)
