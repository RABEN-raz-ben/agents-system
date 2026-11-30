import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.runtime import InstanceLock
from memory.store import Store
from scripts.archive import DATABASE, MANIFEST, backup, restore, verify
from tools.registry import ToolRegistry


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
