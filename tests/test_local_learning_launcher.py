"""Check consolidation of the standalone launcher without using a live Worker."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx
from fastapi.testclient import TestClient

from backend.control_plane import create_control_plane
from relay_cluster.db import Database
from relay_cluster.learning import Learning
from relay_cluster.queue import Queue
from scripts import local_learning as launcher
from tests.test_cluster_postgres import disposable_dsn


class LauncherTests(unittest.TestCase):
    def test_child_env_excludes_live_credentials_and_overrides(self):
        env = dict(PATH="/tools", HOME="/home/operator", DATABASE_URL="external",
                   RELAY_WORKER_TOKEN="wrong", PGHOST="remote", OPENAI_API_KEY="wrong",
                   HTTP_PROXY="remote", VERCEL="1", ADMIN_TOKEN="wrong")
        self.assertEqual(launcher.local_env(env), {"PATH": "/tools", "HOME": "/home/operator"})

    def test_local_inventory_refuses_remote_or_missing_model(self):
        for item in ({"name": "test:7b", "remote_model": "cloud"},
                     {"name": "test:7b", "remote_host": "remote"},
                     {"name": "other:7b"}, None, {"name": "test:7b"}):
            with self.subTest(item=item):
                def respond(request):
                    self.assertEqual(str(request.url), "http://127.0.0.1:11434/api/tags")
                    return httpx.Response(200, json={"models": [item]})
                with httpx.Client(transport=httpx.MockTransport(respond)) as client:
                    if item == {"name": "test:7b"}:
                        launcher.require_local_model(client, "test:7b")
                    else:
                        with self.assertRaisesRegex(RuntimeError, "not installed locally"):
                            launcher.require_local_model(client, "test:7b")

    def test_tokens_are_private_stable_and_reject_insecure_files(self):
        with TemporaryDirectory() as directory:
            key = Path(directory) / "key"
            first = launcher.private_token(key)
            self.assertEqual(len(first), 43)
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertEqual(launcher.private_token(key), first)
            linked = key.with_name("link")
            linked.symlink_to(key)
            with self.assertRaises(OSError):
                launcher.private_token(linked)
            key.chmod(0o644)
            with self.assertRaises(RuntimeError):
                launcher.private_token(key)


class BootstrapTests(unittest.TestCase):
    def test_current_schema_bootstrap_reopens_without_opt_in_or_new_identity(self):
        origin = disposable_dsn("RELAY_CLUSTER_TEST_DSN", {"relay_cluster_test"})
        if not origin:
            self.skipTest("requires disposable PostgreSQL")
        env = {"DATABASE_URL": origin, "RELAY_CLUSTER_LOCAL_DEV": "1", "RELAY_CLUSTER_ENABLED": "1"}
        # These fixed identifiers belong only to this launcher fixture in the disposable DB.
        with TemporaryDirectory() as directory:
            token = launcher.private_token(Path(directory) / "key")
        launcher.prepare_coordinator(env, token)
        launcher.prepare_coordinator(env, token)
        db = Database.from_env(env)
        try:
            queue = Queue(db)
            self.assertTrue(queue.authenticate(launcher.WORKER, token))
            workers = Learning(db).view(launcher.PROJECT)["workers"]
            self.assertEqual([(w["id"], w["kinds"]) for w in workers],
                             [(launcher.WORKER, ["learning"])])
            self.assertEqual(queue.project(launcher.PROJECT)["daily_tokens"], 100_000)
            self.assertFalse(Learning(db).view(launcher.PROJECT)["policy"]["enabled"])
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                launcher.prepare_coordinator(env, "Z" * 43)
            admin = "L" * 43  # Synthetic local fixture; not an actual credential.
            app = create_control_plane({**env, "RELAY_CONTROL_ADMIN_TOKEN": admin})
            with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
                self.assertEqual(client.get("/api/ready").status_code, 401)
                headers = {"Authorization": f"Bearer {admin}"}
                self.assertEqual(client.get("/api/ready", headers=headers).status_code, 200)
                response = client.get("/api/projects", headers=headers)
                self.assertEqual(response.status_code, 200)
                self.assertIn({"id": launcher.PROJECT, "title": launcher.PROJECT}, response.json())
        finally:
            db.close()
