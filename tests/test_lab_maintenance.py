"""Discovery reads named public metadata feeds and reports publisher evidence."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from integrations.net import HTTPResponse, NetworkDenied
from lab.maintenance import MAINTENANCE_SOURCES, run_maintenance

_EXAMPLE = {
    "id": "Qwen/Example-Embedding", "sha": "a" * 40, "safetensors": {"parameters": {"F16": 20}, "total": 20},
    "pipeline_tag": "feature-extraction", "library_name": "transformers", "private": False, "gated": "auto",
    "cardData": {"license": "apache-2.0", "model-index": [{
        "name": "Publisher benchmark", "results": [{"dataset": {"name": "Published fixture"},
                                                   "metrics": [{"name": "Recall", "value": 0.91}]}],
    }]},
}
_ADVISORY = {
    "ghsa_id": "GHSA-abcd-ef12-3456", "summary": "Update the affected package in staging",
    "type": "reviewed", "severity": "moderate", "updated_at": "2026-04-05T01:02:03Z",
    "vulnerabilities": [{"package": {"name": "httpx", "ecosystem": "pip"}, "first_patched_version": "9.9.9",
                         "vulnerable_version_range": "< 9.9.9", "vulnerable_functions": ["out-of-scope-detail"]},
                        {"package": {"name": "unreviewed", "ecosystem": "pip"}}],
    "description": "out-of-scope advisory text",
}


class PublicTransport:
    def __init__(self, payload, *, fail=None):
        self.payload = payload
        self.fail = fail
        self.calls = []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.fail == "private":
            raise NetworkDenied("internal details")
        body = json.dumps(self.payload).encode()
        if self.fail == "duplicate":
            body = b'[{"id":"Qwen/Valid", "id":"unbound/other"}]'
        return HTTPResponse(302 if self.fail == "redirect" else 200, {"content-type": "application/json"}, body, url)


class MaintenanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_egress_by_default_and_unknown_source_is_denied(self):
        transport = PublicTransport([])
        self.assertEqual((await run_maintenance(transport=transport))["mode"], "offline")
        with self.assertRaises(ValueError):
            await run_maintenance(["https://localhost"], transport=transport)
        with self.assertRaises(ValueError):
            await run_maintenance(["hf-qwen-embeddings", "hf-qwen-embeddings"], transport=transport)
        self.assertEqual(transport.calls, [])

    async def test_model_metadata_is_scoped_and_changes_compare_projected_records(self):
        transport = PublicTransport([_EXAMPLE, {"id": "other/External"}, {"id": "Qwen/Private", "private": True}])
        first = await run_maintenance(["hf-qwen-embeddings"], transport=transport)
        source, = first["feeds"]
        self.assertEqual(source["status"], "collected")
        self.assertIsNotNone(source["retrieved_at"])
        self.assertEqual(source["response_sha256"], sha256(json.dumps(transport.payload).encode()).hexdigest())
        item, = source["records"]
        self.assertEqual(item["licenses"], ["apache-2.0"])
        self.assertEqual(item["hardware"]["tensor_bytes_from_reported_dtypes"], 40)
        self.assertEqual(item["hardware"]["requirements"], "unreported")
        self.assertEqual(item["compatibility"]["formats"], ["safetensors"])
        self.assertFalse(item["compatibility"]["relay_verified"])
        self.assertEqual(item["reported_evaluations"][0]["reported_by"], "model_card")
        self.assertEqual(item["url"], "https://huggingface.co/Qwen/Example-Embedding")
        method, target, policy = transport.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(target, MAINTENANCE_SOURCES["hf-qwen-embeddings"].url)
        self.assertEqual(policy["allowed_hosts"], ("huggingface.co",))
        self.assertNotIn("Authorization", policy["headers"])

        changed = deepcopy(_EXAMPLE)
        changed["cardData"]["license"] = "mit"
        transport.payload = [changed, {"id": "Qwen/New", "tags": ["license:bsd-3-clause"]}]
        second = await run_maintenance(["hf-qwen-embeddings"], transport=transport, previous=first)
        self.assertEqual(second["feeds"][0]["changes"], {
            "compared": True, "new": ["Qwen/New"], "updated": ["Qwen/Example-Embedding"], "outside_feed_window": [],
        })

    async def test_defensive_advisories_are_filtered_to_reviewed_packages(self):
        feed, = (await run_maintenance(["github-relay-dependencies"], transport=PublicTransport([_ADVISORY])))["feeds"]
        item, = feed["records"]
        self.assertEqual(item["url"], "https://github.com/advisories/" + _ADVISORY["ghsa_id"])
        self.assertEqual([entry["package"] for entry in item["affected"]], ["httpx"])
        self.assertEqual(item["relay_applicability"], "requires_installed_version_review")
        self.assertNotIn("description", item)
        self.assertNotIn("out-of-scope", json.dumps(item))

    async def test_redirect_invalid_schema_and_network_denial_are_unavailable(self):
        for failure in ("redirect", "duplicate", "private"):
            with self.subTest(failure=failure):
                result = await run_maintenance(["hf-qwen-embeddings"], transport=PublicTransport([], fail=failure))
                source, = result["feeds"]
                self.assertEqual(source["status"], "unavailable")
                self.assertEqual(source["records"], [])
                self.assertIsNone(source["changes"])
                self.assertNotIn("internal details", json.dumps(result))

    async def test_reviewed_tool_project_and_release_metadata_never_fetch_artifacts(self):
        from automation.lab_intents import RESEARCH_SOURCES

        self.assertEqual(set(MAINTENANCE_SOURCES), RESEARCH_SOURCES)
        homepage = "https://github.com/astral-sh/ruff"
        project = {"full_name": "astral-sh/ruff", "html_url": homepage, "private": False, "archived": False,
                   "license": {"spdx_id": "MIT"}, "language": "Rust", "readme": "SYNTHETIC_PRIVATE"}
        release = {"tag_name": "0.9.1", "html_url": homepage + "/releases/tag/0.9.1", "draft": False,
                   "prerelease": False, "body": "SYNTHETIC_PRIVATE", "assets": [
                       {"name": "ruff-x86_64-unknown-linux-gnu.tar.gz", "state": "uploaded", "size": 4567890,
                        "browser_download_url": "https://files.example.invalid/private"},
                       {"name": "unrelated", "size": 42, "state": "uploaded"}]}
        for key, data in (("github-ruff-project", project), ("github-ruff-release", release)):
            transport = PublicTransport(data)
            result = await run_maintenance([key], transport=transport)
            record, = result["feeds"][0]["records"]
            self.assertEqual(record["id"], "astral-sh/ruff")
            self.assertFalse(record["assessment"]["relay_verified"])
            self.assertIsNone(record["assessment"]["runtime_cpu_seconds"])
            self.assertNotIn("SYNTHETIC_PRIVATE", json.dumps(result))
            self.assertNotIn("files.example.invalid", json.dumps(result))
            self.assertEqual(len(transport.calls), 1)
            method, url, policy = transport.calls[0]
            self.assertEqual((method, url, policy["allowed_hosts"]), ("GET", MAINTENANCE_SOURCES[key].url, ("api.github.com",)))
            self.assertNotIn("Authorization", policy["headers"])
            if key.endswith("release"):
                self.assertEqual(record["linux_artifacts"], [{"name": "ruff-x86_64-unknown-linux-gnu.tar.gz", "download_bytes": 4567890}])
            else:
                self.assertEqual((record["license_spdx"], record["language"]), ("MIT", "Rust"))
        for key, bad in (("github-ruff-project", dict(project, private=True)),
                         ("github-ruff-release", dict(release, html_url="https://example.invalid/wrong")),
                         ("github-ruff-release", dict(release, prerelease=True))):
            rejected = await run_maintenance([key], transport=PublicTransport(bad))
            self.assertEqual(rejected["feeds"][0]["status"], "unavailable")
