"""Continuous research through real queue/storage and a synthetic contestant."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import secrets
import unittest

from fastapi.testclient import TestClient

from backend.control_plane import create_control_plane
from lab.dynamic.cohort import canonical, digest
from relay_cluster.db import ClusterError, Database
from relay_cluster.learning import Learning
from relay_cluster.learning_protocol import DEFAULT, STEPS, TOKENS, batch, new_plan, stages, variant
from relay_cluster.queue import Queue
from scripts.cluster_test_database import temporary_database
from tests.test_cluster_postgres import DSN


REVISION = "a" * 40
ENV = {"RELAY_CLUSTER_LOCAL_DEV": "1", "RELAY_CLUSTER_DAILY_TOKENS": "8000000"}
MODEL = {"provider": "local", "name": "fixture-model", "digest": "sha256:" + "b" * 64, "context_tokens": 8192}
HOST = {"cpu_cores": 8, "ram_mib": 16384, "vram_mib": 0, "arch": "arm64", "os": "test",
        "learning": {"profile": "balanced", "ready": True, "reason": None, "max_tokens": 12000, "max_seconds": 60}}


class LearningProtocolTests(unittest.TestCase):
    def test_preregistered_groups_are_disjoint_and_batch_has_public_fields_only(self):
        experiment = {"id": "1" * 32, "plan": new_plan(), "baseline": DEFAULT, "candidate": variant("model")}
        groups = [set(digest(case.public.inputs) for case in stages(experiment["plan"], name))
                  for name in ("development", "fresh", "regressions")]
        self.assertEqual([len(group) for group in groups], [30, 30, 6])
        self.assertEqual(len(set.union(*groups)), 66)
        self.assertEqual(len(STEPS), 132)
        first, oracle = batch(experiment, 0)
        self.assertEqual(set(first["cases"][0]), {"id", "prompt", "inputs", "language", "lane"})
        self.assertEqual(first["cohort_digest"], digest(first["cases"]))
        self.assertNotIn(canonical(oracle[0].expected), canonical(first))
        experiment["plan"]["commitments"]["development"] = "0" * 64
        with self.assertRaisesRegex(ClusterError, "conflict"):
            batch(experiment, 0)


@unittest.skipUnless(DSN, "requires disposable PostgreSQL from scripts.cluster_test_database")
class LearningPostgresTests(unittest.TestCase):
    def setUp(self):
        self.url, _ = self.enterContext(temporary_database())
        self.db = Database(self.url, ENV)
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.queue = Queue(self.db)
        self.learning = Learning(self.db)
        self.queue.register_project("lab", daily_tokens=8_000_000)
        self.tokens = {}

    def enroll(self, name, *, model=MODEL, host=HOST):
        self.tokens[name] = self.queue.enroll(name, ["lab"], ["learning", "fixture"], max_tokens=TOKENS)["token"]
        self.queue.heartbeat(name, host, [model] if model else [], REVISION)

    def claim(self, worker):
        self.queue.heartbeat(worker, HOST, [MODEL], REVISION)
        return self.queue.claim(worker) or self.queue.claim(worker)

    def result(self, job, *, wrong=False):
        with self.db.transaction() as conn:
            experiment = conn.execute("""SELECT e.*,b.step FROM learning_batches b
                JOIN learning_experiments e ON e.id=b.experiment WHERE b.task=%s""", (job["id"],)).fetchone()
        _, cases = batch(experiment, experiment["step"])
        mode = "model" if job["payload"]["strategy"]["mode"] == "model" else "dynamic"
        answer = canonical(cases[0].expected)
        return {"protocol": 1, "experiment_id": experiment["id"], "cohort_digest": job["payload"]["cohort_digest"],
                "model_digest": MODEL["digest"], "cases": [{"id": cases[0].public.id, "status": "answered",
                    "answer": "{}" if wrong else answer, "mode": mode, "tokens": 340, "elapsed_ms": 18, "calls": 1}]}

    def finish(self, worker, job, result):
        return self.queue.finish(worker, job["id"], job["lease_token"], True, result)

    def test_real_queue_http_pause_provenance_restore_and_automatic_research_champion(self):
        self.enroll("node-a")
        self.enroll("node-b")
        self.assertIsNone(self.claim("node-a"))
        key = secrets.token_urlsafe(32)
        app = create_control_plane({**ENV, "RELAY_CONTROL_ADMIN_TOKEN": key, "DATABASE_URL": self.url})
        admin = {"Authorization": "Bearer " + key}
        worker = {"Authorization": "Bearer " + self.tokens["node-a"], "X-Relay-Worker": "node-a"}
        route = "/api/cluster/projects/lab/learning"
        with TestClient(app, base_url="https://relay.test") as client:
            self.assertEqual(client.get(route, headers=admin).json()["status"], "paused")
            self.assertEqual(client.patch(route, headers=worker, json={"enabled": True, "generation": 0}).status_code, 401)
            self.assertEqual(client.patch(route, headers=admin, json={"enabled": True, "auto_promote": True,
                                                                      "generation": 0}).status_code, 200)
            self.assertEqual(client.patch(route, headers=admin, json={"enabled": False, "generation": 0}).status_code, 409)
            # An authorized idle poll, with no user submissions, creates the first task.
            endpoint = "/api/cluster/worker/claim"
            self.assertIsNone(client.post(endpoint, headers=worker, json={}).json()["task"])
            self.assertEqual(client.patch(route, headers=admin, json={"enabled": False, "generation": 1}).status_code, 200)
            self.assertIsNone(client.post(endpoint, headers=worker, json={}).json()["task"])
            self.assertEqual(client.patch(route, headers=admin, json={"enabled": True, "generation": 2}).status_code, 200)
            job = client.post(endpoint, headers=worker, json={}).json()["task"]
            valid = self.result(job, wrong=True)
            finish = "/api/cluster/worker/finish"
            body = {"task_id": job["id"], "lease_token": job["lease_token"], "success": True}
            for forged in ({**valid, "model_digest": "sha256:" + "f" * 64}, {**valid, "grade": "passed"},
                           {**valid, "cases": [{**valid["cases"][0], "tokens": TOKENS + 1}]}):
                response = client.post(finish, headers=worker, json={**body, "result": forged})
                self.assertEqual(response.status_code, 422)
            for _ in range(2):
                self.assertEqual(client.post(finish, headers=worker, json={**body, "result": valid}).status_code, 200)
            stored = self.queue.task("lab", job["id"])["result"]
            self.assertNotIn("answer", stored["scores"][0])
            self.assertFalse(stored["scores"][0]["passed"])
            self.assertNotIn("commitments", client.get(route, headers=admin).text)

        # Recreate coordinator and database pool. The second worker takes the whole fresh cohort.
        with ExitStack() as stack:
            db = Database(self.url, ENV)
            stack.callback(db.close)
            self.queue = Queue(db)
            self.learning = Learning(db)
            for index, (stage, arm, _) in enumerate(STEPS[1:], 1):
                selected = "node-b" if stage == "fresh" else "node-a"
                job = self.claim(selected)
                self.assertIsNotNone(job, (index, stage, selected))
                self.finish(selected, job, self.result(job, wrong=arm == "baseline" and stage != "regressions"))
            self.assertIsNone(self.queue.claim("node-a"))
            snapshot = self.learning.view("lab")
            self.assertEqual(snapshot["experiments"][0]["state"], "promoted")
            self.assertEqual(snapshot["champion"]["experiment_id"], snapshot["experiments"][0]["id"])
            self.assertEqual(snapshot["policy"]["generation"], 4)
            fresh = snapshot["experiments"][0]["metrics"]["fresh"]
            self.assertEqual((fresh["baseline_passed"], fresh["candidate_passed"], fresh["paired"]), (0, 30, 30))
            self.assertIsNone(self.queue.claim("node-b"))
            next_experiment = self.learning.view("lab")["experiments"][0]
            self.assertEqual(next_experiment["baseline"], snapshot["champion"]["variant"])
            self.assertEqual(next_experiment["area"], "reasoning_planning")
            rolled = self.learning.rollback("lab", 4)
            self.assertIsNone(rolled["champion"])
            self.assertEqual([item["state"] for item in rolled["experiments"]], ["failed", "rolled_back"])

    def test_foreground_concurrency_expiry_denied_source_and_early_regression_veto(self):
        self.enroll("node-a")
        self.enroll("node-b", model=None)
        self.learning.configure("lab", 0, True, True)
        self.assertIsNone(self.queue.claim("node-b"))
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            self.queue.enqueue("lab", "manual-learning", "learning", {})
        self.queue.claim("node-a")
        self.queue.enqueue("lab", "interactive", "fixture", {"value": 3})
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(self.queue.claim, ("node-a", "node-a")))
        active = [job for job in jobs if job]
        self.assertEqual([job["kind"] for job in active], ["fixture"])
        self.finish("node-a", active[0], {"value": 3})
        stale = self.claim("node-a")
        self.assertEqual(stale["kind"], "learning")
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET lease_until=clock_timestamp()-interval '1 sec' WHERE id=%s", (stale["id"],))
        self.assertIsNone(self.queue.claim("node-a"))
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish("node-a", stale, self.result(stale))
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET available_at=clock_timestamp() WHERE id=%s", (stale["id"],))
        retried = self.claim("node-a")
        self.assertEqual((retried["id"], retried["attempt"]), (stale["id"], 2))
        self.assertNotEqual(retried["lease_token"], stale["lease_token"])
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish("node-b", retried, self.result(retried))
        self.finish("node-a", retried, self.result(retried))
        challenger = self.claim("node-a")
        self.finish("node-a", challenger, self.result(challenger, wrong=True))
        self.assertIsNone(self.queue.claim("node-a"))
        failed = self.learning.view("lab")["experiments"][0]
        self.assertEqual((failed["state"], failed["reason"]), ("rejected", "regression"))
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.learning.promote("lab", 1, failed["id"])

    def test_budget_and_pressure_prevent_admission_and_retire_fences_pending_batch(self):
        unready = {**HOST, "learning": {**HOST["learning"], "ready": False, "reason": "thermal_pressure"}}
        self.enroll("node-a", host=unready)
        self.learning.configure("lab", 0, True, None)
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertFalse(self.learning.view("lab")["experiments"])
        with self.db.transaction() as conn:
            conn.execute("UPDATE projects SET daily_tokens=%s WHERE id='lab'", (TOKENS * 4 - 1,))
        self.assertIsNone(self.claim("node-a"))
        self.assertFalse(self.learning.view("lab")["experiments"])
        with self.db.transaction() as conn:
            conn.execute("UPDATE projects SET daily_tokens=%s WHERE id='lab'", (TOKENS * 4,))
        job = self.claim("node-a")
        result = self.result(job)
        snapshot = self.learning.view("lab")
        self.assertEqual(snapshot["budget"]["project"], {"limit": TOKENS, "reserved": TOKENS})
        experiment = snapshot["experiments"][0]
        self.learning.retire("lab", 1, experiment["id"])
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish("node-a", job, result)
        self.assertIsNone(self.claim("node-a"))
        self.assertEqual(self.learning.view("lab")["experiments"][0]["reason"], "operator_retired")

    def test_cold_model_metadata_is_learning_only_and_an_unfit_pin_is_skipped(self):
        self.enroll("node-a")
        self.learning.configure("lab", 0, True, None)
        small = {**MODEL, "context_tokens": None, "learning_context_tokens": 32768}
        large = {**MODEL, "name": "a-oversized", "context_tokens": 8192, "learning_context_tokens": None}
        self.queue.heartbeat("node-a", HOST, [large, small], REVISION)
        self.assertIsNone(self.queue.claim("node-a"))
        job = self.queue.claim("node-a")
        self.assertEqual((job["kind"], job["model"]["name"]), ("learning", small["name"]))

    def test_single_worker_qualification_keeps_review_even_with_auto_promotion_enabled(self):
        self.enroll("node-a")
        self.learning.configure("lab", 0, True, True)
        for stage, arm, _ in STEPS:
            job = self.claim("node-a")
            self.assertIsNotNone(job)
            self.finish("node-a", job, self.result(job, wrong=arm == "baseline" and stage != "regressions"))
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertIsNone(self.queue.claim("node-a"))
        snapshot = self.learning.view("lab")
        self.assertIsNone(snapshot["champion"])
        experiment, = snapshot["experiments"]
        self.assertEqual(experiment["state"], "reviewable")
        champion = self.learning.promote("lab", 1, experiment["id"])["champion"]
        self.assertEqual(champion["experiment_id"], experiment["id"])
