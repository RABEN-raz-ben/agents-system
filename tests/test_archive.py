import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from backend.runtime import InstanceLock
from memory.store import Store
from scripts import archive
from scripts.accept_restore import REVIEWED_V5_RELEASE, expected_upgrade, record_hashes
from scripts.archive import DATABASE, MANIFEST, backup, restore, verify
from tools.registry import ToolRegistry


class MigrationComparisonTests(unittest.TestCase):
    def test_exact_migration_preserves_fields_and_enforces_both_defaults(self):
        source = {"run": {"result": "original"}, "conversation": {"runs": [{"result": "original"}]},
                  "host_configuration": {"limits": {"max_workers": 3}}, "workspace_file": "מקור"}
        target = {"run": {"result": "original", "strength": None},
                  "conversation": {"runs": [{"result": "original", "strength": None}]},
                  "host_configuration": {"limits": {"max_workers": 4}}, "workspace_file": "מקור"}
        original_hashes = record_hashes(source)
        expected = record_hashes(expected_upgrade(source, REVIEWED_V5_RELEASE))
        self.assertEqual(expected, record_hashes(target))
        self.assertEqual(record_hashes(source), original_hashes)
        self.assertEqual(record_hashes(expected_upgrade(source, "other")), original_hashes)
        for path, value in [
            (("run", "strength"), "weak"), (("conversation", "runs", 0, "strength"), "strong"),
            (("host_configuration", "limits", "max_workers"), 8), (("workspace_file",), ""),
            (("run", "result"), "lost"), (("run", "unexpected_new_field"), None),
        ]:
            with self.subTest(path=path):
                altered = deepcopy(target)
                parent = altered
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = value
                self.assertNotEqual(expected, record_hashes(altered))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "live"
        self.archive = self.root / "snap"
        self.fresh = self.root / "restored"
        s = Store(self.data / DATABASE)
        try:
            s.create_task("retained", "demo", "task history")
            s.set_task("retained", "completed", "real retained result")
            s.create_note("demo", "private", "user", "secret", "validated private memory")
            tools = ToolRegistry(s, self.data / "workspace")
            tools.invoke("user", "demo", "files.create", {"path": "שלום.txt", "content": "  test\n"},
                         {"files.create"})
        finally:
            s.close()
        self.original = self.data / "workspace" / "demo" / "שלום.txt"
        (self.data / "workspace/demo/empty").mkdir()
        (self.data / ".env").write_text("private-role-config")

    def test_full_verified_roundtrip(self):
        snapshot = backup(self.data, self.archive)
        self.assertEqual(snapshot, verify(self.archive))
        self.assertEqual(restore(self.archive, self.fresh), snapshot)
        s = Store(self.fresh / DATABASE)
        try:
            self.assertEqual(s.task("retained")["result"], "real retained result")
            self.assertEqual(s.export_notes("demo", "user")[0]["scope"], "private")
            workspace = ToolRegistry(s, self.fresh / "workspace")
            restored = workspace.invoke("user", "demo", "files.read", {"path": "שלום.txt"}, {"files.read"})
            self.assertEqual(restored["content"], "  test\n")
        finally:
            s.close()
        self.assertTrue((self.fresh / "workspace/demo/empty").is_dir())
        self.assertFalse((self.fresh / ".env").exists())
        self.assertFalse((self.archive / ".env").exists())
        self.assertFalse((self.fresh / MANIFEST).exists())

    def test_sqlite_statistics_survive_roundtrip(self):
        with closing(sqlite3.connect(self.data / DATABASE)) as db:
            db.execute("ANALYZE")
            source_rows = db.execute("SELECT * FROM sqlite_stat1 ORDER BY tbl,idx").fetchall()
        self.assertTrue(source_rows)
        backup(self.data, self.archive)
        restore(self.archive, self.fresh)
        with closing(sqlite3.connect(self.fresh / DATABASE)) as db:
            self.assertEqual(db.execute("SELECT * FROM sqlite_stat1 ORDER BY tbl,idx").fetchall(), source_rows)

    def test_case_distinct_workspace_projects_survive_roundtrip(self):
        originals = {"Team": "upper project", "team": "lower project"}
        with closing(Store(self.data / DATABASE)) as store:
            tools = ToolRegistry(store, self.data / "workspace")
            for project, content in originals.items():
                tools.invoke("user", project, "files.create", {"path": "shared.txt", "content": content},
                             {"files.create"})
        snapshot = backup(self.data, self.archive)
        self.assertTrue(any(p.startswith(".project-") for p in snapshot["workspace"]["directories"]))
        restore(self.archive, self.fresh)
        with closing(Store(self.fresh / DATABASE)) as store:
            tools = ToolRegistry(store, self.fresh / "workspace")
            for project, content in originals.items():
                result = tools.invoke("user", project, "files.read", {"path": "shared.txt"}, {"files.read"})
                self.assertEqual(result["content"], content)

    def test_standalone_owner_ledger_requires_explicit_missing_workspace(self):
        owner = self.root / "owner"
        with closing(Store(owner / DATABASE)) as ledger:
            ledger.audit("owner", "external.declined", {"receipt": "synthetic"})
        with self.assertRaises(FileNotFoundError):
            backup(owner, self.archive)
        backup(owner, self.archive, allow_missing_workspace=True)
        restore(self.archive, self.fresh)
        with closing(Store(self.fresh / DATABASE)) as ledger:
            self.assertEqual(ledger.audits()[0]["action"], "external.declined")
        self.assertEqual(list((self.fresh / "workspace").iterdir()), [])

    def test_stopped_service_and_absent_target_required(self):
        with InstanceLock(self.data):
            with self.assertRaises(RuntimeError):
                backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())
        backup(self.data, self.archive)
        with self.assertRaises(FileExistsError):
            backup(self.data, self.archive)
        self.fresh.mkdir()
        (self.fresh / "keep").write_text("untouched")
        with self.assertRaises(FileExistsError):
            restore(self.archive, self.fresh)
        self.assertEqual((self.fresh / "keep").read_text(), "untouched")
        with self.assertRaises(ValueError):
            backup(self.data, self.data / "nested")

    def test_failed_restore_rename_releases_target_for_exact_retry(self):
        snapshot = backup(self.data, self.archive)
        with patch.object(archive.os, "replace", side_effect=OSError("destination I/O failure")):
            with self.assertRaisesRegex(OSError, "destination I/O failure"):
                restore(self.archive, self.fresh)
        self.assertFalse(self.fresh.exists())
        self.assertEqual(list(self.root.glob(".relay-migration-*")), [])
        self.assertEqual(verify(self.archive), snapshot)
        self.assertEqual(restore(self.archive, self.fresh), snapshot)
        with closing(Store(self.fresh / DATABASE)) as restored:
            self.assertEqual(restored.task("retained")["result"], "real retained result")
        self.assertEqual((self.fresh / "workspace/demo/שלום.txt").read_bytes(), self.original.read_bytes())

    def test_backup_rejects_an_orphan_event_without_modifying_the_source(self):
        with closing(sqlite3.connect(self.data / DATABASE)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO events(task_id,kind,detail,created_at) VALUES('missing','status','{}','A')")
        with self.assertRaisesRegex(ValueError, "invalid references"):
            backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())
        with closing(sqlite3.connect(self.data / DATABASE)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE task_id='missing'").fetchone()[0], 1)
            db.execute("DELETE FROM events WHERE task_id='missing'")
        snapshot = backup(self.data, self.archive)
        self.assertEqual(verify(self.archive), snapshot)

    def test_verification_detects_tamper_before_publishing(self):
        backup(self.data, self.archive)
        copied = self.archive / "workspace" / "demo" / "שלום.txt"
        copied.write_text("Mutated")
        for action in [lambda: verify(self.archive), lambda: restore(self.archive, self.fresh)]:
            with self.assertRaisesRegex(ValueError, "manifest mismatch"):
                action()
        self.assertFalse(self.fresh.exists())
        self.assertEqual(list(self.root.glob(".relay-migration-*")), [])
        copied.write_text("  test\n")
        (self.archive / "workspace/demo/empty").rmdir()
        with self.assertRaisesRegex(ValueError, "manifest mismatch"):
            restore(self.archive, self.fresh)

    def test_directory_sync_failures_keep_publication_state_explicit(self):
        original_sync = archive._sync_directory

        def sync_except(location):
            def synced(path):
                if path == location or path.name == location:
                    raise OSError("Injected directory sync failure")
                original_sync(path)
            return synced

        with patch.object(archive, "_sync_directory", sync_except("payload")):
            with self.assertRaisesRegex(OSError, "directory sync failure"):
                backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())

        with patch.object(archive, "_sync_directory", sync_except(self.root.resolve())):
            with self.assertRaisesRegex(OSError, "directory sync failure"):
                backup(self.data, self.archive)
        self.assertEqual(verify(self.archive)["workspace"]["files"]["demo/שלום.txt"]["bytes"], len(b"  test\n"))

    def test_manifest_paths_are_never_used_to_write(self):
        backup(self.data, self.archive)
        outside = self.root / "outside.txt"
        info = json.loads((self.archive / MANIFEST).read_text())
        info["workspace"]["files"]["../../outside.txt"] = {"bytes": 1, "sha256": "anything"}
        (self.archive / MANIFEST).write_text(json.dumps(info))
        with self.assertRaises(ValueError):
            restore(self.archive, self.fresh)
        self.assertFalse(outside.exists())
        self.assertFalse(self.fresh.exists())

    def test_rejected_snapshot_members_release_descriptors(self):
        backup(self.data, self.archive)
        fd_directory = Path("/dev/fd")
        for name in (MANIFEST, DATABASE):
            member = self.archive / name
            original = member.read_bytes()
            member.unlink()
            for kind in ("directory", "fifo"):
                with self.subTest(member=name, kind=kind):
                    if kind == "directory":
                        member.mkdir()
                    else:
                        os.mkfifo(member)
                    before = len(os.listdir(fd_directory))
                    for _ in range(3):
                        with self.assertRaises(ValueError):
                            verify(self.archive)
                    self.assertEqual(len(os.listdir(fd_directory)), before)
                    if kind == "directory":
                        member.rmdir()
                    else:
                        member.unlink()
            member.write_bytes(original)

    def test_links_and_special_files_abort_without_writing(self):
        workspace = self.data / "workspace/demo"
        linked = workspace / "linked"
        for make in [lambda: linked.symlink_to(self.data / DATABASE),
                     lambda: linked.symlink_to(self.data, target_is_directory=True),
                     lambda: os.link(self.root / "live/.env", linked), lambda: os.mkfifo(linked)]:
            make()
            with self.assertRaises(ValueError):
                backup(self.data, self.archive)
            self.assertFalse(self.archive.exists())
            linked.unlink()
        backup(self.data, self.archive)
        member = self.archive / "workspace" / "demo" / "שלום.txt"
        member.unlink()
        member.symlink_to(self.original)
        with self.assertRaises(ValueError):
            restore(self.archive, self.fresh)
        self.assertFalse(self.fresh.exists())

    def test_reject_extra_entries_and_unexpected_database_schema(self):
        backup(self.data, self.archive)
        extra = self.archive / "unmanifested"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "unexpected entries"):
            verify(self.archive)
        extra.unlink()
        # A consistent DB with the release version but an unexpected trigger is rejected.
        db = sqlite3.connect(self.data / DATABASE)
        db.execute("CREATE TRIGGER extra AFTER INSERT ON notes BEGIN SELECT 1; END;")
        db.close()
        second = self.root / "next"
        with self.assertRaisesRegex(ValueError, "schema does not match"):
            backup(self.data, second)
        self.assertFalse(second.exists())

    def test_refuse_linked_lock_and_nonexistent_database(self):
        lock = self.data / ".instance.lock"
        lock.symlink_to(self.original)
        with self.assertRaises(ValueError):
            backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())
        lock.unlink()
        (self.data / DATABASE).unlink()
        with self.assertRaises(FileNotFoundError):
            backup(self.data, self.archive)
        self.assertFalse((self.data / DATABASE).exists())
