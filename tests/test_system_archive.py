"""Cold recovery boundaries for disposable service and evaluator state."""

from contextlib import closing, redirect_stderr
import io
from pathlib import Path
import os
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution.app_runtime import CATALOG
from execution.repository_adoption import _SCHEMA, _PENDING_SCHEMA
from memory.store import Store
from scripts import lab_archive, system_archive
from scripts.accept_system_restore import evaluator_rehearsal


class SystemRecoveryTests(unittest.TestCase):
    def setUp(self):
        if sys.platform != "linux":
            # Exercise portable archive logic using an explicit Linux mount-inventory fixture.
            # A separate test checks the actual unsupported-host CLI result without the fixture.
            self.enterContext(patch.object(system_archive, "HOST_PLATFORM", "linux"))
            self.enterContext(patch("scripts.system_archive.open", side_effect=lambda *_:
                                    io.BytesIO(b"11 5 8:1 / / rw - ext4 /dev/device rw\n")))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve(strict=True)
        self.data = self.root / "data"
        self.broker = self.root / "broker"
        self.data.mkdir(0o700)
        self.broker.mkdir(0o700)
        Store(self.data / "workbench.sqlite3").close()
        self.bundle = self.root / "backup"
        self.target = self.root / "restored"

    def backup(self):
        return system_archive.backup(self.data, self.broker, self.bundle)["manifest_sha256"]

    def test_tampered_content_digest_and_changed_modes_refuse_atomic_restore(self):
        cache = self.broker / "dependencies"
        cache.mkdir(0o700)
        source = cache / "fixture"
        source.write_bytes(b"offline wheel fixture")
        source.chmod(0o700)
        pin = self.backup()
        archived = self.bundle / "broker/dependencies/fixture"
        self.assertEqual(archived.stat().st_mode & 0o777, 0o700)
        archived.chmod(0o600)
        with self.assertRaises(ValueError):
            system_archive.verify(self.bundle, pin)
        archived.chmod(0o700)
        archived.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            system_archive.restore(self.bundle, self.target, pin)
        self.assertFalse(self.target.exists())
        self.assertEqual(source.read_bytes(), b"offline wheel fixture")

    def test_fresh_targets_links_and_cross_plane_paths(self):
        confidential = self.root / "independent"
        confidential.mkdir(0o700)
        (confidential / "lab.sqlite3").touch(mode=0o600)
        cache = self.broker / "dependencies"
        cache.symlink_to(confidential, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            self.backup()
        self.assertFalse(self.bundle.exists())
        cache.unlink()
        with self.assertRaises(ValueError):
            system_archive.backup(self.data, self.broker, confidential / "archive")
        pin = self.backup()
        with self.assertRaises(ValueError):
            system_archive.restore(self.bundle, self.data / "derived", pin)
        with self.assertRaises(ValueError):
            system_archive.restore(self.bundle, confidential / "new", pin)
        self.target.mkdir(0o700)
        (self.target / "owner.txt").write_text("keep me")
        with self.assertRaises(FileExistsError):
            system_archive.restore(self.bundle, self.target, pin)
        self.assertEqual((self.target / "owner.txt").read_text(), "keep me")

    def test_foreign_mount_below_service_rejected_even_on_same_filesystem(self):
        nested = self.data / "workspace/private records"
        escaped = str(nested).replace(" ", r"\040")
        mountinfo = f"11 5 8:1 / / rw - ext4 /dev/x rw\n12 11 8:1 /other {escaped} rw - ext4 /dev/x rw\n"
        with patch("scripts.system_archive.open", return_value=io.BytesIO(mountinfo.encode())):
            with self.assertRaisesRegex(ValueError, "nested mounts"):
                self.backup()
        self.assertFalse(self.bundle.exists())
        vault = str(self.data / "integration-credentials")
        with patch("scripts.system_archive.open", return_value=io.BytesIO(mountinfo.replace(escaped, vault).encode())):
            system_archive._no_nested_mounts(self.data, {"workspace", "workbench.sqlite3"})

    def test_copied_workbench_verified_again_before_publication(self):
        pin = self.backup()
        original = system_archive.archive.restore
        def replace_binding(bundle, target):
            manifest = original(bundle, target)
            return dict(manifest, schema=0)
        with patch.object(system_archive.archive, "restore", replace_binding), self.assertRaises(ValueError):
            system_archive.restore(self.bundle, self.target, pin)
        self.assertFalse(self.target.exists())

    def test_orphan_session_refuses_backup_and_pending_review_is_not_transferred(self):
        apps = self.broker / "applications"
        apps.mkdir(0o700)
        catalog = apps / "catalog.sqlite"
        catalog.touch(0o600)
        with closing(sqlite3.connect(catalog)) as db, db:
            db.executescript(CATALOG)
            db.execute("INSERT INTO sessions VALUES ('p','g','r','o',1,'i',1,1,'synthetic-preview','pw',1)")
        with self.assertRaisesRegex(RuntimeError, "reconcile"):
            self.backup()
        self.assertFalse(self.bundle.exists())
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("DELETE FROM sessions")
            db.execute("INSERT INTO candidates VALUES ('p','b','r','synthetic-review','{}',1)")
        project = self.broker / "projects" / ("a" * 64)
        project.mkdir(mode=0o700, parents=True)
        journal = project / "repository-adoption.sqlite3"
        journal.touch(0o600)
        with closing(sqlite3.connect(journal)) as db, db:
            db.execute(_SCHEMA)
            db.execute(_PENDING_SCHEMA)
            db.execute("INSERT INTO verification VALUES ('id','b','c','f','t','synthetic-edit',1)")
        pin = self.backup()
        system_archive.restore(self.bundle, self.target, pin)
        copied = self.target / "broker/applications/catalog.sqlite"
        self.assertNotIn(b"synthetic-preview", copied.read_bytes())
        self.assertNotIn(b"synthetic-review", copied.read_bytes())
        with closing(sqlite3.connect(self.target / "broker/projects" / project.name / journal.name)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM verification").fetchone()[0], 0)
        with closing(sqlite3.connect(journal)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM verification").fetchone()[0], 1)

    def test_links_inside_project_and_unrecognized_broker_storage_refused(self):
        cache = self.broker / "development-dependencies"
        cache.mkdir(0o700)
        link = cache / "wheel"
        os.link(self.data / "workbench.sqlite3", link)
        with self.assertRaises(ValueError):
            self.backup()
        link.unlink()
        link.symlink_to(self.data / "workbench.sqlite3")
        with self.assertRaises((ValueError, OSError)):
            self.backup()
        link.unlink()
        (self.broker / ".env").touch()
        with self.assertRaises(ValueError):
            self.backup()
        self.assertFalse(self.bundle.exists())

    def test_independent_lab_history_and_recovery_quarantine(self):
        self.assertEqual(evaluator_rehearsal(self.root)["held_requests"], 1)
        with self.assertRaises(ValueError):
            lab_archive.restore(self.root / "protected-bundle", self.data / "lab", "0" * 64)


class ArchivePlatformTests(unittest.TestCase):
    def test_combined_and_evaluator_clis_deny_unavailable_mount_inventory(self):
        for platform, raw in (("darwin", b""), ("linux", b""), ("linux", b"malformed mount line")):
            for cli in (system_archive.main, lab_archive.main):
                with self.subTest(platform=platform, cli=cli.__module__, inventory=raw):
                    error = io.StringIO()
                    with (patch.object(system_archive, "HOST_PLATFORM", platform),
                          patch("scripts.system_archive.open", return_value=io.BytesIO(raw)),
                          redirect_stderr(error), self.assertRaises(SystemExit) as stopped):
                        cli(["verify", "/unopened-source", "--manifest-sha256", "a" * 64])
                    self.assertEqual(stopped.exception.code, 2)
                    self.assertIn("require Linux with a readable /proc/self/mountinfo", error.getvalue())
        with (patch.object(system_archive, "HOST_PLATFORM", "linux"),
              patch("scripts.system_archive.open", side_effect=FileNotFoundError),
              self.assertRaisesRegex(system_archive.ArchivePlatformError, "require Linux")):
            system_archive._mount_points()
