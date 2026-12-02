"""Archive trust-boundary tests with disposable Relay schema and synthetic data."""

import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from memory.store import SCHEMA_VERSION, Store, check_schema
from ops.run_inspector.archive import Archive, DATABASE, MAX_DATABASE, MAX_EVENTS, MAX_MANIFEST
from ops.run_inspector.common import InspectorError


class ArchiveReaderTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.archive = self.root / "archive"
        self.archive.mkdir()
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.model = self.store.conversations
        self.run = self.new_run("default")
        self.save()

    def new_run(self, project):
        thread = self.model.create_conversation(project, "Synthetic private thread", actor="operator")
        return self.model.create_run(project, thread["id"], "A private synthetic question",
                                     "direct", 1024, actor="operator")["id"]

    def save(self, data=None, *, schema=SCHEMA_VERSION):
        # Serialize scratch data for corruption tests. The integration lane uses the
        # production archive command and a normal Relay execution to prove ingress.
        if data is None:
            data = self.store._db.serialize()
        (self.archive / DATABASE).write_bytes(data)
        record = {"format": 1, "schema": schema, "database": {"bytes": len(data),
                  "sha256": hashlib.sha256(data).hexdigest()},
                  "workspace": {"files": {}, "directories": []}}
        (self.archive / "manifest.json").write_text(json.dumps(record))

    def test_schema_identity_query_only_and_scope(self):
        self.model.create_project("other", "Other", actor="operator")
        foreign = self.new_run("other")
        self.save()
        with Archive(self.archive) as archive:
            self.assertEqual([row["id"] for row in archive.list_runs("default")], [self.run])
            for project, run in (("default", foreign), ("other", self.run)):
                with self.assertRaisesRegex(InspectorError, "unavailable"):
                    archive.read_run(project, run)
            for query in ("SELECT content FROM conversation_messages",
                          "UPDATE conversation_runs SET status='cancelled'",
                          "ATTACH ':memory:' AS more", "PRAGMA query_only=OFF"):
                with self.subTest(query=query), self.assertRaises(sqlite3.DatabaseError):
                    archive._db.execute(query)
        self.store._db.execute("ALTER TABLE conversation_run_events RENAME TO saved_events")
        self.store._db.execute("CREATE VIEW conversation_run_events AS SELECT * FROM saved_events")
        self.save()
        with self.assertRaisesRegex(InspectorError, "schema"):
            with Archive(self.archive):
                self.fail("Unexpected schema accepted")

    def test_manifest_digest_and_future_version(self):
        path = self.archive / "manifest.json"
        manifest = json.loads(path.read_bytes())
        for changes in ({"schema": SCHEMA_VERSION + 1}, {"schema": 13}, {"format": True},
                        {"database": {"bytes": 1, "sha256": "0" * 64}},
                        {"database": {**manifest["database"], "sha256": "0" * 64}}):
            path.write_text(json.dumps({**manifest, **changes}))
            with self.subTest(changes=changes), self.assertRaises(InspectorError):
                with Archive(self.archive):
                    self.fail("Invalid manifest accepted")

    def test_stale_event_index_rejected_even_with_matching_manifest(self):
        # Simulate a torn storage snapshot: its table has the new event, while
        # the index page still reflects an earlier, valid empty index.
        with closing(Store(":memory:")) as empty:
            sql = "SELECT rootpage FROM sqlite_schema WHERE name='conversation_run_events_order'"
            page = empty._db.execute(sql).fetchone()[0]
            self.assertEqual(page, self.store._db.execute(sql).fetchone()[0])
            page_size = empty._db.execute("PRAGMA page_size").fetchone()[0]
            block = slice((page - 1) * page_size, page * page_size)
            old_page = empty._db.serialize()[block]
        corrupt = bytearray(self.store._db.serialize())
        self.assertNotEqual(corrupt[block], old_page)
        corrupt[block] = old_page
        self.save(corrupt)
        with self.assertRaisesRegex(InspectorError, "integrity"), Archive(self.archive):
            pass

    def test_v13_archive_keeps_original_catalog_and_provenance(self):
        self.store._db.execute("ALTER TABLE chat_search_policy DROP COLUMN secondary_search")
        self.store._db.execute("ALTER TABLE chat_search_policy DROP COLUMN adaptive_research")
        self.store._db.execute("PRAGMA user_version=13")
        self.assertEqual(check_schema(self.store._db), 13)
        self.save(schema=13)
        with Archive(self.archive) as archive:
            self.assertEqual(archive.schema, 13)
            self.assertEqual(archive.list_runs("default")[0]["id"], self.run)

    def test_archive_after_real_relay_schema_upgrade(self):
        previous = self.root / "previous.sqlite3"
        self.store.backup(previous)
        with closing(sqlite3.connect(previous)) as db, db:
            db.execute("ALTER TABLE chat_search_policy DROP COLUMN secondary_search")
            db.execute("ALTER TABLE chat_search_policy DROP COLUMN adaptive_research")
            db.execute("ALTER TABLE chat_search_policy DROP COLUMN follow_links")
            db.execute("PRAGMA user_version=12")
            self.assertEqual(check_schema(db), 12)
        migrated = self.root / "migrated.sqlite3"
        with closing(Store(previous)) as relay:
            self.assertEqual(check_schema(relay._db), SCHEMA_VERSION)
            relay.backup(migrated)
        self.save(migrated.read_bytes())
        with Archive(self.archive) as archive:
            run, events = archive.read_run("default", self.run)
            self.assertEqual(run["id"], self.run)
            self.assertEqual(events[0]["detail"]["status"], "queued")

    def test_sidecars_and_paths_never_follow_links(self):
        for name in (DATABASE + "-wal", DATABASE + "-shm", DATABASE + "-journal", ".instance.lock"):
            path = self.archive / name
            path.symlink_to(self.root / "does-not-exist")
            with self.subTest(name=name), self.assertRaises(InspectorError), Archive(self.archive):
                pass
            path.unlink()
        alias = self.root / "linked-parent"
        alias.symlink_to(self.root, target_is_directory=True)
        for path in (alias / "archive", self.archive / ".." / "archive"):
            with self.subTest(path=path), self.assertRaises(InspectorError), Archive(path):
                pass
        for name in (DATABASE, "manifest.json"):
            original = self.archive / name
            outside = self.root / name
            original.rename(outside)
            original.symlink_to(outside)
            with self.subTest(name=name), self.assertRaises(InspectorError), Archive(self.archive):
                pass
            original.unlink()
            os.link(outside, original)
            with self.subTest(name=name), self.assertRaises(InspectorError), Archive(self.archive):
                pass
            outside.unlink()

    def test_input_limits_precede_database_ingestion(self):
        for name, size in ((DATABASE, MAX_DATABASE), ("manifest.json", MAX_MANIFEST)):
            with (self.archive / name).open("r+b") as stream:
                stream.truncate(size + 1)
            with self.subTest(name=name), self.assertRaises(InspectorError), Archive(self.archive):
                pass
            self.save()
        self.store._db.execute("UPDATE conversation_run_events SET detail=?", ('"' + "x" * 16384 + '"',))
        self.save()
        with Archive(self.archive) as archive, self.assertRaisesRegex(InspectorError, "source contract"):
            archive.read_run("default", self.run)
        self.store._db.execute("UPDATE conversation_run_events SET detail=?", ("[" * 25 + "]" * 25,))
        self.save()
        with Archive(self.archive) as archive, self.assertRaisesRegex(InspectorError, "nesting"):
            archive.read_run("default", self.run)

    def test_event_and_index_caps(self):
        with self.store._db:
            self.store._db.execute("UPDATE conversation_runs SET created_at='redacted-invalid-date'")
        self.save()
        with Archive(self.archive) as archive:
            self.assertIsNone(archive.list_runs("default")[0]["created_at"])
        for _ in range(20):
            self.new_run("default")
        self.store._db.executemany(
            "INSERT INTO conversation_run_events(run_id,kind,detail,created_at) VALUES(?,?,?,?)",
            ((self.run, "run.stage", '{"stage":"act"}', "2026-01-01T00:00:00Z")
             for _ in range(MAX_EVENTS)))
        self.save()
        with Archive(self.archive) as archive:
            self.assertEqual(len(archive.list_runs("default")), 20)
            self.assertTrue(archive.list_was_truncated)
            with self.assertRaisesRegex(InspectorError, "event limit"):
                archive.read_run("default", self.run)
