import asyncio
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import secrets
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.app import create_app
from backend.runtime import AUTOMATION_RESTORE_HOLD, RESTORE_IN_PROGRESS, InstanceLock
from memory.store import Store
from scripts import archive, compose_state


class ComposeTransferTests(unittest.TestCase):
    def snapshot_fixture(self, root):
        source, snapshot = root / "source", root / "snapshot"
        with closing(Store(source / archive.DATABASE)) as store:
            store.create_task("one", "test", "fixture")
        (source / "workspace").mkdir()
        (source / "workspace" / "proof.txt").write_text("verified input")
        archive.backup(source, snapshot)
        return snapshot

    def stream_fixture(self, root):
        snapshot = self.snapshot_fixture(root)
        stream = BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            for item in snapshot.iterdir():
                tar.add(item, arcname=item.name)
        stream.seek(0)
        return stream

    def test_compose_import_stream_is_accepted_by_the_receiver(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            snapshot = self.snapshot_fixture(root)
            target = root / "target"

            def container(*args, stdin):
                self.assertEqual(args[-4:], ("python", "-m", "scripts.compose_state", "receive"))
                compose_state.receive_state(target, stdin)

            with patch.object(compose_state, "app_stopped") as stopped, patch.object(compose_state, "run", container):
                compose = ("docker", "compose")
                compose_state.import_state(compose, snapshot)
                stopped.assert_called_once_with(compose, require_existing=False)
            self.assertTrue((target / AUTOMATION_RESTORE_HOLD).is_file())
            self.assertEqual((target / "workspace" / "proof.txt").read_text(), "verified input")

    def test_volume_receiver_checks_startup_lock_and_preserves_verified_state(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            stream = self.stream_fixture(root)
            with InstanceLock(target), self.assertRaisesRegex(RuntimeError, "in use"):
                compose_state.receive_state(target, stream)
            self.assertEqual(stream.tell(), 0)
            compose_state.receive_state(target, stream)
            self.assertFalse((target / RESTORE_IN_PROGRESS).exists())
            self.assertEqual((target / "workspace" / "proof.txt").read_text(), "verified input")
            self.assertEqual((target / archive.DATABASE).stat().st_mode & 0o777, 0o600)
            with InstanceLock(target), closing(Store(target / archive.DATABASE)) as store:
                self.assertEqual(store.task("one")["prompt"], "fixture")
            stream.seek(0)
            with self.assertRaisesRegex(ValueError, "State volume is occupied"):
                compose_state.receive_state(target, stream)
            self.assertEqual(stream.tell(), 0)

    def test_interruption_leaves_target_unavailable_to_startup_and_reimport(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            stream = self.stream_fixture(root)
            replace = os.replace

            def fail_mid_publish(src, dest):
                if dest == target / "workspace":
                    # A workbench trying to open the volume before this failure competes for the lock.
                    with self.assertRaisesRegex(RuntimeError, "in use"), InstanceLock(target):
                        self.fail("Startup and import must be exclusive")
                    raise OSError("simulated write failure")
                replace(src, dest)

            with patch.object(compose_state.os, "replace", side_effect=fail_mid_publish):
                with self.assertRaisesRegex(OSError, "simulated write failure"):
                    compose_state.receive_state(target, stream)
            self.assertTrue((target / archive.DATABASE).exists())
            self.assertFalse((target / "workspace").exists())
            self.assertTrue((target / RESTORE_IN_PROGRESS).is_file())
            env = {role: secrets.token_urlsafe(32) for role in ("ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN")}
            env["DATA_DIR"] = str(target)
            app = create_app(env)

            async def start():
                async with app.router.lifespan_context(app):
                    self.fail("An incomplete volume must stay unserved")

            with self.assertRaisesRegex(RuntimeError, "incomplete import"):
                asyncio.run(start())
            with self.assertRaisesRegex(RuntimeError, "fresh destination"):
                compose_state.receive_state(target, stream)

    def test_receiver_rejects_non_regular_transfer_members(self):
        with TemporaryDirectory() as tmp:
            stream = BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as tar:
                link = tarfile.TarInfo("workspace/proof.txt")
                link.type = tarfile.SYMTYPE
                link.linkname = "peer.txt"
                tar.addfile(link)
            stream.seek(0)
            target = Path(tmp) / "target"
            with self.assertRaisesRegex(ValueError, "files and directories"):
                compose_state.receive_state(target, stream)
            self.assertFalse((target / "workspace").exists())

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
