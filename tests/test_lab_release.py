"""Verify exact release review, staged SQLite migration and rollback isolation."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from lab.release import apply_reviewed_install, rehearse_release, review_install
from lab.workspace import PreparedCandidate
from memory.store import SCHEMA, SCHEMA_VERSION
from scripts.archive import DATABASE


class ReleaseTests(unittest.TestCase):
    def test_owner_review_materializes_exact_version_and_original_rollback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "previous"
            original.mkdir(mode=0o700)
            (original / "workspace").mkdir()
            (original / "workspace" / "proof.txt").write_text("Synthetic recoverable file\n")
            with closing(sqlite3.connect(original / DATABASE)) as db, db:
                db.executescript(SCHEMA.read_text())
                db.execute("PRAGMA user_version=1")
            before = (original / DATABASE).read_bytes()
            candidate = PreparedCandidate("f" * 40, b"x=1\n", b"x=2\n", b"synthetic reviewed patch\n", root)
            release = root / "release"
            arguments = {"version": "1.0.0-lab", "candidate": candidate,
                         "evaluation_sha256": sha256(b"independent evidence").hexdigest()}
            with self.assertRaises(PermissionError):
                rehearse_release(original, release, **arguments)
            receipt = rehearse_release(original, release, qualified=True, **arguments)
            self.assertEqual((receipt["baseline_schema"], receipt["staged_schema"]), (1, SCHEMA_VERSION))
            self.assertTrue(receipt["rollback_verified"])
            target = root / "fresh-staging"
            plan = review_install(release, target)
            self.assertEqual(plan["manifest_sha256"], receipt["manifest_sha256"])
            self.assertTrue(plan["automations_disabled"])
            with self.assertRaises(PermissionError):
                apply_reviewed_install(release, root / "different", approval=plan["approval"])
            with self.assertRaises(PermissionError):
                apply_reviewed_install(release, target, approval=plan["approval"], rollback=True)
            with self.assertRaises(FileExistsError):
                review_install(release, original)
            self.assertEqual(apply_reviewed_install(release, target, approval=plan["approval"]), plan)
            self.assertEqual((target / "candidate.patch").read_bytes(), candidate.patch)
            self.assertEqual((target / "workspace" / "proof.txt").read_text(), "Synthetic recoverable file\n")
            with closing(sqlite3.connect(target / DATABASE)) as db:
                self.assertEqual(db.execute("SELECT enabled FROM automation_settings").fetchone()[0], 0)
            rollback = root / "fresh-rollback"
            rollback_plan = review_install(release, rollback, rollback=True)
            apply_reviewed_install(release, rollback, approval=rollback_plan["approval"], rollback=True)
            self.assertFalse((rollback / "candidate.patch").exists())
            with closing(sqlite3.connect(rollback / DATABASE)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual((original / DATABASE).read_bytes(), before)
            shutil.rmtree(target)
            with self.assertRaises(FileExistsError):
                apply_reviewed_install(release, target, approval=plan["approval"])
            (release / "candidate.patch").write_text("tampered")
            with self.assertRaises(ValueError):
                review_install(release, root / "another-fresh-destination")
