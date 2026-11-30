from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from memory.store import Store
from scripts import archive, compose_state


class ComposeTransferTests(unittest.TestCase):
    def test_publish_only_a_verified_fresh_snapshot(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "source"
            with_store = Store(state / archive.DATABASE)
            with_store.create_task("one", "test", "fixture")
            with_store.close()
            (state / "workspace").mkdir()
            dest = root / "backup"
            with self.assertRaises(ValueError), compose_state.snapshot_destination(dest) as staged:
                staged.mkdir()
            self.assertFalse(dest.exists())
            with compose_state.snapshot_destination(dest) as staged:
                archive.backup(state, staged)
            archive.verify(dest)
            with self.assertRaises(FileExistsError), compose_state.snapshot_destination(dest):
                self.fail("Existing snapshot must be preserved")

    @patch("scripts.compose_state.run")
    def test_never_export_absent_or_running_project(self, run):
        run.return_value.stdout = ""
        with self.assertRaises(ValueError):
            compose_state.app_stopped(("docker", "compose"), require_existing=True)
        run.return_value.stdout = "running"
        with self.assertRaises(ValueError):
            compose_state.app_stopped(("docker", "compose"), require_existing=True)
