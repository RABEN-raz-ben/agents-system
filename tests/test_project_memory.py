"""Phase 4 project memory, continuity and backup through public boundaries."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import secrets
import sqlite3
from pathlib import Path
from threading import Barrier
import time
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import create_app
from execution.broker import Broker
from memory.continuity import compact
from memory.knowledge import Knowledge, MemoryConflict
from memory.store import CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, SCHEMA, SCHEMA_VERSION, Store, check_schema
from tools.engineering_skills import skill_instructions, skill_pin
from scripts.archive import backup, restore, verify

EXACT = "Relay persists decisions in SQLite with page tag mercury-42."


class ProjectMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.headers = {role: {"Authorization": "Bearer " + keys[role + "_TOKEN"]}
                        for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.app = create_app(dict(keys, DATA_DIR=str(self.root / "data")))
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        for project in ("one", "two"):
            self.call("POST", "/api/projects", {"id": project, "title": project}, status=201)
        self.base = "/api/projects/one/memory"

    def call(self, method, path, body=None, *, role="OPERATOR", status=200):
        response = self.client.request(method, path, json=body, headers=self.headers[role])
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def create(self, content=EXACT, **options):
        payload = dict({"title": "Storage design", "content": content, "category": "decision",
                        "key": "store-1", "model_context": True}, **options)
        return self.call("POST", self.base, payload, status=201)

    def test_explicit_message_promotion_preserves_role_and_exact_source(self):
        conversation = self.call("POST", "/api/projects/one/conversations", {"title": "Discuss evidence"}, status=201)["id"]
        path = "/api/projects/one/conversations/" + conversation
        self.call("POST", path + "/messages", {"mode": "direct", "prompt": EXACT}, status=202)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            messages = self.call("GET", path)["messages"]
            if len(messages) == 2:
                break
            time.sleep(.04)
        self.assertEqual([m["role"] for m in messages], ["user", "assistant"])
        route = self.base + "/from-conversation"
        for message in messages:
            body = {"conversation": conversation, "message_id": message["id"], "title": "Discussion",
                    "expected_sha256": sha256(message["content"].encode()).hexdigest(), "category": "decision"}
            self.call("POST", route, body, role="VIEWER", status=403)
            self.call("POST", "/api/projects/two/memory/from-conversation", body, status=404)
            self.call("POST", route, dict(body, expected_sha256="0"*64), status=409)
            stored = self.call("POST", route, body, status=201)
            self.assertEqual(stored["trust"], {"user": "user_recorded", "assistant": "model_assumption"}[message["role"]])
            self.assertEqual(stored["source"]["origin"], message["role"])
            self.assertFalse(stored["model_context"])
            self.assertEqual(stored["source"]["sha256"], body["expected_sha256"])
            self.assertEqual(self.call("POST", route, body, status=201)["id"], stored["id"])
            self.call("POST", route, dict(body, model_context=True), status=409)

    def finished_turn(self, project, prompt, **options):
        root = "/api/projects/" + project + "/conversations"
        conversation = self.call("POST", root, {"title": "Quick memory"}, status=201)["id"]
        path = root + "/" + conversation
        run = self.call("POST", path + "/messages", {"mode": "direct", "prompt": prompt, **options}, status=202)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = self.call("GET", path + "/runs/" + run["id"])
            if result["status"] == "completed":
                return path, self.call("GET", path)["messages"], result
            time.sleep(.03)
        self.fail("Conversation did not complete: " + result["status"])

    def test_quick_save_is_scoped_durable_and_available_to_future_chats(self):
        prompt = "קוראים לי נטע. הצבע האהוב עליי הוא סגול."
        path, messages, _ = self.finished_turn("one", prompt)
        conversation = path.rsplit("/", 1)[1]
        route = self.base + "/quick-save"
        self.assertFalse(messages[0].get("memory_saved"))
        for message in messages:
            selection = {"conversation": conversation, "message_id": message["id"]}
            self.call("POST", route, selection, role="VIEWER", status=403)
            self.call("POST", "/api/projects/two/memory/quick-save", selection, status=404)
            self.call("POST", route, dict(selection, content="tampered"), status=422)
            saved = self.call("POST", route, selection, status=201)
            self.assertEqual(saved["content"], message["content"])
            self.assertEqual(saved["category"], "message")
            self.assertEqual(saved["trust"], "user_recorded" if message["role"] == "user" else "model_assumption")
            self.assertTrue(saved["model_context"])
            self.assertTrue(saved["title"])
            self.assertEqual(saved["source"]["sha256"], sha256(saved["content"].encode()).hexdigest())
            self.assertEqual(saved, self.call("POST", route, selection, status=201))
            if message["role"] == "user":
                selected = saved
        self.assertTrue(all(row["memory_saved"] for row in self.call("GET", path)["messages"]))
        for query in ("מה השם שלי?", "מה הצבע האהוב עליי?"):
            _, _, result = self.finished_turn("one", query)
            items = result["result"]["memory"]["items"]
            self.assertTrue(any(item["id"] == selected["id"] and prompt in item["excerpt"] for item in items))
        _, _, other = self.finished_turn("two", "מה השם שלי?")
        self.assertNotIn("memory", other["result"])
        self.call("DELETE", self.base + "/" + selected["id"],
                  {"confirm_id": selected["id"], "expected_revision": 1}, role="ADMIN")
        self.assertFalse(self.call("GET", path)["messages"][0].get("memory_saved"))

    def test_memory_guidance_follows_current_project_evidence(self):
        row = self.create()
        query = "Recall the storage design for mercury-42"
        pin = skill_pin("learning-memory")
        guidance = skill_instructions(pin)
        gateway = self.app.state.engine.gateway
        with patch.object(gateway, "generate", wraps=gateway.generate) as generate:
            _, _, run = self.finished_turn("one", query)
            self.assertEqual(run["result"]["memory_skill"], pin)
            self.assertTrue(any(guidance in call.kwargs["system"] for call in generate.await_args_list))
            self.assertTrue(all(EXACT not in call.kwargs["system"] for call in generate.await_args_list))
            self.edit(row, status="stale")
            for project in ("one", "two"):
                generate.reset_mock()
                _, _, run = self.finished_turn(project, query)
                self.assertNotIn("memory_skill", run["result"])
                self.assertTrue(all(guidance not in call.kwargs["system"] for call in generate.await_args_list))

    def test_quick_save_recognizes_an_explicit_decision_label(self):
        path, messages, _ = self.finished_turn("one", "החלטה: הממשק יוצג בעברית")
        saved = self.call("POST", self.base + "/quick-save", {
            "conversation": path.rsplit("/", 1)[1], "message_id": messages[0]["id"],
        }, status=201)
        self.assertEqual(saved["category"], "decision")
        self.assertEqual(saved["content"], messages[0]["content"])

    def test_quick_save_quote_only_message_preserves_passage_and_comment(self):
        path, messages, _ = self.finished_turn("one", "", replies=[{"quote": "First paragraph", "comment": "Keep it"}])
        saved = self.call("POST", self.base + "/quick-save", {
            "conversation": path.rsplit("/", 1)[1], "message_id": messages[0]["id"],
        }, status=201)
        self.assertEqual(saved["content"], "First paragraph\n\nKeep it")
        hits = self.call("GET", self.base + "?q=paragraph")["items"]
        self.assertEqual(hits[0]["label"], "quoted passage")

    def edit(self, row, **changes):
        payload = {key: row[key] for key in ("title", "content", "key", "status", "model_context")}
        payload.update(expected_revision=row["revision"], **changes)
        return self.call("PUT", self.base + "/" + row["id"], payload)

    def test_conflict_scope_revision_approval_and_deletion(self):
        winner = self.create()
        old = self.create("Relay persists decisions in YAML.", key="Store-1")
        sealed = self.create("SQLite off-scope private memory.", key="", model_context=False)
        other = self.call("POST", "/api/projects/two/memory", {
            "title": "Foreign project", "content": "SQLite excluded project content.", "category": "decision",
            "model_context": True,
        }, status=201)
        self.call("GET", self.base, role="VIEWER", status=403)
        self.call("GET", self.base + "/" + other["id"], status=404)
        self.call("GET", "/api/projects/absent/memory", status=404)
        state = self.app.state.memory.knowledge
        self.assertTrue(state.get("one", winner["id"])["conflict"])
        self.assertEqual(state.candidates("one", "SQLite", context=True), [])
        discarded = self.edit(old, status="stale")
        self.assertEqual(discarded["revision"], 2)
        self.assertFalse(state.get("one", winner["id"])["conflict"])
        self.assertEqual({hit["id"] for hit in state.candidates("one", "SQLite", context=True)}, {winner["id"]})
        self.assertEqual({hit["id"] for hit in state.candidates("one", "SQLite", status="active")},
                         {winner["id"], sealed["id"]})
        revisions = self.call("GET", self.base + "/" + old["id"])["revisions"]
        self.assertEqual(revisions[0]["status"], "active")
        self.call("PUT", self.base + "/" + old["id"], {"title": old["title"], "content": old["content"],
                  "status": "active", "expected_revision": 1}, status=409)
        pref = {"title": "Language", "content": "Prefer Hebrew when possible.", "category": "preference",
                "model_context": True, "approve": True}
        self.call("POST", self.base, pref, status=403)
        self.call("POST", self.base, dict(pref, approve=False), role="ADMIN", status=403)
        preference = self.call("POST", self.base, pref, role="ADMIN", status=201)
        self.assertEqual(preference["trust"], "user_approved")
        self.call("PUT", self.base + "/" + preference["id"], dict(
            title="Language", content="English", status="active", expected_revision=1, approve=True,
        ), status=403)
        self.call("DELETE", self.base + "/" + winner["id"], {"confirm_id": winner["id"], "expected_revision": 1},
                  role="ADMIN")
        self.call("GET", self.base + "/" + winner["id"], status=404)

    def test_document_origin_and_bounds(self):
        data = "כותרת,ערך\nמסד נתונים,SQLite\n".encode()
        body = {"filename": "facts.csv", "content_base64": base64.b64encode(data).decode(), "model_context": True}
        item = self.call("POST", self.base + "/ingest", body, status=201)
        self.assertEqual(item["trust"], "untrusted")
        self.assertEqual(item["source"]["sha256"], sha256(data).hexdigest())
        self.assertIn("SQLite", item["content"])
        hit = self.call("GET", self.base + "?q=SQLite&category=document&trust=untrusted")["items"][0]
        self.assertEqual(hit["id"], item["id"])
        self.assertTrue(hit["score"])
        self.call("PUT", self.base + "/" + item["id"], {
            "title": "Rewrite", "content": "Altered", "status": "active", "expected_revision": 1,
        }, status=409)
        self.call("POST", self.base + "/ingest", dict(body, filename="../facts.csv"), status=422)
        self.call("POST", self.base + "/ingest", dict(body, content_base64="!notbase64"), status=422)
        self.call("POST", self.base + "/ingest", dict(body, filename="facts.pdf"), status=503)

    def test_utf8_quota_rejects_edit_atomically_then_reuses_released_bytes(self):
        with patch("memory.knowledge.MAX_PROJECT_BYTES", 8):
            first = self.create("אב", key="")
            second = self.create("גד", key="")
            path = self.base + "/" + first["id"]
            original = self.call("GET", path)
            self.call("PUT", path, {"title": "Too large", "content": "אבה", "status": "active",
                                    "expected_revision": 1}, status=422)
            self.assertEqual(self.call("GET", path), original)
            self.call("POST", "/api/projects/two/memory", {
                "category": "decision", "title": "Independent quota", "content": "אבגד",
            }, status=201)
            self.call("DELETE", self.base + "/" + second["id"],
                      {"confirm_id": second["id"], "expected_revision": 1}, role="ADMIN")
            updated = self.edit(first, content="אבגד")
        self.assertEqual((updated["content"], updated["revision"]), ("אבגד", 2))
        self.assertEqual(self.call("GET", path)["revisions"], [first])

    def test_deletion_requires_role_project_confirmation_and_current_revision(self):
        original = self.create()
        edited = self.edit(original, content="Newly reviewed design")
        key = edited["id"]
        path = self.base + "/" + key
        confirmation = {"confirm_id": key, "expected_revision": edited["revision"]}
        self.call("DELETE", path, confirmation, role="OPERATOR", status=403)
        self.call("DELETE", "/api/projects/two/memory/" + key, confirmation, role="ADMIN", status=404)
        self.call("DELETE", path, dict(confirmation, confirm_id="0" * 32), role="ADMIN", status=409)
        self.call("DELETE", path, dict(confirmation, expected_revision=1), role="ADMIN", status=409)
        self.assertEqual(self.call("GET", path), dict(edited, revisions=[original]))
        self.call("DELETE", path, confirmation, role="ADMIN")
        with closing(Store(self.root / "data" / "workbench.sqlite3")) as reopened:
            knowledge = Knowledge(reopened)
            with self.assertRaises(KeyError):
                knowledge.get("one", key, history=True)
            self.assertEqual(knowledge.candidates("one", "reviewed"), [])
        self.assertEqual(self.call("GET", self.base + "/export?include_revisions=true")["items"], [])

    def test_export_pages_include_requested_history_only_for_this_project(self):
        records = [self.create(f"Decision {i}", key="") for i in range(7)]
        self.edit(records[0], content="Reviewed decision")
        self.call("POST", "/api/projects/two/memory", {
            "category": "decision", "title": "Other project", "content": "Foreign scope",
        }, status=201)
        export = self.base + "/export"
        current = self.call("GET", export + "?limit=50")
        self.assertTrue(all("revisions" not in row for row in current["items"]))
        first = self.call("GET", export + "?include_revisions=true&limit=50")
        self.assertEqual(first["next_offset"], 5)
        last = self.call("GET", export + f"?include_revisions=true&limit=50&offset={first['next_offset']}")
        self.assertIsNone(last["next_offset"])
        combined = first["items"] + last["items"]
        self.assertCountEqual([row["id"] for row in combined], [row["id"] for row in records])
        versions = {row["id"]: row["revisions"] for row in combined}
        self.assertEqual(versions.pop(records[0]["id"]), [records[0]])
        self.assertTrue(all(history == [] for history in versions.values()))

    def connect_workspace(self):
        worker = Broker(self.root / "broker", None, None)

        class WorkspaceClient:
            async def call(self, project, operation, args=None):
                return worker.dispatch(project, operation, args or {})

        self.app.state.memory.broker = self.app.state.execution_broker = WorkspaceClient()
        return worker

    def test_repository_incremental_restore_and_index_exclusion(self):
        self.connect_workspace()

        def write(content, expected=None, path="README.md"):
            return self.call("POST", "/api/projects/one/engineering/actions", {
                "operation": "files.write",
                "arguments": {"path": path, "content": content, "expected_sha256": expected},
            })

        write("Repository storage uses SQLite.")
        path = self.base + "/repository/refresh"
        self.assertEqual(self.call("POST", path, {"model_context": True})["added"], 1)
        self.assertEqual(self.call("POST", path, {"model_context": True})["unchanged"], 1)
        item, = self.call("GET", self.base)["items"]
        digest = item["source"]["sha256"]
        write("Repository storage uses WAL.", digest)
        changed, = self.call("GET", self.base)["items"]
        self.assertEqual(changed["id"], item["id"])
        self.assertEqual(changed["revision"], 2)
        self.assertIn("WAL", changed["content"])
        self.assertEqual(self.call("GET", "/api/projects/two/memory")["items"], [])
        write("Other text.", path="other.md")
        # An empty file drops from the indexable manifest. Restoring the exact bytes reactivates it.
        blank = write(" \n", changed["source"]["sha256"])
        self.assertEqual(self.call("GET", self.base + "/" + item["id"])["status"], "stale")
        write(changed["content"], blank["sha256"])
        restored = self.call("GET", self.base + "/" + item["id"])
        self.assertEqual(restored["status"], "active")
        self.assertEqual(restored["source"]["sha256"], changed["source"]["sha256"])
        self.call("DELETE", self.base + "/" + restored["id"], {
            "confirm_id": restored["id"], "expected_revision": restored["revision"],
        }, role="ADMIN")
        self.call("POST", path, {"model_context": True})
        self.assertEqual({row["source"]["locator"] for row in self.call("GET", self.base)["items"]}, {"other.md"})

    def test_repository_context_revocation_survives_missing_file_and_restoration(self):
        broker = self.connect_workspace()
        file = {"path": "policy.md", "content": "Mercury project requirements", "expected_sha256": None}
        saved = broker.dispatch("one", "files.write", file)
        refresh = self.base + "/repository/refresh"
        self.call("POST", refresh, {"model_context": True})
        original, = self.call("GET", self.base)["items"]
        blank = broker.dispatch("one", "files.write", dict(file, content=" ", expected_sha256=saved["sha256"]))
        self.call("POST", refresh, {"model_context": True})
        self.assertEqual(self.call("GET", self.base + "/" + original["id"])["status"], "stale")
        self.call("POST", refresh, {"model_context": False})
        suspended = self.call("GET", self.base + "/" + original["id"])
        self.assertEqual((suspended["status"], suspended["model_context"]), ("stale", False))
        self.assertEqual(suspended["revisions"][0]["status"], "stale")
        broker.dispatch("one", "files.write", dict(file, expected_sha256=blank["sha256"]))
        self.call("POST", refresh, {"model_context": False})
        restored = self.call("GET", self.base + "/" + original["id"])
        self.assertEqual((restored["status"], restored["source"]["sha256"]), ("active", saved["sha256"]))
        self.assertFalse(restored["model_context"])
        with closing(Store(self.root / "data" / "workbench.sqlite3")) as reopened:
            self.assertEqual(Knowledge(reopened).candidates("one", "Mercury", context=True), [])

    def test_changed_manifest_during_refresh_hides_old_index_and_retry_publishes_once(self):
        broker = self.connect_workspace()
        route = self.base + "/repository/refresh"
        policy = {"model_context": True}
        source = {"path": "design.md", "content": "Original design", "expected_sha256": None}
        saved = broker.dispatch("one", "files.write", source)
        self.call("POST", route, policy)
        indexed, = self.call("GET", self.base)["items"]
        manual = self.create()
        new = broker.dispatch("one", "files.write", dict(source, content="Intermediate", expected_sha256=saved["sha256"]))
        scan = self.app.state.memory.broker.call

        async def scan_while_source_changes(project, operation, args=None):
            response = await scan(project, operation, args)
            if args and "paths" in args:
                broker.dispatch("one", "files.write", dict(source, content="Final design", expected_sha256=new["sha256"]))
            return response

        with patch.object(self.app.state.memory.broker, "call", new=scan_while_source_changes):
            self.call("POST", route, policy, status=409)
        stale = self.call("GET", self.base + "/" + indexed["id"])
        self.assertEqual((stale["status"], stale["revision"], stale["content"]), ("stale", 1, "Original design"))
        with closing(Store(self.root / "data" / "workbench.sqlite3")) as reopened:
            usable = Knowledge(reopened).candidates("one", "design", context=True)
            self.assertEqual({hit["id"] for hit in usable}, {manual["id"]})
        self.assertEqual(self.call("POST", route, policy)["updated"], 1)
        self.assertEqual(self.call("POST", route, policy)["unchanged"], 1)
        active = self.call("GET", self.base + "/" + indexed["id"])
        self.assertEqual((active["status"], active["revision"], active["content"]), ("active", 2, "Final design"))
        self.assertEqual([row["content"] for row in active["revisions"]], ["Original design"])

    def test_revision_removes_derived_vectors_and_exports_history(self):
        item = self.create()
        state = self.app.state.memory.knowledge
        fingerprint = state.candidates("one", "SQLite")[0]["embedding_fingerprint"]
        model = "f" * 64
        vector = b"\x00" * 12
        state.save_embeddings(model, {fingerprint: vector})
        self.assertEqual(state.load_embeddings(model, [fingerprint]), {fingerprint: vector})
        edited = self.edit(item, content=EXACT + " A later review confirmed it.")
        self.assertEqual(state.load_embeddings(model, [fingerprint]), {})
        exported = self.call("GET", self.base + "/export?include_revisions=true")
        self.assertEqual(exported["items"][0]["revisions"][0]["content"], EXACT)
        self.assertEqual(exported["items"][0]["revision"], edited["revision"])
        self.assertNotIn("embedding_fingerprint", str(exported))

    def test_failure_lessons_are_observed_and_require_operator_context_opt_in(self):
        service = self.app.state.memory
        run = {"project": "one", "id": "prior-engineering-run", "strategy": "engineering"}
        service.record_outcome(run, error={"code": "budget_exhausted"})
        self.assertEqual(self.call("GET", self.base)["items"], [])
        service.record_outcome(run, error={"code": "checks_failed"})
        service.record_outcome(run, error={"code": "checks_failed"})
        lesson, = self.call("GET", self.base)["items"]
        self.assertEqual((lesson["category"], lesson["trust"], lesson["model_context"]), ("lesson", "observed", False))
        self.assertEqual(lesson["source"]["locator"], run["id"])


class MemoryRecoveryTests(unittest.TestCase):
    def test_credential_markers_never_enter_memory_or_model_retrieval(self):
        with closing(Store(":memory:")) as store:
            knowledge = Knowledge(store)
            fields = dict(category="decision", trust="user_recorded", title="Access",
                          evidence_key="", model_context=True, actor="operator")
            token = "ghp_" + "X" * 24
            with self.assertRaisesRegex(ValueError, "credential material"):
                knowledge.create("default", content=token, **fields)
            clean = knowledge.create("default", content="Request access from the operator", **fields)
            # Simulate an old database populated before credential markers were checked.
            with patch("memory.knowledge.contains_credential_material", return_value=False):
                legacy = knowledge.create("default", content="Access " + token, **fields)
            hits = knowledge.candidates("default", "Access", context=True)
            self.assertEqual({row["id"] for row in hits}, {clean["id"]})
            knowledge.delete("default", legacy["id"], legacy["revision"], "admin")

    def test_two_editors_of_same_revision_persist_only_the_winning_update(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "shared.sqlite3"
            with closing(Store(path)) as first, closing(Store(path)) as second:
                original = Knowledge(first).create("default", category="decision", title="Plan", content="Draft",
                    trust="user_recorded", evidence_key="", model_context=True, actor="operator")
                barrier = Barrier(2, timeout=5)

                def propose(store, content):
                    barrier.wait()
                    try:
                        return Knowledge(store).update("default", original["id"], expected_revision=1, title="Plan",
                            content=content, evidence_key="", status="active", model_context=True, actor="operator")
                    except MemoryConflict:
                        return None

                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(propose, (first, second), ("First proposal", "Second proposal")))
            winner, = [item for item in outcomes if item is not None]
            self.assertEqual(winner["revision"], 2)
            with closing(Store(path)) as reopened:
                self.assertEqual(Knowledge(reopened).get("default", original["id"], history=True),
                                 dict(winner, revisions=[original]))

    def test_v4_integration_profile_is_preserved(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "v4.sqlite3"
            schema = (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA)
            with closing(sqlite3.connect(path)) as v4, v4:
                v4.executescript("".join(sql.read_text() for sql in schema))
                v4.execute("PRAGMA user_version=4")
                v4.execute("INSERT INTO projects VALUES('archive','Old project','before','before')")
                v4.execute("INSERT INTO project_integrations VALUES('archive','public','web','{}',3,'epoch',0,NULL,'before')")
                self.assertEqual(check_schema(v4), 4)
            path.chmod(0o600)
            with closing(Store(path)) as migrated:
                self.assertEqual(check_schema(migrated._db), SCHEMA_VERSION)
                self.assertEqual(migrated._db.execute("SELECT revision FROM project_integrations").fetchone()[0], 3)
                self.assertEqual(Knowledge(migrated).list("archive"), ([], 0))

    def test_compaction_persists_and_archive_restores_provenance(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            data.mkdir(mode=0o700)
            (data / "workspace").mkdir()
            position = data / "workbench.sqlite3"
            with closing(Store(position)) as db:
                conversations = db.conversations
                chat = conversations.create_conversation("default", "Restore project", actor="operator")["id"]
                decision = Knowledge(db).create("default", category="decision", trust="user_recorded",
                                                title="Storage", content=EXACT, evidence_key="", model_context=True,
                                                actor="operator")
                for index in range(9):
                    text = "We decided to use mercury-42 " if index == 0 else f"Progress note {index}"
                    run = conversations.create_run("default", chat, text, "direct", 6000, actor="operator")
                    conversations.start(run["id"])
                    conversations.finish(run["id"], "completed", result={"answer": f"Reply {index}"})
                target = conversations.create_run("default", chat, "Continue the application.", "direct", 6000,
                                                  actor="operator")
                compacted = compact(db, chat, target["id"])
                self.assertIsNotNone(compacted)
                self.assertTrue(any("mercury-42" in row["text"] for row in compacted["excerpts"]))
                self.assertTrue(all(row["message_id"] < compacted["before_message"] for row in compacted["excerpts"]))
                self.assertEqual(len(conversations.conversation("default", chat)["messages"]), 19)
            bundle, recovered = root / "archive", root / "restored"
            self.assertEqual(backup(data, bundle)["schema"], SCHEMA_VERSION)
            self.assertEqual(verify(bundle)["schema"], SCHEMA_VERSION)
            restore(bundle, recovered)
            with closing(Store(recovered / "workbench.sqlite3")) as db:
                self.assertEqual(Knowledge(db).get("default", decision["id"]), decision)
                self.assertEqual(compact(db, chat, target["id"]), compacted)
