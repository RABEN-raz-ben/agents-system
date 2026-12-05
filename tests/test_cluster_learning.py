"""Continuous research through real queue/storage and a synthetic contestant."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import secrets
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.control_plane import create_control_plane
from lab.dynamic.cohort import canonical, digest
from relay_cluster.contracts import as_json
from relay_cluster.db import ClusterError, Database
from relay_cluster.learning import Learning
from relay_cluster.local_learning import LocalLearning
from relay_cluster.learning_protocol import (
    DEFAULT, STEPS, TOKENS, adaptive_proposals, baseline_for_profile, batch, new_plan, stages, variant,
)
from relay_cluster.queue import Queue
from scripts.cluster_test_database import temporary_database
from scripts.local_learning import PROJECT, WORKER, prepare_coordinator
from tests.test_cluster_postgres import DSN


LOCAL_TEST_ENV = {
    "RELAY_LOCAL_LEARNING_PROJECT": "lab",
    "RELAY_LOCAL_LEARNING_WORKER": "node-a",
    "RELAY_LOCAL_LEARNING_MODEL": "fixture-model",
    "RELAY_LOCAL_LEARNING_DAILY_TOKENS": "36000",
    "RELAY_LOCAL_LEARNING_REST_SECONDS": "6",
}

REVISION = "a" * 40
ENV = {"RELAY_CLUSTER_LOCAL_DEV": "1", "RELAY_CLUSTER_DAILY_TOKENS": "8000000"}
MODEL = {"provider": "local", "name": "fixture-model", "digest": "sha256:" + "b" * 64, "context_tokens": 8192}
HOST = {"cpu_cores": 8, "ram_mib": 16384, "vram_mib": 0, "arch": "arm64", "os": "test",
        "learning": {"profile": "balanced", "ready": True, "reason": None, "max_tokens": 12000, "max_seconds": 60}}


class LearningProtocolTests(unittest.TestCase):
    def test_local_learning_allowance_needs_loopback_and_exact_scope(self):
        self.assertIsNone(LocalLearning.from_env({}, loopback=True))
        for env, loopback in ((LOCAL_TEST_ENV, False), ({**LOCAL_TEST_ENV, "VERCEL": "1"}, True),
                              ({"RELAY_LOCAL_LEARNING_PROJECT": "lab"}, True),
                              ({**LOCAL_TEST_ENV, "RELAY_LOCAL_LEARNING_REST_SECONDS": "0"}, True)):
            with self.assertRaisesRegex(ClusterError, "invalid_configuration"):
                LocalLearning.from_env(env, loopback=loopback)
        local = LocalLearning.from_env(LOCAL_TEST_ENV, loopback=True)
        self.assertTrue(local.permits("lab", {"worker": None}, "node-a", "fixture-model"))
        for values in (("another", {"worker": None}, "node-a", "fixture-model"),
                       ("lab", None, "node-a", "fixture-model"),
                       ("lab", {"worker": None}, "node-b", "fixture-model"),
                       ("lab", {"worker": None}, "node-a", "different-model")):
            self.assertFalse(local.permits(*values))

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

    def test_local_launcher_preserves_enrollment_and_rejects_a_different_key(self):
        env = {**ENV, "RELAY_CLUSTER_ENABLED": "1", "DATABASE_URL": self.url}
        token = secrets.token_urlsafe(32)
        prepare_coordinator(env, token)
        prepare_coordinator(env, token)
        queue = Queue(self.db)
        self.assertTrue(queue.authenticate(WORKER, token))
        with self.db.transaction() as connection:
            self.assertEqual(connection.execute("SELECT kinds FROM workers WHERE id=%s", (WORKER,)).fetchone(),
                             {"kinds": ["learning"]})
            self.assertEqual(connection.execute("SELECT project FROM memberships WHERE worker_id=%s",
                                                (WORKER,)).fetchall(), [{"project": PROJECT}])
        with self.assertRaisesRegex(RuntimeError, "does not match"):
            prepare_coordinator(env, secrets.token_urlsafe(32))
        self.assertTrue(queue.authenticate(WORKER, token))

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

    def session_host(self, *, idle=True, profile="balanced", ready=True):
        learning = {**HOST["learning"], "session_protocol": 2, "idle_ready": idle, "requires_idle": True,
                    "idle_reason": None if idle else "user_active", "profile": profile, "ready": ready}
        return {**HOST, "learning": learning}

    def heartbeat(self, worker, *, idle=True, profile="balanced", ready=True):
        self.queue.heartbeat(worker, self.session_host(idle=idle, profile=profile, ready=ready), [{**MODEL, "learning_weight_mib": 4096}], REVISION)

    def test_session_admin_defaults_respect_worker_idle_veto_and_allow_partial_recovery(self):
        self.enroll("node-a")
        self.heartbeat("node-a", idle=False)
        key = secrets.token_urlsafe(32)
        app = create_control_plane({**ENV, "RELAY_CONTROL_ADMIN_TOKEN": key, "DATABASE_URL": self.url})
        admin = {"Authorization": "Bearer " + key}
        worker = {"Authorization": "Bearer " + self.tokens["node-a"], "X-Relay-Worker": "node-a"}
        route = "/api/cluster/projects/lab/learning"
        with TestClient(app, base_url="https://relay.test") as client:
            self.assertEqual(client.post(route + "/sessions", headers=worker, json={"generation": 0}).status_code, 401)
            response = client.post(route + "/sessions", headers=admin, json={"generation": 0})
            self.assertEqual(response.status_code, 200, response.text)
            current = response.json()["sessions"][0]
            session_id = current["id"]
            self.assertEqual((current["duration_seconds"], current["profile"], current["idle_only"], current["auto_resume"]),
                             (900, "balanced", False, True))
            self.assertEqual((current["state"], current["reason"], current["remaining_seconds"]), ("waiting", "user_active", 900))
            self.assertEqual(client.post(route + "/sessions", headers=admin, json={"generation": 1}).status_code, 409)
            self.assertIsNone(self.queue.claim("node-a"))
        self.heartbeat("node-a")
        self.assertIsNone(self.queue.claim("node-a"))
        job = self.queue.claim("node-a")
        self.assertIsNotNone(job)
        self.assertEqual((job["max_tokens"], job["timeout_seconds"]), (6000, 35))
        self.assertEqual(self.learning.view("lab")["sessions"][0]["state"], "running")
        paused = self.learning.session_action("lab", session_id, "pause")["sessions"][0]
        self.assertEqual((paused["state"], paused["draining"]), ("paused", True))
        self.assertEqual(self.queue.renew("node-a", job["id"], job["lease_token"])["learning_pause_reason"], "session_paused")
        self.finish("node-a", job, self.result(job))
        self.assertIsNone(self.queue.claim("node-a"))
        paused = self.learning.view("lab")["sessions"][0]
        self.assertEqual((paused["state"], paused["completed"], paused["reported_tokens"]), ("paused", 1, 340))
        self.assertGreater(paused["remaining_seconds"], 865)

        self.learning.session_action("lab", session_id, "resume")
        self.heartbeat("node-a", idle=False)
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertEqual(self.learning.view("lab")["sessions"][0]["reason"], "user_active")
        self.heartbeat("node-a")
        followup = self.queue.claim("node-a") or self.queue.claim("node-a")
        self.assertIsNotNone(followup)
        self.assertEqual(job["payload"]["experiment_id"], followup["payload"]["experiment_id"])
        stopped = self.learning.session_action("lab", session_id, "stop")["sessions"][0]
        self.assertEqual(stopped["state"], "stopped")
        self.finish("node-a", followup, self.result(followup))
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertIsNone(self.queue.claim("node-a"))
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.learning.session_action("lab", session_id, "resume")

        with ExitStack() as stack:
            db = Database(self.url, ENV)
            stack.callback(db.close)
            self.learning = Learning(db)
            self.queue = Queue(db)
            old = self.learning.view("lab")
            self.assertEqual(old["sessions"][0]["completed"], 2)
            self.assertEqual(old["experiments"][0]["metrics"]["exploratory"]["paired"], 1)
            self.learning.start_session("lab", old["policy"]["generation"], duration_seconds=900,
                                        profile="balanced", idle_only=False, auto_resume=True, worker="node-a")
            continued = self.queue.claim("node-a") or self.queue.claim("node-a")
            self.assertEqual(continued["payload"]["experiment_id"], job["payload"]["experiment_id"])
            self.assertNotIn(continued["id"], {job["id"], followup["id"]})

    def test_session_budget_fences_concurrent_claim_retry_and_expiry(self):
        self.enroll("node-a")
        self.heartbeat("node-a")
        data = self.learning.start_session("lab", 0, duration_seconds=900, profile="balanced", idle_only=True,
                                           auto_resume=True, worker=None)
        session_id = data["sessions"][0]["id"]
        self.queue.claim("node-a")
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_sessions SET charged_ms=865000 WHERE id=%s", (session_id,))
        with ThreadPoolExecutor(max_workers=2) as pool:
            leases = [job for job in pool.map(self.queue.claim, ("node-a", "node-a")) if job]
        self.assertEqual(len(leases), 1)
        job = leases[0]
        self.assertEqual(self.learning.view("lab")["sessions"][0]["remaining_seconds"], 0)
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s", (job["id"],))
        valid = self.result(job)
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish("node-a", job, valid)
        self.assertIsNone(self.queue.claim("node-a"))
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET available_at=clock_timestamp()-interval '1 second' WHERE id=%s", (job["id"],))
        # The former HTTP owner could still be draining until its original deadline.
        self.assertIsNone(self.queue.claim("node-a"))
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_session_attempts SET deadline=clock_timestamp()-interval '1 second' WHERE task=%s", (job["id"],))
        self.assertIsNone(self.queue.claim("node-a"))
        used = self.learning.view("lab")["sessions"][0]
        self.assertEqual((used["state"], used["active_seconds"], used["attempts"], used["unknown_tokens"]),
                         ("complete", 900, 1, 1))
        next_session = self.learning.start_session("lab", 1, duration_seconds=900, profile="balanced", idle_only=True,
                                                   auto_resume=True, worker=None)["sessions"][0]
        retry = self.queue.claim("node-a")
        self.assertEqual((retry["id"], retry["attempt"]), (job["id"], 2))
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish("node-a", job, valid)
        for _ in range(2):
            self.finish("node-a", retry, self.result(retry))
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_sessions SET expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
                         (next_session["id"],))
        self.assertIsNone(self.queue.claim("node-a"))
        expired = self.learning.view("lab")["sessions"][0]
        self.assertEqual((expired["state"], expired["completed"], expired["attempts"]), ("expired", 1, 1))

    def test_eco_and_explicit_resume_after_environmental_pause(self):
        self.enroll("node-a")
        self.enroll("node-b")
        self.heartbeat("node-a", profile="light")
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.learning.start_session("lab", 0, duration_seconds=900, profile="light", idle_only=True,
                                        auto_resume=False, worker="unknown")
        snapshot = self.learning.start_session("lab", 0, duration_seconds=900, profile="light", idle_only=True,
                                               auto_resume=False, worker="node-a")
        session_id = snapshot["sessions"][0]["id"]
        self.assertIsNone(self.queue.claim("node-b"))  # v1-only worker
        self.assertIsNone(self.queue.claim("node-a"))
        self.heartbeat("node-a", idle=False, profile="light")
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertEqual(self.learning.view("lab")["sessions"][0]["state"], "paused")
        self.heartbeat("node-a", profile="light")
        self.assertIsNone(self.queue.claim("node-a"))
        self.learning.session_action("lab", session_id, "resume")
        job = self.queue.claim("node-a")
        self.assertEqual((job["max_tokens"], job["timeout_seconds"], job["payload"]["governor"]["context_tokens"]),
                         (4500, 30, 4096))
        self.finish("node-a", job, self.result(job))

    def test_local_allowance_carries_over_reservations_and_paces_a_resumed_study(self):
        self.enroll("node-a")
        self.heartbeat("node-a")
        with self.db.transaction() as conn:
            conn.execute("UPDATE projects SET daily_tokens=100000 WHERE id='lab'")
        session_id = self.learning.start_session("lab", 0, duration_seconds=900, profile="balanced",
                                                 idle_only=True, auto_resume=True, worker="node-a")["sessions"][0]["id"]
        for _ in range(4):
            job = self.queue.claim("node-a") or self.queue.claim("node-a")
            self.finish("node-a", job, self.result(job))
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertEqual(self.learning.view("lab")["sessions"][0]["reason"], "waiting_for_budget")

        with ExitStack() as stack:
            local_db = Database(self.url, {**ENV, **LOCAL_TEST_ENV})
            stack.callback(local_db.close)
            self.queue, self.learning = Queue(local_db), Learning(local_db)
            waiting = self.learning.view("lab")
            self.assertEqual(waiting["budget"]["project"], {"limit": 36_000, "reserved": 24_000})
            self.assertEqual(waiting["sessions"][0]["reason"], "learning_rest")
            self.assertIsNone(self.queue.claim("node-a"))
            self.assertIsNone(self.queue.claim("node-a"))

            self.queue.enqueue("lab", "foreground-check", "fixture", {"value": 1}, max_tokens=1000)
            foreground = self.queue.claim("node-a")
            self.assertEqual(foreground["kind"], "fixture")
            self.finish("node-a", foreground, {"value": 1})
            for completed in (5, 6):
                with local_db.transaction() as conn:
                    conn.execute("UPDATE learning_session_attempts SET started_at=started_at-interval '20 seconds'")
                next_job = self.queue.claim("node-a") or self.queue.claim("node-a")
                self.assertEqual(next_job["payload"]["experiment_id"], job["payload"]["experiment_id"])
                self.finish("node-a", next_job, self.result(next_job))
                status = self.learning.view("lab")
                self.assertEqual((status["sessions"][0]["id"], status["sessions"][0]["completed"]), (session_id, completed))
                self.assertEqual(status["budget"]["project"]["reserved"], completed * 6000)
            self.assertIsNone(self.queue.claim("node-a"))
            view = self.learning.view("lab")
            self.assertEqual(view["sessions"][0]["reason"], "waiting_for_budget")
            self.assertGreater(view["sessions"][0]["remaining_seconds"], 850)
            with local_db.transaction() as conn:
                reserved = conn.execute("SELECT reserved_tokens FROM daily_usage WHERE scope='lab'").fetchone()
                self.assertEqual(reserved["reserved_tokens"], 25_000)

    def test_local_finish_preserves_unused_time_after_supported_hypotheses_are_exhausted(self):
        self.enroll("node-a")
        self.heartbeat("node-a")
        baseline = baseline_for_profile("balanced")
        plan = new_plan(funnel=True, profile="balanced", idle_only=True)
        plan["hardware_scope"] = {key: HOST[key] for key in ("cpu_cores", "ram_mib", "vram_mib", "arch", "os")}
        local_db = Database(self.url, {**ENV, **LOCAL_TEST_ENV})
        self.addCleanup(local_db.close)
        learning = Learning(local_db)
        queue = Queue(local_db)
        session_id = learning.start_session("lab", 0, duration_seconds=900, profile="balanced",
                                            idle_only=True, auto_resume=True, worker="node-a")["sessions"][0]["id"]
        hypotheses = adaptive_proposals(baseline, [], profile="balanced")
        with local_db.transaction() as conn:
            for area, hypothesis, candidate in hypotheses:
                conn.execute("""INSERT INTO learning_experiments
                    (id,project,fingerprint,model,model_digest,revision,baseline,candidate,area,hypothesis,plan,state,reason)
                    VALUES (%s,'lab',%s,%s,%s,%s,%s,%s,%s,%s,%s,'inconclusive','screen_no_signal')""",
                    (secrets.token_hex(16), secrets.token_hex(32), MODEL["name"], MODEL["digest"], REVISION,
                     as_json(baseline), as_json(candidate), area, hypothesis, as_json(plan)))
        self.assertIsNone(queue.claim("node-a"))
        snapshot = learning.view("lab")
        session = snapshot["sessions"][0]
        self.assertEqual((session["id"], session["state"], session["reason"]), (session_id, "complete", "study_catalog_complete"))
        self.assertEqual((session["active_seconds"], session["remaining_seconds"]), (0, 900))
        self.assertEqual(len(snapshot["experiments"]), len(hypotheses))
        self.assertIsNone(queue.claim("node-a"))

    def test_automatic_worker_assignment_does_not_override_manual_recovery_preference(self):
        self.enroll("node-a")
        self.heartbeat("node-a")
        session_id = self.learning.start_session("lab", 0, duration_seconds=900, profile="balanced",
                                                 idle_only=True, auto_resume=False, worker=None)["sessions"][0]["id"]
        self.queue.claim("node-a")
        first = self.queue.claim("node-a")
        self.finish("node-a", first, self.result(first))
        self.heartbeat("node-a", idle=False)
        self.assertIsNone(self.queue.claim("node-a"))
        self.heartbeat("node-a")
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertEqual(self.learning.view("lab")["sessions"][0]["state"], "paused")
        self.learning.session_action("lab", session_id, "resume")
        self.assertIsNone(self.queue.claim("node-a"))
        self.assertIsNotNone(self.queue.claim("node-a"))

    def test_repeated_environmental_interruptions_keep_the_same_partial_step(self):
        self.enroll("node-a")
        self.heartbeat("node-a")
        self.learning.start_session("lab", 0, duration_seconds=900, profile="balanced", idle_only=True,
                                    auto_resume=True, worker=None)
        self.queue.claim("node-a")
        task_id = None
        for expected_attempt in range(1, 4):
            job = self.queue.claim("node-a")
            task_id = task_id or job["id"]
            self.assertEqual((job["id"], job["attempt"]), (task_id, expected_attempt))
            blocked = self.queue.finish("node-a", job["id"], job["lease_token"], False, {}, "learning_not_ready")
            self.assertEqual(blocked["status"], "queued")
            with self.db.transaction() as conn:
                conn.execute("UPDATE tasks SET available_at=clock_timestamp() WHERE id=%s", (task_id,))
        job = self.queue.claim("node-a")
        self.assertEqual((job["id"], job["attempt"]), (task_id, 4))
        self.finish("node-a", job, self.result(job))
        snapshot = self.learning.view("lab")["sessions"][0]
        self.assertEqual((snapshot["attempts"], snapshot["completed"], snapshot["reserved_tokens"]), (4, 1, 24_000))

    def test_v6_migration_retains_learning_consent_and_study_without_creating_session(self):
        with temporary_database() as (url, _), ExitStack() as stack:
            database = Database(url, ENV)
            stack.callback(database.close)
            with patch("relay_cluster.db.SCHEMA", 6):
                self.assertEqual(database.migrate()["schema"], 6)
            Queue(database).register_project("legacy")
            experiment_id = "6" * 32
            with database.transaction() as conn:
                conn.execute("INSERT INTO learning_policies(project,enabled,generation) VALUES ('legacy',true,2)")
                conn.execute("""INSERT INTO learning_experiments
                    (id,project,fingerprint,model,model_digest,revision,baseline,candidate,area,hypothesis,plan,state,reason)
                    VALUES (%s,'legacy',%s,%s,%s,%s,%s,%s,'strategy','Existing hypothesis',%s,'rejected','regression')""",
                    (experiment_id, "v6-fingerprint", MODEL["name"], MODEL["digest"], REVISION,
                     as_json(DEFAULT), as_json(variant("model")), as_json(new_plan())))
            self.assertEqual(database.migrate(), {"schema": 8, "applied": True})
            self.assertEqual(database.migrate(), {"schema": 8, "applied": False})
            result = Learning(database).view("legacy")
            self.assertEqual(result["policy"], {"enabled": True, "generation": 2, "auto_promote": False,
                                                "session_managed": False})
            self.assertEqual(result["sessions"], [])
            self.assertEqual((result["experiments"][0]["id"], result["experiments"][0]["state"]),
                             (experiment_id, "rejected"))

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
