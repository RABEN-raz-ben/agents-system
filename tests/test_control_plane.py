"""Hosted configuration, fail-closed routing, and global database admission."""

import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

import app as vercel_entrypoint
from backend import control_plane
from backend.control_plane import create_control_plane
from relay_cluster.db import ClusterError, Database
from relay_cluster.queue import Queue


ROOT = Path(__file__).resolve().parents[1]


class ControlPlaneConfigTests(unittest.TestCase):
    def test_unconfigured_build_can_serve_shell_but_api_fails_closed(self):
        with TestClient(create_control_plane({})) as client:
            self.assertEqual(client.get("/healthz").json(), {"status": "ok", "mode": "control"})
            shell = client.get("/")
            self.assertIn("/app.js", shell.text)
            self.assertIn("frame-ancestors 'none'", shell.headers["Content-Security-Policy"])
            self.assertEqual(client.get("/login-key-limit.js").text, "export default 256;")
            self.assertEqual(client.get("/api/session").status_code, 503)
            self.assertEqual(client.get("/.env").status_code, 404)
            self.assertEqual(client.get("/docs").status_code, 404)

    def test_vercel_uses_control_entrypoint_and_excludes_protected_data(self):
        config = json.loads((ROOT / "vercel.json").read_text())
        self.assertIs(vercel_entrypoint.app, control_plane.app)
        self.assertEqual(config["regions"], ["fra1"])
        function = config["functions"]["app.py"]
        self.assertLessEqual(function["maxDuration"], 15)
        self.assertLessEqual(len(function["excludeFiles"]), 256, "Vercel rejects a longer excludeFiles glob")
        upload_exclusions = (ROOT / ".vercelignore").read_text().splitlines()
        self.assertIn(".git", upload_exclusions)
        for name in (".data/**", "lab/fixtures/**", "private-evaluations/**", "tests/**", "**/.env*"):
            self.assertIn(name, function["excludeFiles"])


@unittest.skipUnless(os.environ.get("RELAY_CLUSTER_TEST_DSN") and shutil.which("openssl"),
                     "Requires disposable PostgreSQL tools and openssl")
class ControlPlanePoolTests(unittest.TestCase):
    def test_tls_role_limit_caps_independent_function_instances(self):
        from scripts.cluster_test_database import temporary_database

        with TemporaryDirectory(prefix="relay-control-tls-") as folder:
            home = Path(folder)
            cfg, cert, key = (home / name for name in ("openssl.cnf", "test.crt", "test.key"))
            cfg.write_text("[req]\ndistinguished_name=dn\nx509_extensions=extensions\n"
                           "[dn]\nCN=localhost\n[extensions]\nsubjectAltName=DNS:localhost\n")
            subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1",
                            "-subj", "/CN=localhost", "-config", str(cfg), "-keyout", str(key), "-out", str(cert)],
                           check=True, capture_output=True, timeout=10)
            key.chmod(0o600)
            with temporary_database(tls=(cert, key)) as (dsn, _):
                from psycopg import sql

                dsn = dsn.replace("@127.0.0.1:", "@localhost:")
                env = {"RELAY_CLUSTER_CA_FILE": str(cert)}
                owner = Database(dsn, env)
                self.addCleanup(owner.close)
                owner.migrate()
                invalid = Database(dsn, env, serverless=True)
                self.addCleanup(invalid.close)
                with self.assertRaisesRegex(ClusterError, "invalid_configuration"):
                    invalid.probe()
                password = secrets.token_urlsafe(32)
                with owner.transaction() as conn:
                    conn.execute(sql.SQL("CREATE ROLE relay_capped LOGIN CONNECTION LIMIT 1 PASSWORD {}").format(sql.Literal(password)))
                    conn.execute("GRANT USAGE ON SCHEMA relay_cluster TO relay_capped")
                    conn.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA relay_cluster TO relay_capped")
                    conn.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA relay_cluster TO relay_capped")
                    conn.execute("REVOKE INSERT, UPDATE, DELETE ON schema_version, cluster_identity, cluster_policy FROM relay_capped")
                    conn.execute("REVOKE UPDATE, DELETE ON audit FROM relay_capped")
                url = "postgresql://relay_capped:" + password + "@" + dsn.split("@", 1)[1]
                first = Database(url, env, serverless=True)
                second = Database(url, env, serverless=True)
                try:
                    with first.transaction() as conn:
                        role = conn.execute("SELECT current_user AS name").fetchone()
                        self.assertEqual(role["name"], "relay_capped")
                        with self.assertRaisesRegex(ClusterError, "database_unavailable"):
                            second.probe()
                    self.assertTrue(second.probe()["tls"])
                    queue = Queue(first)
                    queue.register_project("bounded", daily_tokens=10)
                    queue.enroll("mac", ["bounded"], ["fixture"], max_tokens=10)
                    job = queue.enqueue("bounded", "one", "fixture", {"value": 23}, max_tokens=6)
                    queue.enqueue("bounded", "two", "fixture", {"value": 42}, max_tokens=6)
                    hardware = {"cpu_cores": 1, "ram_mib": 1024, "vram_mib": 0, "os": "test", "arch": "test"}
                    queue.heartbeat("mac", hardware, [], "a" * 40)
                    lease = queue.claim("mac")
                    self.assertEqual(lease["id"], job["id"])
                    queue.finish("mac", lease["id"], lease["lease_token"], True, {"value": 23})
                    self.assertIsNone(Queue(second).claim("mac"))
                    with owner.transaction() as conn:
                        sessions = conn.execute("SELECT count(*) AS total FROM pg_stat_activity WHERE usename='relay_capped'").fetchone()
                    self.assertEqual(sessions["total"], 0)
                finally:
                    first.close()
                    second.close()
