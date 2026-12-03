import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from memory.store import Store


class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.store = Store(self.directory / "state.db")
        self.addCleanup(self.store.close)

    def test_task_lifecycle_persisted_and_events_paginated(self):
        s = self.store
        s.create_task("first", "a", "Compare sources")
        s.create_task("other", "b", "other")
        s.set_task("first", "running")
        s.add_event("first", "worker.start", {"agent": "research"})
        s.set_task("first", "completed", result={"answer": "ok"}, usage={"tokens": 10})
        # Duplicate terminal notifications cannot overwrite a completed result.
        self.assertEqual(s.set_task("first", "completed")["usage"], {"tokens": 10})
        with self.assertRaises(ValueError):
            s.set_task("first", "running")
        with self.assertRaises(sqlite3.IntegrityError):
            s.create_task("first", "x", "duplicate")
        second = Store(self.directory / "state.db")
        self.addCleanup(second.close)
        self.assertEqual(second.task("first")["result"], {"answer": "ok"})
        self.assertEqual([r["id"] for r in second.tasks("a")], ["first"])
        summary, = second.task_summaries("a")
        self.assertEqual(summary["usage"], {"tokens": 10})
        self.assertNotIn("result", summary)
        page = second.events("first", limit=2)
        rest = second.events("first", after=page[-1]["id"])
        self.assertEqual([r["kind"] for r in rest], ["worker.start", "status"])
        self.assertEqual(second.recover(), 1)
        self.assertEqual(s.task("other")["status"], "interrupted")
        self.assertEqual(second.recover(), 0)
        with self.assertRaises(KeyError):
            s.events("absent")
        with self.assertRaises(ValueError):
            s.events("first", after=1 << 63)

    def test_followup_parent_is_durable_and_bound_to_project(self):
        s = self.store
        s.create_task("original", "p", "question")
        with self.assertRaises(ValueError):
            s.create_task("next", "p", "follow-up", previous_task_id="original")
        s.set_task("original", "completed", "answer")
        with self.assertRaises(ValueError):
            s.create_task("next", "other", "follow-up", previous_task_id="original")
        with self.assertRaises(KeyError):
            s.task("next")
        s.create_task("next", "p", "follow-up", previous_task_id="original")
        self.assertEqual(s.task("next")["prompt"], "follow-up")
        self.assertEqual([item["detail"]["previous_task"] for item in s.events("next")
                          if item["kind"] == "followup"], ["original"])

    def test_scope_permissions_are_applied_to_reads_updates_exports_and_search(self):
        s = self.store
        shared = s.create_note("proj", "shared", "user", "Memory", "Alpha shared.")
        private = s.create_note("proj", "private", "user", "private", "Alpha secret.")
        exclusive = s.create_note("proj", "agent", "research", "Research", "Alpha exclusive.")
        s.create_note("other", "shared", "user", "Other", "Alpha other.")
        self.assertEqual({r["id"] for r in s.export_notes("proj", "user")},
                         {shared["id"], private["id"], exclusive["id"]})
        self.assertEqual({r["id"] for r in s.list_notes("proj", "engineer")}, {shared["id"]})
        self.assertEqual({r["id"] for r in s.search("proj", "research", "alpha")}, {shared["id"], exclusive["id"]})
        self.assertEqual([r["id"] for r in s.search("proj", "research", "alpha", scope="shared")], [shared["id"]])
        with self.assertRaises(KeyError):
            s.note(private["id"], "proj", "research")
        with self.assertRaises(PermissionError):
            s.update_note(shared["id"], "proj", "research", "other", "bad")
        with self.assertRaises(KeyError):
            s.delete_note(private["id"], "other", "user")
        with self.assertRaises(PermissionError):
            s.delete_note(exclusive["id"], "proj", "research")

    def test_contextual_retrieval_without_literal_query_hit(self):
        s = self.store
        s.create_note("proj", "shared", None, "power", "battery inverter")
        neighbor = s.create_note("proj", "shared", None, "generator", "inverter servicing", "document")
        s.create_note("proj", "shared", None, "recipe", "milk chocolate")
        query = s.search("proj", "research", "battery")
        self.assertEqual(query[0]["match"], "lexical")
        self.assertEqual((query[1]["id"], query[1]["match"]), (neighbor["id"], "contextual"))
        self.assertEqual(s.search("proj", "research", "absent"), [])

    def test_private_cooccurrence_cannot_affect_shared_search(self):
        s = self.store
        s.create_note("proj", "private", "user", "secret", "backup orchard")
        s.create_note("proj", "shared", "user", "seed", "orchard savings")
        s.create_note("proj", "shared", "user", "other", "database storage")
        self.assertEqual(s.search("proj", "research", "backup"), [])
        self.assertEqual(s.search("proj", "user", "backup", scope="shared"), [])

    def test_hebrew_search_reindexes_update_and_delete(self):
        s = self.store
        record = s.create_note("p", "shared", "user", "שרת מקומי", "בדיקת זיכרון")
        self.assertEqual(s.search("p", "qa", "זיכרון")[0]["id"], record["id"])
        s.update_note(record["id"], "p", "user", "שרת אחר", "בדיקת משימות")
        self.assertEqual(s.search("p", "qa", "זיכרון"), [])
        s.delete_note(record["id"], "p", "user")
        self.assertEqual(s.search("p", "qa", "משימות"), [])
        self.assertEqual(s.export_notes("p", "user"), [])
        self.assertNotIn("זיכרון", str(s.audits()))

    def test_concurrent_writers_and_unicode_byte_cap(self):
        s = self.store
        with ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(lambda i: s.create_note("proj", "shared", None, str(i), "content")["id"], range(40)))
        self.assertEqual(len(set(ids)), 40)
        with self.assertRaises(ValueError):
            s.create_note("p", "private", "user", "too big", "א" * 40000)
        with self.assertRaises(ValueError):
            s.search("../bad", "user", "query")
        with self.assertRaises(ValueError):
            s.list_notes("p", "user", -1)

    def test_independent_connections_serialize_quota_and_approval_claims(self):
        stores = [self.store, Store(self.directory / "state.db")]
        self.addCleanup(stores[1].close)
        approval = self.store.request_file_delete("user", "p", "old.txt", {"bytes": 0})

        def race(operation):
            ready = threading.Barrier(2, timeout=3)

            def attempt(store):
                ready.wait()
                try:
                    operation(store)
                except ValueError as exc:
                    return str(exc)
                return "success"

            with ThreadPoolExecutor(max_workers=2) as pool:
                return sorted(pool.map(attempt, stores))

        with patch("memory.store.MAX_NOTES", 1):
            self.assertEqual(race(lambda s: s.create_note("p", "shared", None, "one", "entry")),
                             ["Project knowledge quota reached", "success"])
        self.assertEqual(race(lambda s: s.claim_delete(approval["id"], "admin", True)),
                         ["Approval is no longer pending", "success"])
        self.assertEqual(len(self.store.list_notes("p", "user")), 1)

    def test_concurrent_first_open_initializes_one_complete_database(self):
        path = self.directory / "new.db"
        ready = threading.Barrier(6, timeout=3)

        def create(index):
            ready.wait()
            with closing(Store(path)) as store:
                store.create_task(str(index), "p", "hello")

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(create, range(6)))
        with closing(Store(path)) as store:
            self.assertEqual({task["id"] for task in store.tasks()}, {str(i) for i in range(6)})

    def test_first_open_can_enable_wal_after_another_connection_releases_its_lock(self):
        path = self.directory / "rollback.db"
        blocked = threading.Event()
        from memory.store import _enable_wal

        class ObservedConnection(sqlite3.Connection):
            def execute(self, sql, *args):
                try:
                    return super().execute(sql, *args)
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                        blocked.set()
                    raise

        def switch_mode():
            with closing(sqlite3.connect(path, timeout=0.05, factory=ObservedConnection)) as connection:
                _enable_wal(connection)
                return connection.execute("PRAGMA journal_mode").fetchone()[0]

        with closing(sqlite3.connect(path)) as writer, ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute("CREATE TABLE preserved(value TEXT)")
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO preserved VALUES ('kept')")
            outcome = pool.submit(switch_mode)
            try:
                self.assertTrue(blocked.wait(3), "The second connection did not encounter the held writer")
            finally:
                writer.commit()
            self.assertEqual(outcome.result(timeout=5), "wal")
            self.assertEqual(writer.execute("SELECT value FROM preserved").fetchone(), ("kept",))

    def test_online_backup_roundtrip_refuses_overwrite_and_invalid_sources(self):
        s = self.store
        s.create_task("keep", "p", "snapshot")
        s.set_task("keep", "completed", "saved")
        s.create_note("p", "shared", None, "Evidence", "Retained document", "document")
        backup = self.directory / "snap.db"
        s.backup(backup)
        s.create_task("later", "p", "after snapshot")
        dest = self.directory / "fresh.db"
        Store.restore(backup, dest)
        with self.assertRaises(FileExistsError):
            Store.restore(backup, dest)
        with self.assertRaises(FileExistsError):
            s.backup(backup)
        restored = Store(dest)
        self.addCleanup(restored.close)
        self.assertEqual(restored.task("keep")["result"], "saved")
        self.assertEqual(restored.search("p", "user", "retained")[0]["kind"], "document")
        with self.assertRaises(KeyError):
            restored.task("later")
        invalid = self.directory / "invalid"
        invalid.write_bytes(b"unrecognized")
        with self.assertRaises(sqlite3.DatabaseError):
            Store.restore(invalid, self.directory / "unused.db")
        self.assertFalse((self.directory / "unused.db").exists())

    def test_refuses_hardlinked_database_on_open(self):
        linked = self.directory / "linked.sqlite3"
        os.link(self.directory / "state.db", linked)
        with self.assertRaisesRegex(ValueError, "single link"):
            Store(linked)

    def test_schema_number_alone_does_not_qualify_a_file_for_open_or_restore(self):
        candidate = self.directory / "incomplete.db"
        db = sqlite3.connect(candidate)
        try:
            db.executescript("CREATE TABLE sample(value TEXT); PRAGMA user_version=1;")
        finally:
            db.close()
        with self.assertRaisesRegex(ValueError, "schema"):
            Store(candidate)
        target = self.directory / "restored.db"
        with self.assertRaisesRegex(ValueError, "schema"):
            Store.restore(candidate, target)
        self.assertFalse(target.exists())

    def test_restore_refuses_a_destination_with_leftover_sqlite_files(self):
        dest = self.directory / "fresh.db"
        sidecar = self.directory / "fresh.db-wal"
        sidecar.write_bytes(b"leftover")
        with self.assertRaises(FileExistsError):
            self.store.backup(dest)
        self.assertFalse(dest.exists())
        self.assertEqual(sidecar.read_bytes(), b"leftover")
