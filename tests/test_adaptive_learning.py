"""Adaptive study controls and normal queue/API lifecycle using synthetic contestants."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import patch
import secrets
import unittest

from fastapi.testclient import TestClient

from backend.control_plane import create_control_plane
from lab.dynamic.cohort import canonical, digest
from relay_cluster import learning_research as research
from relay_cluster.db import SCHEMA, ClusterError, Database
from relay_cluster.learning import Learning
from relay_cluster.learning_protocol import DEFAULT, TOKENS, batch, compare, experiment_steps, new_plan, stages, variant
from relay_cluster.queue import Queue
from scripts.cluster_test_database import temporary_database
from tests.test_cluster_learning import ENV, HOST, MODEL, REVISION
from tests.test_cluster_postgres import DSN


READY = {**HOST, "learning": {**HOST["learning"], "receipt_protocol": 2}}


class AdaptivePlanTests(unittest.TestCase):
    def test_calibration_cannot_change_registered_proof_or_count_as_a_proven_gain(self):
        scope = research.scope({"revision": REVISION, "hardware": READY}, MODEL)
        one = new_plan(adaptive=scope)
        history = [{"id": f"receipt-{i}", "family": 2, "language": "en", "difficulty": "medium", "passed": False}
                   for i in range(3)]
        two = new_plan(adaptive=scope, observations=history, changed_paths=["lab/dynamic/reasoning.py"])
        self.assertEqual([case.public.id for case in stages(one, "reference")],
                         [case.public.id for case in stages(two, "reference")])
        self.assertNotEqual(one["diagnostic"]["slots"], two["diagnostic"]["slots"])
        experiment = {"id": "a" * 32, "plan": one, "baseline": DEFAULT, "candidate": variant("model")}
        one["preregistration"] = research.preregistration(one, DEFAULT, experiment["candidate"])
        receipts = []
        for step, (phase, arm, _) in enumerate(experiment_steps(experiment)[:24]):
            payload, (case,) = batch(experiment, step)
            score = {"id": case.public.id, "family": case.family.number, "difficulty": case.difficulty,
                     "language": case.public.language, "passed": phase == "reference" or arm == "candidate",
                     "outcome": "answered", "tokens": 10, "calls": 1, "elapsed_ms": 1, "mode": "dynamic", "security": 0}
            receipts.append({"step": step, "result": {"scores": [score], "versions": payload["versions"]}})
        state, _, metrics = compare(receipts, experiment, partial=True)
        self.assertIsNone(state)
        self.assertEqual(metrics["diagnostic"]["gains"], 6)
        self.assertIsNone(metrics["diagnostic"]["exact_mcnemar_p"])
        self.assertEqual(metrics["development"]["paired"], 0)
        with self.assertRaisesRegex(ClusterError, "conflict"):
            compare(receipts + receipts[:2], experiment, partial=True)
        tampered = deepcopy(experiment)
        tampered["plan"]["rule"]["alpha"] = 1.0
        with self.assertRaisesRegex(ClusterError, "conflict"):
            batch(tampered, 0)

    def test_hypotheses_require_compatible_observations_and_stop_at_exhaustion(self):
        candidate, _ = research.choose_hypothesis(DEFAULT, [], [], has_repair=False)
        self.assertEqual(candidate[2]["mode"], "model")
        wrong = [{"reason": "missing_fields", "passed": False}] * 3
        candidate, _ = research.choose_hypothesis(DEFAULT, [], wrong, has_repair=False)
        self.assertEqual(candidate[2]["mode"], "dynamic")
        failed = [{"reason": "environment_blocked", "passed": False}] * 3
        self.assertEqual(research.choose_hypothesis(DEFAULT, [], failed, has_repair=False),
                         (None, "resolve_execution_conditions"))
        history = []
        for _ in range(5):
            candidate, _ = research.choose_hypothesis(DEFAULT, history, [], has_repair=False)
            self.assertIsNotNone(candidate)
            history.append({"baseline": DEFAULT, "candidate": candidate[2]})
        self.assertEqual(research.choose_hypothesis(DEFAULT, history, [], has_repair=False),
                         (None, "strategy_catalog_exhausted"))


@unittest.skipUnless(DSN, "requires disposable PostgreSQL from scripts.cluster_test_database")
class AdaptiveQueueTests(unittest.TestCase):
    def setUp(self):
        self.url, _ = self.enterContext(temporary_database())
        self.db = Database(self.url, ENV)
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.queue = Queue(self.db)
        self.learning = Learning(self.db)
        self.queue.register_project("lab", daily_tokens=8_000_000)

    def enroll(self, name, host=READY):
        token = self.queue.enroll(name, ["lab"], ["learning", "fixture"], max_tokens=TOKENS)["token"]
        self.queue.heartbeat(name, host, [MODEL], REVISION)
        return token

    def claim(self, worker):
        self.queue.heartbeat(worker, READY, [MODEL], REVISION)
        return self.queue.claim(worker) or self.queue.claim(worker)

    def receipt(self, job, *, malformed=False, wrong=False):
        with self.db.transaction() as conn:
            experiment = conn.execute("""SELECT e.*,b.step FROM learning_batches b JOIN learning_experiments e
                ON e.id=b.experiment WHERE b.task=%s""", (job["id"],)).fetchone()
        payload, (case,) = batch(experiment, experiment["step"])
        mode = "model" if payload["strategy"]["mode"] == "model" else "dynamic"
        return {"protocol": 2, "versions": payload["versions"], "experiment_id": experiment["id"],
                "cohort_digest": payload["cohort_digest"], "model_digest": MODEL["digest"],
                "cases": [{"id": case.public.id, "status": "answered",
                           "answer": "synthetic-private-answer-marker" if malformed else "{}" if wrong else canonical(case.expected),
                           "mode": mode, "tokens": 340, "elapsed_ms": 18, "calls": 1,
                           "usage": {"measured_tokens": 340, "measured_calls": 1, "uncertain_calls": 0}}]}

    def finish(self, worker, job, result):
        return self.queue.finish(worker, job["id"], job["lease_token"], True, result)

    def test_personal_controls_fence_new_claims_and_reset_only_the_personal_allowance(self):
        from relay_cluster.personal_learning import PersonalLearningScope

        config = {**ENV, "RELAY_CONTROL_ADMIN_TOKEN": secrets.token_urlsafe(32), "DATABASE_URL": self.url,
                  "RELAY_PERSONAL_LEARNING_PROJECT": "lab", "RELAY_PERSONAL_LEARNING_WORKER_ID": "personal",
                  "RELAY_PERSONAL_LEARNING_MODEL_DIGEST": MODEL["digest"]}
        self.db.personal_learning = PersonalLearningScope.from_env(config)
        with self.db.transaction() as conn:
            conn.execute("UPDATE projects SET daily_tokens=100000 WHERE id='lab'")
        self.queue.register_project("other", daily_tokens=100_000)
        other_token = self.queue.enroll("other", ["other", "lab"], ["learning"], max_tokens=TOKENS)["token"]
        personal_token = self.queue.enroll("personal", ["lab"], ["learning"], max_tokens=TOKENS)["token"]
        pinned = {**MODEL, "name": "qwen2.5:7b"}
        self.queue.heartbeat("personal", READY, [MODEL, pinned], REVISION)
        self.queue.heartbeat("other", READY, [pinned], REVISION)
        admin = {"Authorization": "Bearer " + config["RELAY_CONTROL_ADMIN_TOKEN"]}
        worker = {"Authorization": "Bearer " + personal_token, "X-Relay-Worker": "personal"}
        outsider = {"Authorization": "Bearer " + other_token, "X-Relay-Worker": "other"}
        route = "/api/cluster/projects/lab/learning"
        poll = "/api/cluster/worker/personal-learning-control"
        claim = "/api/cluster/worker/claim"
        reset = route + "/reset-quota"
        control = route + "/personal-control"
        with TestClient(create_control_plane(config), base_url="https://relay.test") as client:
            self.assertEqual(client.post(poll, headers=admin, json={"running": False}).status_code, 401)
            self.assertEqual(client.post(poll, headers=outsider, json={"running": False}).status_code, 403)
            self.assertEqual(client.post(poll, headers=worker, json={"running": False}).json(), {"enabled": False})
            self.assertEqual(client.patch(control, json={"generation": 0, "enabled": True}).status_code, 401)
            self.assertEqual(client.post(reset, headers=worker, json={"epoch": "2026-01-01:0", "reserved": 0}).status_code, 401)
            other = client.get(route.replace("/lab/", "/other/"), headers=admin).json()
            self.assertNotIn("personal_control", other)
            self.assertEqual(client.patch(control.replace("/lab/", "/other/"), headers=admin,
                                          json={"generation": 0, "enabled": True}).status_code, 404)
            started = client.patch(control, headers=admin, json={"generation": 0, "enabled": True}).json()
            self.assertEqual(started["personal_control"]["status"], "starting")
            self.assertTrue(started["policy"]["adaptive_enabled"])
            self.assertEqual(client.post(poll, headers=worker, json={"running": True}).json(), {"enabled": True})
            self.assertEqual(client.post(claim, headers=outsider, json={}).json(), {"task": None})
            self.assertEqual(client.post(claim, headers=worker, json={}).json(), {"task": None})
            baseline = client.post(claim, headers=worker, json={}).json()["task"]
            self.assertEqual(baseline["model"]["name"], pinned["name"])
            paused = client.patch(control, headers=admin, json={"generation": 1, "enabled": False}).json()
            self.assertEqual(paused["personal_control"]["status"], "stopping")
            self.assertEqual(client.post(poll, headers=worker, json={"running": True}).json(), {"enabled": False})
            self.assertEqual(self.finish("personal", baseline, self.receipt(baseline))["status"], "succeeded")
            self.assertEqual(client.post(claim, headers=worker, json={}).json(), {"task": None})
            client.post(poll, headers=worker, json={"running": False}).raise_for_status()
            before = client.get(route, headers=admin).json()
            self.assertEqual(before["personal_control"]["status"], "off")
            self.assertEqual(before["experiments"][0]["observations"][0]["baseline"]["attempt"], 1)
            data = {k: before["budget"]["project"][k] for k in ("epoch", "reserved")}
            self.assertEqual(data["reserved"], TOKENS)
            self.assertTrue(before["personal_control"]["can_reset"])
            with ThreadPoolExecutor(max_workers=2) as calls:
                results = list(calls.map(lambda _: client.post(reset, headers=admin, json=data), range(2)))
            self.assertEqual(sorted(response.status_code for response in results), [200, 409])
            reset_view = next(response.json() for response in results if response.status_code == 200)
            self.assertEqual(reset_view["budget"]["project"]["reserved"], 0)
            self.assertEqual(reset_view["budget"]["project"]["lifetime_reserved"], TOKENS)
            self.assertEqual(reset_view["budget"]["cluster"]["reserved"], TOKENS)
            self.assertEqual(reset_view["experiments"], before["experiments"])
            self.assertEqual(client.post(reset, headers=admin, json=data).status_code, 409)
            with self.db.transaction() as conn:
                ordinary = conn.execute("SELECT reserved_tokens FROM daily_usage WHERE scope='lab'").fetchone()
                self.assertEqual(ordinary["reserved_tokens"], TOKENS)
            client.patch(control, headers=admin, json={"generation": 2, "enabled": True}).raise_for_status()
            client.post(poll, headers=worker, json={"running": True}).raise_for_status()
            self.assertEqual(client.post(claim, headers=worker, json={}).json(), {"task": None})
            candidate = client.post(claim, headers=worker, json={}).json()["task"]
            self.assertEqual(self.finish("personal", candidate, self.receipt(candidate, wrong=True))["status"], "succeeded")
            pair_view = client.get(route, headers=admin).json()
            diagnostic = pair_view["experiments"][0]["paired_progress"][0]
            self.assertEqual(diagnostic, {"stage": "diagnostic", "paired": 1, "total": 6,
                                          "baseline_passed": 1, "candidate_passed": 0})
            with self.db.transaction() as conn:
                conn.execute("UPDATE daily_usage SET reserved_tokens=2000000 WHERE scope='learning:*'")
            exhausted = client.get(route, headers=admin).json()
            self.assertEqual(exhausted["personal_control"]["available_after_reset"], 0)
            data = {k: exhausted["budget"]["project"][k] for k in ("epoch", "reserved")}
            self.assertEqual(client.post(reset, headers=admin, json=data).status_code, 429)
            with self.db.transaction() as conn:
                conn.execute("UPDATE daily_usage SET day=day-1")
                conn.execute("UPDATE learning_quota_resets SET day=day-1")
            tomorrow = client.get(route, headers=admin).json()
            self.assertEqual(tomorrow["budget"]["project"]["lifetime_reserved"], 0)
            self.assertEqual(tomorrow["budget"]["project"]["reserved"], 0)
            self.assertEqual(tomorrow["budget"]["cluster"]["reserved"], 0)
            self.assertNotEqual(tomorrow["budget"]["project"]["epoch"], reset_view["budget"]["project"]["epoch"])

    def test_api_diagnosis_frozen_replay_and_qualification_survive_restart(self):
        token = self.enroll("one")
        self.enroll("two")
        self.enroll("old", HOST)
        key = secrets.token_urlsafe(32)
        admin = {"Authorization": "Bearer " + key}
        worker = {"Authorization": "Bearer " + token, "X-Relay-Worker": "one"}
        route = "/api/cluster/projects/lab/learning"
        app = create_control_plane({**ENV, "RELAY_CONTROL_ADMIN_TOKEN": key, "DATABASE_URL": self.url})
        with TestClient(app, base_url="https://relay.test") as client:
            self.assertFalse(client.get(route, headers=admin).json()["policy"]["adaptive_enabled"])
            self.assertEqual(client.patch(route, headers=admin, json={
                "enabled": True, "adaptive_enabled": True, "generation": 0}).status_code, 200)
            self.assertIsNone(self.queue.claim("old"))
            claim = "/api/cluster/worker/claim"
            self.assertIsNone(client.post(claim, headers=worker, json={}).json()["task"])
            job = client.post(claim, headers=worker, json={}).json()["task"]
            payload = self.receipt(job, malformed=True)
            study = payload["experiment_id"]
            registration = client.get(f"{route}/registration/{study}", headers=admin).json()
            for receipt in ({**payload, "versions": {**payload["versions"], "strategy": True}},
                            {**payload, "cohort_digest": digest("forged")},
                            {**payload, "cases": [{**payload["cases"][0], "passed": True}]}):
                response = client.post("/api/cluster/worker/finish", headers=worker, json={
                    "task_id": job["id"], "lease_token": job["lease_token"], "success": True, "result": receipt})
                self.assertEqual(response.status_code, 422)
            response = client.post("/api/cluster/worker/finish", headers=worker, json={
                "task_id": job["id"], "lease_token": job["lease_token"], "success": True, "result": payload})
            self.assertEqual(response.status_code, 200)
            view = client.get(route, headers=admin)
            score = view.json()["experiments"][0]["observations"][0]["baseline"]
            self.assertEqual(score["reason"], "invalid_output")
            self.assertEqual(score["grader_reason"], "invalid_output")
            self.assertEqual(score["dimensions"], {})
            self.assertEqual(score["reserved_tokens"], TOKENS)
            self.assertGreaterEqual(score["wall_ms"], score["attempt_wall_ms"])
            self.assertNotIn("synthetic-private-answer-marker", view.text)
            self.assertNotIn("synthetic-private-answer-marker", canonical(self.queue.task("lab", job["id"])["result"]))
            self.assertEqual(client.patch(route, headers=admin, json={
                "enabled": True, "adaptive_enabled": False, "generation": 1}).status_code, 200)
            self.assertIsNone(self.claim("one"))
            self.assertEqual(client.patch(route, headers=admin, json={
                "enabled": True, "adaptive_enabled": True, "generation": 2,
                "changed_paths": ["lab/dynamic/reasoning.py"]}).status_code, 200)
            replay = client.get(f"{route}/registration/{study}", headers=admin).json()
            self.assertEqual(replay, registration)

        # Reopen the pool to exercise persisted step, Worker placement and receipt state.
        db = Database(self.url, ENV)
        self.addCleanup(db.close)
        self.queue = Queue(db)
        self.learning = Learning(db)
        self.assertEqual(self.learning.view("lab")["experiments"][0]["observations"][0]["baseline"]["reason"],
                         "invalid_output")
        experiment = registration
        for step, (phase, arm, _) in enumerate(experiment_steps(experiment)[1:], 1):
            name = "two" if phase == "fresh" else "one"
            job = self.claim(name)
            self.assertIsNotNone(job, (step, phase, name))
            expected, _ = batch(experiment, step)
            self.assertEqual(job["payload"], expected)
            self.finish(name, job, self.receipt(
                job, wrong=arm == "baseline" and phase in ("diagnostic", "development", "fresh")))
            if step == 3:
                from lab.dynamic.grading import structured_grade

                _, (case,) = batch(experiment, step)
                observed = next(row["baseline"] for row in self.learning.view("lab")["experiments"][0]["observations"]
                                if row["case_id"] == case.public.id)
                self.assertEqual(observed["reason"], "missing_fields")
                self.assertEqual(observed["dimensions"], structured_grade(case, "{}").dimensions)
                self.assertTrue(observed["dimensions"])
        self.assertIsNone(self.queue.claim("one"))
        view = self.learning.view("lab")
        result = view["experiments"][0]
        self.assertEqual((result["state"], result["reason"]), ("reviewable", "repeatable_quality_gain"))
        self.assertEqual(result["metrics"]["fresh"]["paired"], 30)
        self.assertEqual(result["evaluation"]["runtime_eligibility"]["status"], "research_only")
        self.assertIsNone(view["champion"])
        with self.db.transaction() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM learning_runtime_policies").fetchone()["n"], 0)
            self.assertGreaterEqual(conn.execute("SELECT count(*) AS n FROM learning_case_proposals").fetchone()["n"], 1)
        self.learning.retire("lab", 3, study)
        self.assertIsNone(self.queue.claim("one"))
        self.assertEqual(self.learning.view("lab")["adaptive_wait"], "research_cooldown")
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_experiments SET updated_at=clock_timestamp()-interval '6 minutes' WHERE id=%s", (study,))
        self.assertIsNone(self.queue.claim("one"))
        next_run = self.learning.view("lab")["experiments"][0]
        self.assertNotEqual(next_run["candidate"], result["candidate"])
        self.assertTrue(next_run["research"]["hypothesis"]["evidence_ids"])

    def test_upgrade_preserves_legacy_project_policy_and_plan(self):
        from relay_cluster.contracts import as_json

        url, _ = self.enterContext(temporary_database())
        db = Database(url, ENV)
        self.addCleanup(db.close)
        with patch("relay_cluster.db.SCHEMA", 6):
            self.assertEqual(db.migrate()["schema"], 6)
        Queue(db).register_project("legacy", daily_tokens=100_000)
        plan = new_plan()
        experiment = "d" * 32
        with db.transaction() as conn:
            conn.execute("""INSERT INTO learning_policies(project,enabled,auto_promote,generation)
                VALUES ('legacy',true,true,17)""")
            conn.execute("""INSERT INTO learning_experiments
                (id,project,fingerprint,model,model_digest,revision,baseline,candidate,area,hypothesis,plan)
                VALUES (%s,'legacy',%s,%s,%s,%s,%s,%s,'test','synthetic migration fixture',%s)""",
                (experiment, digest("legacy-study"), MODEL["name"], MODEL["digest"], REVISION,
                 as_json(DEFAULT), as_json(variant("model")), as_json(plan)))
        self.assertEqual(db.migrate()["schema"], SCHEMA)
        learning = Learning(db)
        saved = learning.view("legacy")
        self.assertTrue(saved["policy"]["enabled"])
        self.assertTrue(saved["policy"]["auto_promote"])
        self.assertFalse(saved["policy"]["adaptive_enabled"])
        self.assertEqual(saved["policy"]["generation"], 17)
        self.assertEqual(learning.registration("legacy", experiment)["plan"], plan)

    def test_restart_and_stale_attempt_do_not_release_or_duplicate_reservations(self):
        self.enroll("one")
        self.enroll("two")
        self.learning.configure("lab", 0, True, False, adaptive_enabled=True)
        job = self.claim("one")
        self.assertEqual(self.learning.view("lab")["budget"]["project"]["reserved"], TOKENS)
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s", (job["id"],))
        self.assertIsNone(self.queue.claim("two"))
        self.learning.configure("lab", 1, False, False)
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET available_at=clock_timestamp() WHERE id=%s", (job["id"],))
        self.assertIsNone(self.queue.claim("one"))
        self.learning.configure("lab", 2, True, False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(self.queue.claim, ["one", "one"]))
        retry, = [claim for claim in claims if claim]
        self.assertEqual((retry["id"], retry["attempt"]), (job["id"], 2))
        self.assertEqual(self.learning.view("lab")["budget"]["project"]["reserved"], 2 * TOKENS)
        valid = self.receipt(retry)
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish("one", job, valid)
        self.finish("one", retry, valid)
        self.finish("one", retry, valid)
        stored = self.queue.task("lab", retry["id"])["result"]
        self.assertEqual(stored["coordinator"]["reserved_tokens"], 2 * TOKENS)
        self.assertEqual(self.learning.view("lab")["budget"]["project"]["reserved"], 2 * TOKENS)
