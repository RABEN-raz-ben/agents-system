"""Project-scoped reuse, source supersession and withdrawal through the public memory API."""

import base64
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import create_app
from execution.broker import Broker
from memory.knowledge import Knowledge
from memory.store import Store


class MemoryPatternTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.headers = {"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}
        self.app = create_app(dict(keys, DATA_DIR=str(self.root / "state"), MODEL_PROVIDER="mock"))
        self.api = self.enterContext(TestClient(self.app))
        self.memory = self.app.state.memory
        self.base = "/api/projects/default/memory"
        self.api.post("/api/projects", json={"id": "foreign", "title": "Other"}, headers=self.headers).raise_for_status()

    def call(self, verb, path, data=None, status=200, **kwargs):
        response = self.api.request(verb, path, json=data, headers=self.headers, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def add(self, title, *, category="decision", content="Design rationale", context=True, key="", source=None, status=201):
        body = {"title": title, "content": content, "key": key, "category": category, "model_context": context}
        if source:
            body["anchor"] = {"id": source["id"], "revision": source["revision"]}
        return self.call("POST", self.base, body, status)

    def edit(self, row, expected=200, **kwargs):
        body = {key: row[key] for key in ("title", "content", "key", "model_context", "status")}
        return self.call("PUT", self.base + "/" + row["id"],
                         {**body, "expected_revision": row["revision"], **kwargs}, expected)

    def visible(self, query):
        return {r["id"] for r in self.memory.knowledge.candidates("default", query, context=True)}

    def test_decision_from_document_delete_scope_optin_and_no_reference_chains(self):
        content = b"Cache design. Evict expired entries before accepting writes."
        doc = self.call("POST", self.base + "/ingest", {"filename": "design.md",
                        "content_base64": base64.b64encode(content).decode()}, 201)
        self.add("Cache rule", source=doc, status=409)
        note = self.add("Cache decision", context=False, source=doc)
        self.assertEqual(note["trust"], "user_recorded")
        self.assertEqual(note["source"], {"kind": "reference", "locator": doc["id"], "revision": 1,
                                         "sha256": sha256(content).hexdigest(), "origin": "upload"})
        self.assertNotIn(note["id"], self.visible("cache"))
        doc = self.edit(doc, model_context=True)
        self.assertEqual(self.call("GET", self.base + "/" + note["id"])["status"], "stale")
        updated = self.edit(note, anchor={"id": doc["id"], "revision": doc["revision"]}, model_context=True)
        self.assertIn(updated["id"], self.visible("מטמון"))
        foreign = self.call("POST", "/api/projects/foreign/memory", {"category": "decision", "title": "Cache",
                            "content": "Other project's control", "model_context": True}, 201)
        self.add("Wrong project", source=foreign, status=404)
        self.add("No chains", source=updated, status=409)
        self.edit(updated, expected=409, anchor={"id": foreign["id"], "revision": foreign["revision"]})
        self.call("DELETE", self.base + "/" + doc["id"], {"confirm_id": doc["id"], "expected_revision": doc["revision"]})
        self.assertNotIn(updated["id"], self.visible("מטמון"))
        self.assertEqual(self.call("GET", self.base + "/" + updated["id"])["status"], "stale")

    def test_repository_pattern_follows_only_after_review_of_new_source_revision(self):
        broker = Broker(self.root / "broker", None, None)
        class Client:
            async def call(self, project, operation, args=None):
                return broker.dispatch(project, operation, args or {})
        self.app.state.execution_broker = self.memory.broker = Client()
        route = "/api/projects/default/engineering/actions"
        def write(source, sha=None):
            return self.call("POST", route, {"operation": "files.write", "arguments":
                             {"path": "query.py", "content": source, "expected_sha256": sha}})
        written = write("def lookup(key):\n    return cache.get(key)\n")
        self.call("POST", self.base + "/repository/refresh", {"model_context": True})
        source, = self.call("GET", self.base + "?category=repository")["items"]
        pattern = self.add("Cache reads", content="Use cache.get(key) for optional reads.", category="pattern", source=source)
        results = self.call("GET", self.base, params={"q": "מטמון", "status": "active", "rerank": "true"})["items"]
        self.assertIn(pattern["id"], {r["id"] for r in results})
        write("def lookup(key, default):\n    return cache.get(key, default)\n", written["sha256"])
        stale = self.call("GET", self.base + "/" + pattern["id"])
        self.assertEqual(stale["status"], "stale")
        self.edit(stale, expected=409, status="active", anchor={"id": source["id"], "revision": 1})
        self.assertNotIn(pattern["id"], self.visible("cache"))
        current = self.call("GET", self.base + "/" + source["id"])
        refreshed = self.edit(stale, status="active", anchor={"id": source["id"], "revision": current["revision"]},
                              content="Pass the default when requesting an optional cached value.")
        self.assertEqual((refreshed["revision"], refreshed["source"]["revision"]), (2, 2))
        self.assertEqual(self.call("GET", self.base + "/" + pattern["id"])["revisions"][0]["source"]["revision"], 1)
        with closing(Store(self.root / "state" / "workbench.sqlite3")) as reopened:
            self.assertEqual(Knowledge(reopened).get("default", pattern["id"]), refreshed)

    def test_superseded_anchor_does_not_conflict_with_replacement(self):
        source = self.add("Recovery", content="Local snapshots", key="source")
        previous = self.add("Recovery policy", content="Take snapshots.", key="policy", source=source)
        source = self.edit(source, content="Local snapshots with restore tests")
        current = self.add("Recovery policy", content="Take snapshots and test restores.", key="policy", source=source)
        self.assertFalse(current["conflict"])
        self.assertNotIn(previous["id"], self.visible("שחזור"))
        self.assertIn(current["id"], self.visible("שחזור"))
        alternative = self.add("Other source", content="Unavailable", key="source")
        self.assertNotIn(current["id"], self.visible("שחזור"))
        self.edit(alternative, status="stale")
        self.assertIn(current["id"], self.visible("שחזור"))

    def test_active_filter_revalidates_anchor_after_async_ranking(self):
        source = self.add("Cache reference")
        pattern = self.add("Cache example", source=source, category="pattern")
        find = self.memory.find
        async def change_after_search(*args, **kwargs):
            result = await find(*args, **kwargs)
            self.memory.knowledge.delete("default", source["id"], source["revision"], "admin")
            return result
        with patch.object(self.memory, "find", new=change_after_search):
            search = self.call("GET", self.base, params={"q": "מטמון", "category": "pattern", "status": "active"})
        self.assertEqual(search["items"], [])
        self.assertEqual(self.call("GET", self.base + "/" + pattern["id"])["status"], "stale")

    def test_run_receipt_promotion_is_strict_and_observed(self):
        record = {"strategy": "repository", "project": "default", "id": "synthetic-proof"}
        counts = {k: 0 for k in ("run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")}
        counts["run"] = 3
        proof = {"base_revision": "a" * 64, "candidate_revision": "b" * 64}
        result = {"repository": {"adoption": proof, "base": proof["base_revision"]}, "simulated": True,
                  "verification": {"status": "passed", "method": "broker", "tests": counts}}
        self.memory.record_outcome(record, result=result)
        self.assertEqual(self.call("GET", self.base)["total"], 0)
        result["simulated"] = False
        counts["errors"] = True
        self.memory.record_outcome(record, result=result)
        self.assertEqual(self.call("GET", self.base)["total"], 0)
        counts["errors"] = 0
        for _ in range(2):
            self.memory.record_outcome(record, result=result)
        solution, = self.call("GET", self.base + "?category=solution")["items"]
        self.assertEqual(solution["source"]["sha256"], proof["candidate_revision"])
        self.assertFalse(solution["model_context"])
        self.assertEqual(solution["trust"], "observed")

    def test_failure_lesson_requires_durable_check_and_retains_only_structured_evidence(self):
        store = self.memory.knowledge.store.conversations
        chat = store.create_conversation("default", "Fixture run", actor="operator")["id"]
        plan = {"strategy": "repository", "version": 1, "mode": "workflow", "nodes": []}
        counts = {k: 0 for k in ("run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")}
        counts.update(run=4, failures=1)
        failure = {"code": "verification_failed", "message": "Untrusted output", "retryable": True}
        for simulated in (True, False):
            run = store.create_run("default", chat, "Repair the fixture", "workflow", 500, actor="operator", plan=plan)
            store.start(run["id"])
            store.save_engineering_progress(run["id"], "repository", {
                "provenance": [{"simulated": simulated}], "verification": {"ok": False, "source_sha256": "f"*64,
                "diagnostic": "Private diagnostic text", "tests": counts}}, {})
            store.finish(run["id"], "failed", error=failure)
            self.memory.record_outcome(run, error=failure)
            lessons = self.call("GET", self.base + "?category=lesson")
            self.assertEqual(lessons["total"], int(not simulated))
        lesson, = lessons["items"]
        self.assertIn("failures 1", lesson["content"])
        self.assertNotIn("Private diagnostic text", lesson["content"])
        self.assertNotIn("Untrusted output", lesson["content"])
        self.assertEqual(lesson["source"]["locator"], run["id"])
