from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from urllib.parse import urlsplit

from relay_cluster.backup import backup, restore, retention
from relay_cluster.contracts import workload
from relay_cluster.db import SCHEMA, ClusterError, Database, connection_options
from relay_cluster.queue import Queue


REV = "1" * 40


class ClusterConfigTests(unittest.TestCase):
    def test_provider_identity_and_url_policy(self):
        options = connection_options("postgresql://sample@pg.example.org/shared?sslmode=require", {})
        self.assertEqual(options["sslmode"], "verify-full")
        self.assertEqual(options["ssl_min_protocol_version"], "TLSv1.2")
        offline = connection_options("postgres://test@127.0.0.1/db", {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        self.assertEqual(offline["sslmode"], "disable")
        for dsn in ("postgres://test@pg.example.org/db?sslmode=disable",
                    "postgres://test@pg.example.org/db?host=127.0.0.1",
                    "postgres://test@pg.example.org/db?options=modified",
                    "postgres://test@pg.example.org,127.0.0.1/db",
                    "postgres://test@pg.example.org/db#fragment"):
            with self.subTest(dsn=dsn), self.assertRaisesRegex(ClusterError, "invalid_configuration"):
                connection_options(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        self.assertIsNone(Database.from_env({"DATABASE_URL": "unused"}))

    def test_render_private_requires_matching_profile_and_uses_tls(self):
        dsn = "postgresql://sample@dpg-synthetic-a/workbench"
        env = {"RELAY_CLUSTER_DB_TRANSPORT": "render-private",
               "RELAY_CLUSTER_EXPECTED_DB_HOST": "dpg-synthetic-a", "RELAY_CLUSTER_EXPECTED_DB_NAME": "workbench"}
        self.assertEqual(connection_options(dsn, env)["sslmode"], "require")
        self.assertEqual(connection_options(dsn, {})["sslmode"], "verify-full")
        for url in (dsn + "?sslmode=disable", dsn.replace("workbench", "another"),
                    dsn.replace("dpg-synthetic-a", "dpg-synthetic-a.example.org")):
            with self.assertRaisesRegex(ClusterError, "invalid_configuration"):
                connection_options(url, env)

    def test_request_never_grants_external_spend_or_side_effects(self):
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            workload("send", {"message": "unsafe action"}, {})
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            workload("prompt", {"prompt": "Question", "tools": ["write"]}, {})
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            workload("evaluation", {"profile": "quick", "family_ids": [1], "seed": "seed", "holdout": True}, {})


def disposable_dsn(variable, names):
    value = os.environ.get(variable)
    if value:
        address = urlsplit(value)
        if address.hostname in {"127.0.0.1", "::1"} and address.path.removeprefix("/") in names:
            return value
    return None


DSN = disposable_dsn("RELAY_CLUSTER_TEST_DSN", {"relay_cluster_test"})
TARGET = disposable_dsn("RELAY_CLUSTER_RESTORE_TEST_DSN", {"relay_cluster_restore_test"})
ENV = {"RELAY_CLUSTER_LOCAL_DEV": "1", "RELAY_CLUSTER_POOL_SIZE": "2",
       "RELAY_CLUSTER_PG_BIN": os.environ.get("RELAY_TEST_PG_BIN", "")}


@unittest.skipUnless(DSN, "requires disposable PostgreSQL from scripts.cluster_test_database")
class QueuePostgresTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(DSN, ENV)
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.queue = Queue(self.db)
        self.project = "proj-" + secrets.token_hex(5)
        self.queue.register_project(self.project)

    def worker(self, *, projects=None, kinds=("fixture",), gpu=0, models=None):
        worker = "node-" + secrets.token_hex(5)
        ticket = self.queue.enroll(worker, projects or [self.project], kinds)
        self.assertTrue(self.queue.authenticate(worker, ticket["token"]))
        self.assertFalse(self.queue.authenticate(worker, "x" * 43))
        hw = {"cpu_cores": 2, "ram_mib": 8192, "vram_mib": gpu, "os": "Linux", "arch": "arm64"}
        self.queue.heartbeat(worker, hw, models or [], REV)
        return worker

    def test_one_claim_under_concurrency_then_fenced_recovery(self):
        first, second = self.worker(), self.worker()
        task = self.queue.enqueue(self.project, "compile", "fixture", {"value": 70})
        barrier = Barrier(2)

        def claim(worker):
            barrier.wait(timeout=5)
            return worker, self.queue.claim(worker)

        with ThreadPoolExecutor(max_workers=2) as workers:
            competing = tuple(workers.map(claim, (first, second)))
        won = [(worker, lease) for worker, lease in competing if lease]
        self.assertEqual(len(won), 1)
        old_worker, old = won[0]
        new_worker = next(worker for worker, _ in competing if worker != old_worker)
        self.queue.checkpoint(old_worker, old["id"], old["lease_token"], {"phase": "started"})
        # Simulate loss of a worker after enqueue/lease without changing the worker clock.
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s", (old["id"],))
        self.assertIsNone(self.queue.claim(new_worker))  # waits for retry backoff
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET available_at=clock_timestamp() WHERE id=%s", (old["id"],))
        newer = self.queue.claim(new_worker)
        self.assertEqual(newer["checkpoint"], {"phase": "started"})
        self.assertEqual(newer["attempt"], 2)
        self.assertEqual(newer["id"], task["id"])
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.queue.finish(old_worker, old["id"], old["lease_token"], True, {"value": 70})
        for _ in range(2):
            self.assertEqual(self.queue.finish(new_worker, newer["id"], newer["lease_token"], True, {"value": 70}),
                             {"ok": True, "status": "succeeded"})

    def test_routing_and_cross_project_controls(self):
        powerful = {"provider": "local", "name": "coder:8b", "digest": "sha256:" + "f" * 64,
                    "context_tokens": 32000, "languages": ["he", "en"]}
        small = {"provider": "local", "name": "light:1b", "digest": "sha256:" + "d" * 64,
                 "context_tokens": 2000, "languages": ["en"]}
        light = self.worker(kinds=("prompt",), models=[small])
        strong = self.worker(kinds=("prompt",), models=[powerful], gpu=16384)
        for index in range(34):
            self.queue.enqueue(self.project, f"strong-{index}", "prompt", {"prompt": "Summarize this."},
                               {"min_vram_mib": 8192, "language": "he", "context_tokens": 8000})
        light_task = self.queue.enqueue(self.project, "portable", "prompt", {"prompt": "Portability?"},
                                        {"worker_id": light})
        light_lease = self.queue.claim(light)
        heavy_lease = self.queue.claim(strong)
        self.assertEqual(light_lease["id"], light_task["id"])
        self.assertEqual(light_lease["model"]["digest"], small["digest"])
        self.assertEqual(heavy_lease["model"]["digest"], powerful["digest"])
        other = self.project + "-other"
        self.queue.register_project(other)
        outside = self.worker(projects=[other], kinds=("prompt",), models=[powerful], gpu=16384)
        self.assertIsNone(self.queue.claim(outside))
        with self.assertRaisesRegex(ClusterError, "not_found"):
            self.queue.enqueue(other, "cross", "fixture", {"value": 7}, dependencies=[light_task["id"]])

    def test_dependencies_cancellation_and_checkpoint_after_pause(self):
        worker = self.worker()
        first = self.queue.enqueue(self.project, "wait-a", "fixture", {"value": 1})
        next_task = self.queue.enqueue(self.project, "wait-b", "fixture", {"value": 2}, dependencies=[first["id"]])
        self.assertEqual(self.queue.enqueue(self.project, "wait-a", "fixture", {"value": 1})["id"], first["id"])
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.queue.enqueue(self.project, "wait-a", "fixture", {"value": 3})
        lease = self.queue.claim(worker)
        self.assertEqual(lease["id"], first["id"])
        self.queue.set_worker(worker, False)
        self.assertIsNone(self.queue.claim(worker))
        self.queue.cancel(self.project, first["id"])
        self.queue.set_worker(worker, True)
        self.assertIsNone(self.queue.claim(worker))
        self.assertEqual(self.queue.task(self.project, next_task["id"])["error"], "dependency_failed")
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.queue.checkpoint(worker, first["id"], lease["lease_token"], {"phase": "too-late"})

    def test_workflow_claim_requires_local_support_and_fences_progress_and_output(self):
        model = {"provider": "local", "name": "coder:8b", "digest": "sha256:" + "f" * 64}
        general = self.worker(kinds=("prompt",), models=[model])
        absent = self.worker(kinds=("workflow",), models=[model])
        ready = self.worker(kinds=("workflow",), models=[model])
        self.queue.heartbeat(ready, {"cpu_cores": 2, "ram_mib": 8192, "vram_mib": 0,
                                    "os": "Linux", "arch": "arm64", "workflow_modes": ["multi_agent"]},
                             [model], REV)
        task = self.queue.enqueue(self.project, "native-orchestration", "workflow",
                                  {"mode": "multi_agent", "prompt": "Compare two synthetic orchard records."})
        self.assertIsNone(self.queue.claim(general))
        self.assertIsNone(self.queue.claim(absent))
        lease = self.queue.claim(ready)
        self.assertEqual((lease["id"], lease["model"]), (task["id"], model))
        args = (ready, lease["id"], lease["lease_token"])
        checkpoint = {"phase": "working", "mode": "multi_agent", "nodes": 3, "completed_nodes": 2}
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.checkpoint(*args, {**checkpoint, "text": "private intermediate state"})
        self.assertEqual(self.queue.checkpoint(*args, checkpoint), {"ok": True})
        result = {"answer": "Synthetic orchard summary", "usage": {"input_tokens": 8, "output_tokens": 7, "cost_usd": 0},
                  "model_digest": model["digest"], "estimated": False, "truncated": False,
                  "execution": {"requested_mode": "multi_agent", "mode": "multi_agent", "nodes": 3}}
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.finish(*args, True, {**result, "model_digest": "sha256:" + "d" * 64})
        self.assertEqual(self.queue.finish(*args, True, result), {"ok": True, "status": "succeeded"})

    def test_dynamic_workflow_reports_fenced_revision_and_outcomes(self):
        model = {"provider": "local", "name": "coder:8b", "digest": "sha256:" + "f" * 64}
        worker = self.worker(kinds=("workflow",), models=[model])
        hw = {"cpu_cores": 2, "ram_mib": 8192, "vram_mib": 0, "os": "Linux", "arch": "arm64",
              "workflow_modes": ["dynamic"]}
        self.queue.heartbeat(worker, hw, [model], REV)
        task = self.queue.enqueue(self.project, "adaptive-workflow", "workflow",
                                  {"mode": "dynamic", "prompt": "Compare and review two synthetic orchard records."})
        lease = self.queue.claim(worker)
        self.assertEqual(task["id"], lease["id"])
        args = (worker, task["id"], lease["lease_token"])
        first = {"phase": "working", "mode": "dynamic", "revision": 0, "nodes": 3, "completed_nodes": 1}
        revised = {**first, "revision": 1, "nodes": 4, "completed_nodes": 2}
        self.queue.checkpoint(*args, first)
        self.queue.checkpoint(*args, revised)
        self.assertEqual(self.queue.task(self.project, task["id"])["execution_progress"], {
            "mode": "dynamic", "revision": 1, "nodes": 4, "completed_nodes": 2,
        })
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.checkpoint(*args, first)
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.checkpoint(*args, {**revised, "revision": 2})
        self.queue.checkpoint(*args, {**revised, "phase": "finishing", "completed_nodes": 4})
        execution = {"requested_mode": "dynamic", "mode": "dynamic", "nodes": 4, "revision": 1,
                     "agents": 3, "failed_nodes": 1, "skipped_nodes": 0}
        result = {"answer": "Synthetic orchard summary", "usage": {"input_tokens": 8, "output_tokens": 7, "cost_usd": 0},
                  "model_digest": model["digest"], "estimated": False, "truncated": False, "execution": execution}
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.finish(*args, True, {**result, "execution": {**execution, "revision": 0}})
        self.assertEqual(self.queue.finish(*args, True, result), {"ok": True, "status": "succeeded"})

    def test_project_budget_is_atomic_with_separate_workers(self):
        project = self.project + "-quota"
        self.queue.register_project(project, daily_tokens=4)
        for key in ("first", "next"):
            self.queue.enqueue(project, key, "fixture", {"value": 5}, max_tokens=4)
        slots = [self.worker(projects=[project]), self.worker(projects=[project])]
        with ThreadPoolExecutor(max_workers=2) as workers:
            claims = tuple(workers.map(self.queue.claim, slots))
        self.assertEqual(sum(lease is not None for lease in claims), 1)
        self.assertEqual(next(row["reserved_tokens"] for row in self.queue.status()["budgets"] if row["scope"] == project), 4)

    def test_policy_and_token_rotation_require_paused_worker(self):
        other = self.project + "-policy"
        self.queue.register_project(other)
        worker = "policy-" + secrets.token_hex(5)
        original = self.queue.enroll(worker, [self.project], ["fixture"])["token"]
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.queue.rotate_worker(worker)
        self.queue.set_worker(worker, False)
        self.queue.configure_worker(worker, [other], ["fixture"], 2, 7000)
        token = self.queue.rotate_worker(worker)["token"]
        self.assertTrue(self.queue.authenticate(worker, token))
        self.assertFalse(self.queue.authenticate(worker, original))
        self.assertIsNone(self.queue.claim(worker))
        self.queue.set_worker(worker, True)
        self.queue.heartbeat(worker, {"cpu_cores": 2, "ram_mib": 4000, "vram_mib": 0,
                                      "os": "Linux", "arch": "arm64"}, [], REV)
        self.queue.enqueue(self.project, "foreign", "fixture", {"value": 3})
        allowed = self.queue.enqueue(other, "allowed", "fixture", {"value": 4})
        self.assertEqual(self.queue.claim(worker)["id"], allowed["id"])

    def test_reviewed_evidence_produces_hypotheses_not_verified_knowledge(self):
        from relay_cluster.improvement import investigate
        from relay_cluster.shared import MEASURED, SharedStore
        from relay_cluster.transfer import project_dynamic_receipt
        from tests.test_cluster_shared import specimen

        shared = SharedStore(self.db)
        for evidence in ("evaluator_controls", MEASURED):
            run = secrets.token_hex(16)
            receipt = project_dynamic_receipt(specimen(run=run, evidence=evidence))
            shared.put_feedback(self.project, receipt, "admin")
            result = investigate(shared, self.project, run, "admin")
            self.assertEqual(result["eligible"], evidence == MEASURED)
            if evidence == MEASURED:
                self.assertTrue(result["proposals"])
                self.assertEqual(result, investigate(shared, self.project, run, "admin"))
        self.assertTrue(all(row["body"]["verification"] == "unverified" for row in shared.knowledge(self.project)))
        self.assertEqual(shared.lookup(self.project, "prompt routing resource"), [])

    def test_strategy_arm_lease_requires_pinned_model_revision_and_worker_capability(self):
        from relay_cluster.shared import SharedStore
        from tests.test_cluster_shared import strategy_spec, strategy_specimen

        candidate = strategy_specimen("dynamic")
        model = {"provider": "local", "name": candidate["model"], "digest": candidate["model_digest"]}
        unaware = self.worker(kinds=("evaluation",), models=[model])
        evaluator = self.worker(kinds=("evaluation",), models=[model])
        payload = {"profile": "quick", "family_ids": [1, 7], "seed": "synthetic", "strategy": strategy_spec("dynamic")}
        requirements = {"model_name": model["name"], "model_digest": model["digest"], "revision": REV}
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.enqueue(self.project, "no-pin", "evaluation", payload)
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.enqueue(self.project, "no-tools", "evaluation", {
                **payload, "strategy": {**payload["strategy"], "settings": {"tools": ["terminal"]}},
            }, requirements)
        queued = self.queue.enqueue(self.project, "strategy-arm", "evaluation", payload, requirements, max_tokens=12_000)
        self.assertIsNone(self.queue.claim(unaware))
        self.assertEqual(self.queue.task(self.project, queued["id"])["waiting_reason"], "no_eligible_worker")
        hardware = {"cpu_cores": 2, "ram_mib": 8192, "vram_mib": 0,
                    "os": "Linux", "arch": "arm64", "strategy_evaluation": True}
        self.queue.heartbeat(evaluator, hardware, [model], REV)
        lease = self.queue.claim(evaluator)
        self.assertEqual(lease["payload"], payload)
        self.assertEqual(lease["model"], model)
        receipt = {**candidate, "node": evaluator, "revision": REV}
        args = (evaluator, lease["id"], lease["lease_token"], True)
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.finish(*args, {**receipt, "mode": "direct", "strategy": strategy_spec("direct")})
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.finish(*args, {**receipt, "budget": {**receipt["budget"], "tokens": 12_001}})
        self.assertEqual(self.queue.finish(*args, receipt), {"ok": True, "status": "succeeded"})
        shared = SharedStore(self.db)
        self.assertEqual(shared.evaluations(self.project), [])
        self.assertEqual(shared.put_feedback(self.project, receipt, "admin")["body"]["strategy"], payload["strategy"])

    def test_evaluation_replay_preserves_public_queue_and_explicit_scope(self):
        worker = self.worker(kinds=("evaluation",))
        queue = {"profile": "quick", "family_ids": [1, 3], "seed": "portable"}
        earlier = self.queue.enqueue(self.project, "evaluation", "evaluation", queue, max_tokens=1000, timeout_seconds=30)
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.queue.replay_evaluation(self.project, earlier["id"], "second")
        self.queue.cancel(self.project, earlier["id"])
        replay = self.queue.replay_evaluation(self.project, earlier["id"], "second", revision=REV, worker_id=worker)
        leased = self.queue.claim(worker)
        self.assertEqual(leased["id"], replay["id"])
        self.assertEqual(leased["payload"], queue)
        self.assertEqual(leased["max_tokens"], 1000)
        self.assertEqual(leased["timeout_seconds"], 30)

    def test_retention_excludes_dependencies_and_preview_leaves_state(self):
        worker = self.worker()
        task = self.queue.enqueue(self.project, "old", "fixture", {"value": 2})
        lease = self.queue.claim(worker)
        self.queue.finish(worker, lease["id"], lease["lease_token"], True, {"value": 2})
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET updated_at=clock_timestamp()-interval '40 days' WHERE id=%s", (task["id"],))
        self.assertGreaterEqual(retention(self.db)["fixture_tasks"], 1)
        self.assertEqual(self.queue.task(self.project, task["id"])["status"], "succeeded")
        self.queue.enqueue(self.project, "dependent", "fixture", {"value": 3}, dependencies=[task["id"]])
        self.assertEqual(retention(self.db)["fixture_tasks"], 0)


@unittest.skipUnless(DSN, "requires disposable PostgreSQL from scripts.cluster_test_database")
class ClusterUpgradeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("openssl"), "requires openssl for disposable server certificate")
    def test_external_tls_rejects_valid_certificate_for_wrong_hostname(self):
        from scripts.cluster_test_database import temporary_database

        with TemporaryDirectory(prefix="relay-tls-") as folder:
            home = Path(folder)
            cfg, cert, key = (home / name for name in ("req.cnf", "test.crt", "test.key"))
            cfg.write_text("[req]\ndistinguished_name=dn\nx509_extensions=extensions\n"
                           "[dn]\nCN=localhost\n[extensions]\nsubjectAltName=DNS:localhost\n")
            subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048",
                            "-days", "1", "-subj", "/CN=localhost", "-config", str(cfg),
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=10)
            key.chmod(0o600)
            with temporary_database(tls=(cert, key)) as (url, _):
                options = {"RELAY_CLUSTER_CA_FILE": str(cert)}
                wrong = Database(url, options)
                right = Database(url.replace("@127.0.0.1:", "@localhost:"), options)
                try:
                    with self.assertRaisesRegex(ClusterError, "database_unavailable"):
                        with wrong.transaction():
                            self.fail("The connection accepted the wrong certificate name")
                    self.assertEqual(right.probe(), {"connected": True, "tls": True, "tls_mode": "verify-full",
                                                    "schema": None, "cluster_id": None})
                    right.migrate()
                    self.assertTrue(right.ready()["ready"])
                    self.assertEqual(right.probe()["schema"], SCHEMA)
                finally:
                    wrong.close()
                    right.close()

    def test_v1_upgrade_preserves_tasks_and_pins_database_identity(self):
        from relay_cluster.db import SCHEMA_PATH
        from relay_cluster.membership import Membership
        from relay_cluster.shared import SHARED_SCHEMA
        from scripts.cluster_test_database import temporary_database

        with temporary_database() as (url, _):
            db = Database(url, ENV)
            self.addCleanup(db.close)
            with db.transaction() as conn:
                conn.execute(SCHEMA_PATH.read_text())
                conn.execute(SHARED_SCHEMA)
                conn.execute("INSERT INTO schema_version(version) VALUES (1)")
                conn.execute("INSERT INTO cluster_policy(daily_tokens) VALUES (5000)")
            queue = Queue(db)
            queue.register_project("original")
            old = queue.enqueue("original", "old-item", "fixture", {"value": 1})
            self.assertEqual(db.migrate(), {"schema": SCHEMA, "applied": True})
            identity = Membership(db).identity()
            self.assertEqual(db.migrate(), {"schema": SCHEMA, "applied": False})
            self.assertEqual(Membership(db).identity(), identity)
            self.assertEqual(queue.task("original", old["id"])["status"], "queued")
            self.assertEqual(db.ready()["schema"], SCHEMA)
            db.close()

    def test_v2_upgrade_preserves_member_task_ownership(self):
        from relay_cluster.db import SCHEMA_PATH
        from relay_cluster.membership import Membership
        from relay_cluster.shared import SHARED_SCHEMA
        from scripts.cluster_test_database import temporary_database

        with temporary_database() as (url, _):
            db = Database(url, ENV)
            try:
                with db.transaction() as conn:
                    conn.execute(SCHEMA_PATH.read_text())
                    conn.execute(SHARED_SCHEMA)
                    conn.execute(SCHEMA_PATH.with_name("v2.sql").read_text())
                    conn.execute("INSERT INTO schema_version(version) VALUES (1),(2)")
                    conn.execute("INSERT INTO cluster_policy(daily_tokens) VALUES (5000)")
                queue, members = Queue(db), Membership(db)
                queue.register_project("legacy")
                invite = members.issue("legacy-user", "legacy-worker", ["legacy"], ["submit"], ["evaluation"])
                pin = members.identity()["cluster_id"]
                key = secrets.token_urlsafe(32)
                members.exchange(invite["code"], pin, key, secrets.token_urlsafe(32))
                task = queue.enqueue("legacy", "old-task", "evaluation", {"profile": "quick", "family_ids": [1], "seed": "old"})
                with db.transaction() as conn:
                    conn.execute("INSERT INTO cluster_member_tasks(task_id,member_id) VALUES (%s,'legacy-user')", (task["id"],))
                self.assertEqual(db.migrate(), {"schema": SCHEMA, "applied": True})
                with members.access("legacy-user", key, pin, project="legacy", permission="submit") as (authorized, _):
                    self.assertTrue(members.task(authorized, "legacy", "legacy-user", task["id"])["owned"])
                    self.assertEqual(members.cancel(authorized, "legacy-user", "legacy", task["id"])["status"], "cancelled")
            finally:
                db.close()


@unittest.skipUnless(DSN and TARGET and shutil.which("gpg"), "requires two disposable PostgreSQL databases and GnuPG")
class BackupPostgresTests(unittest.TestCase):
    def test_encrypted_restore_preserves_knowledge_and_fences_lease(self):
        from relay_cluster.control_identity import ControlIdentity
        from relay_cluster.shared import SharedStore
        from datetime import UTC, datetime

        source, target = Database(DSN, ENV), Database(TARGET, ENV)
        self.addCleanup(source.close)
        self.addCleanup(target.close)
        source.migrate()
        queue = Queue(source)
        project = "backup-" + secrets.token_hex(5)
        queue.register_project(project)
        worker = "backup-" + secrets.token_hex(5)
        queue.enroll(worker, [project], ["fixture"])
        queue.heartbeat(worker, {"cpu_cores": 2, "ram_mib": 1000, "vram_mib": 0, "os": "Linux", "arch": "arm64"}, [], REV)
        queue.enqueue(project, "reconciliation", "fixture", {"value": 42})
        lease = queue.claim(worker)
        from relay_cluster.membership import Membership

        shared_identity = Membership(source).identity()["cluster_id"]
        invitation = Membership(source).issue("restore-member-" + secrets.token_hex(4),
                                              "restore-node-" + secrets.token_hex(4),
                                              [project], ["submit"], ["fixture"], 1, 1000)
        member_key, worker_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        member = Membership(source).exchange(invitation["code"], shared_identity, member_key, worker_key)
        self.assertTrue(queue.authenticate(member["worker_id"], worker_key))
        web = ControlIdentity(source).issue("restore-user-" + secrets.token_hex(4), [project], ["submit"])
        with ControlIdentity(source).access(web["token"], project=project, permission="submit") as (db, identity):
            web_task = Membership(source).enqueue(
                db, identity["user_id"], project, browser=True, request_key="portable",
                kind="evaluation", payload={"profile": "quick", "family_ids": [1], "seed": "portable"},
            )
        item = {"kind": "observation", "verification": "unverified", "title": "Synthetic",
                "body": "PreserveThisKnowledgeValue", "scope": "portability",
                "provenance": {"source": "operator", "source_id": "backup-test", "digest": "a"*64,
                               "observed_at": datetime.now(UTC).isoformat(), "revision": REV}}
        SharedStore(source).put_knowledge(project, "portable", item, 0, "admin")
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "keys"
            home.mkdir(mode=0o700)
            gpg = [shutil.which("gpg"), "--homedir", str(home), "--batch", "--pinentry-mode", "loopback",
                   "--passphrase", ""]
            subprocess.run([*gpg, "--quick-generate-key", "Relay synthetic backup", "future-default", "default", "1d"],
                           capture_output=True, check=True, timeout=30)
            listing = subprocess.check_output([*gpg, "--with-colons", "--list-keys"], text=True, timeout=10)
            fingerprint = next(row.split(":")[9] for row in listing.splitlines() if row.startswith("fpr:"))
            path = Path(temporary) / "relay-backup.gpg"
            details = backup(source, DSN, ENV, path, recipient=fingerprint, signer=fingerprint, gpg_home=home)
            self.assertEqual(details["bytes"], path.stat().st_size)
            self.assertNotIn(b"PreserveThisKnowledgeValue", path.read_bytes())
            with self.assertRaisesRegex(ClusterError, "backup_signature_invalid"):
                restore(target, TARGET, ENV, path, signer="f"*40, gpg_home=home)
            self.assertEqual(restore(target, TARGET, ENV, path, signer=fingerprint, gpg_home=home),
                             {"validated": True, "restored": False})
            self.assertTrue(restore(target, TARGET, ENV, path, signer=fingerprint, gpg_home=home, apply=True)["restored"])
            with self.assertRaisesRegex(ClusterError, "restore_target_not_empty"):
                restore(target, TARGET, ENV, path, signer=fingerprint, gpg_home=home, apply=True)
        retained = SharedStore(target).knowledge(project)
        self.assertEqual(retained[0]["body"]["body"], item["body"])
        self.assertEqual(Queue(target).task(project, lease["id"])["error"], "restore_uncertain")
        self.assertIsNone(Queue(target).claim(worker))
        self.assertEqual(Membership(target).identity()["cluster_id"], shared_identity)
        self.assertFalse(Queue(target).authenticate(member["worker_id"], worker_key))
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            with Membership(target).access(member["member_id"], member_key, shared_identity):
                self.fail("Restored credential was still authorized")
        users = ControlIdentity(target)
        with self.assertRaisesRegex(ClusterError, "invalid_credential"):
            users.authenticate(web["token"])
        restored_user = next(user for user in users.users() if user["id"] == web["id"])
        self.assertFalse(restored_user["credential_ready"])
        rotated = users.rotate(web["id"])
        with users.access(rotated["token"], project=project, permission="submit") as (db, identity):
            self.assertTrue(Membership(target).task(db, project, identity["user_id"], web_task["id"], browser=True)["owned"])
