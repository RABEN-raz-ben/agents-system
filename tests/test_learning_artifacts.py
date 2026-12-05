"""Independent repair grades. Transport fixtures do not execute submitted source."""

from dataclasses import asdict
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from execution.sandbox import SandboxError, SandboxResult
from lab.dynamic.cohort import canonical, digest, generate_case
from relay_cluster import learning_artifacts as repairs
from relay_cluster.db import ClusterError
from relay_cluster.learning_protocol import DEFAULT, batch, grade_batch, new_plan, variant
from relay_cluster.learning_receipts import VERSIONS
from relay_cluster.learning_research import preregistration
from relay_cluster.learning_worker import _cases
from relay_cluster.worker_tasks import TaskRefused


IMAGE = "sha256:" + "7" * 64
MODEL = "sha256:" + "a" * 64
FIXED = "def quote(start, end):\n    return (end - start) % 1440\n"


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.case = generate_case(12, "disposable-artifact", 0, "medium", "he")
        self.path, = self.case.public.inputs["editable_files"]
        self.answer = canonical({"files": {self.path: FIXED}})
        self.enterContext(patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE=IMAGE))
        self.addCleanup(repairs._probe.cache_clear)

    def test_serverless_claim_import_and_probe_work_when_execution_package_is_excluded(self):
        script = """import sys
sys.modules['execution'] = None
from relay_cluster.learning_artifacts import repair_image
from relay_cluster.queue import Queue
assert repair_image() is None
"""
        subprocess.run([sys.executable, "-c", script], check=True, timeout=5)

    def test_immutable_image_admission_requires_successful_broker_preflight(self):
        with patch.object(repairs, "_sandbox") as broker:
            with patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE="latest"):
                self.assertIsNone(repairs.repair_image())
                broker.assert_not_called()
            broker.return_value.check_available.side_effect = SandboxError("sandbox_unavailable", "test")
            self.assertIsNone(repairs.repair_image())
            repairs._probe.cache_clear()
            broker.return_value.check_available.side_effect = None
            self.assertEqual(repairs.repair_image(), IMAGE)
            self.assertEqual(broker.return_value.check_available.call_count, 2)

    def test_v2_worker_only_accepts_public_single_module_repair(self):
        public = asdict(self.case.public)
        envelope = {"experiment_id": "demo", "protocol": 2, "versions": VERSIONS, "strategy": DEFAULT}
        def job(fields):
            return {**envelope, "cases": [fields], "cohort_digest": digest([fields])}
        self.assertEqual(_cases(job(public))[1], [self.case.public])
        for change in ({"trials": self.case.expected["trials"]}, {"runner": "http"},
                       {"editable_files": ["solution.py"]}, {"example": {"answer": "private"}},
                       {"browser_contract": {"server": "python"}}):
            with self.subTest(change=tuple(change)), self.assertRaises(TaskRefused):
                _cases(job({**public, "inputs": {**public["inputs"], **change}}))

    def test_rejects_claims_and_driver_replacements_without_sandbox(self):
        with patch.object(repairs, "_sandbox") as broker:
            for answer in (canonical({"passed": True}), canonical({"files": {"solution.py": FIXED}}),
                           canonical({"files": {self.path: FIXED}, "checks": {"behavior": True}})):
                grade, receipt = repairs.grade_repair(self.case, answer, image=IMAGE)
                self.assertFalse(grade.passed)
                self.assertEqual(receipt["status"], "invalid_submission")
                self.assertIsNone(receipt["source_sha256"])
            broker.assert_not_called()

    def test_transport_grades_the_committed_case_and_drops_private_inputs_and_source(self):
        plan = new_plan(adaptive={"repair_image": IMAGE})
        experiment = {"id": "demo", "plan": plan, "baseline": DEFAULT, "candidate": variant("model"),
                      "model_digest": MODEL}
        plan["preregistration"] = preregistration(plan, experiment["baseline"], experiment["candidate"])
        payload, (case,) = batch(experiment, 0)
        path, = case.public.inputs["editable_files"]
        answer = canonical({"files": {path: FIXED}})
        result = {"protocol": 2, "versions": VERSIONS, "experiment_id": experiment["id"], "model_digest": MODEL,
                  "cohort_digest": payload["cohort_digest"], "cases": [{"id": case.public.id, "answer": answer,
                  "status": "answered", "mode": "dynamic", "elapsed_ms": 30, "tokens": 60, "calls": 1,
                  "usage": {"measured_calls": 1, "measured_tokens": 60, "uncertain_calls": 0}}]}
        task = {"payload": payload, "selected_model": {"digest": MODEL}, "max_tokens": 1000, "timeout_seconds": 60}
        sandbox = Mock()
        with patch.object(repairs, "_sandbox", return_value=sandbox):
            for correct in (True, False):
                trials = case.expected["trials"]
                sandbox.run.side_effect = [SandboxResult(0, canonical(t["observed"] if correct else {"values": [9]}),
                                                         "", {}, 1) for t in trials]
                scored = grade_batch(experiment, 0, task, result)["scores"][0]
                self.assertEqual(scored["passed"], correct)
                self.assertEqual(scored["artifact"], {"image": IMAGE, "source_sha256": digest({path: FIXED}),
                                 "checks_passed": int(correct), "checks_total": 1, "status": "passed" if correct else "failed"})
                self.assertNotIn("def quote", canonical(scored))
                self.assertNotIn("orders", canonical(scored))
                self.assertEqual(sandbox.run.call_count, 2)
                for call, probe in zip(sandbox.run.call_args_list, trials, strict=True):
                    files, command = call.args
                    self.assertEqual(set(files), {"solution.py", path, "task-input.json"})
                    self.assertEqual(files["task-input.json"], canonical(probe["stimulus"]).encode())
                    self.assertEqual(command, ("python", "solution.py"))
                    self.assertLessEqual(call.kwargs["timeout"], repairs.GRADE_SECONDS)
                sandbox.reset_mock()
            with self.assertRaisesRegex(ClusterError, "invalid_input"):
                grade_batch(experiment, 0, task, {**result, "passed": True})
            sandbox.run.assert_not_called()

    def test_missing_isolation_stale_image_contention_and_timeout_are_unmeasured(self):
        with patch.object(repairs, "_sandbox") as broker:
            grade, receipt = repairs.grade_repair(self.case, self.answer, image="sha256:" + "3" * 64)
            self.assertIsNone(grade)
            self.assertEqual(receipt["status"], "unavailable")
            broker.assert_not_called()
            with repairs.grading_window(), self.assertRaisesRegex(ClusterError, "capacity"):
                repairs.grade_repair(self.case, self.answer, image=IMAGE)
            broker.assert_not_called()
            for code, status in (("sandbox_unavailable", "unavailable"), ("sandbox_timeout", "timeout")):
                broker.return_value.run.side_effect = SandboxError(code, "private runtime output")
                grade, receipt = repairs.grade_repair(self.case, self.answer, image=IMAGE)
                self.assertIsNone(grade)
                self.assertEqual(receipt["status"], status)
                self.assertNotIn("private", canonical(receipt))


@unittest.skipUnless(os.getenv("RELAY_LEARNING_ARTIFACT_IMAGE"), "preinstalled enforcing repair image required")
class IsolatedRepairTests(unittest.TestCase):
    def test_real_changed_file_passes_and_unmodified_starter_fails(self):
        image = repairs.repair_image()
        self.assertIsNotNone(image, "Configured engine or image failed preflight")
        case = generate_case(12, "disposable-real-repair", 0, "medium", "en")
        path, = case.public.inputs["editable_files"]
        for source, passed in ((FIXED, True), (case.public.inputs["starter_files"][path], False)):
            score, evidence = repairs.grade_repair(case, canonical({"files": {path: source}}), image=image)
            self.assertIsNotNone(score, evidence)
            self.assertEqual(score.passed, passed)


@unittest.skipUnless(os.getenv("RELAY_CLUSTER_TEST_DSN"), "requires disposable PostgreSQL from scripts.cluster_test_database")
class RepairQueueTests(unittest.TestCase):
    def setUp(self):
        from relay_cluster.db import Database
        from relay_cluster.learning import Learning
        from relay_cluster.queue import Queue
        from scripts.cluster_test_database import temporary_database
        from tests.test_cluster_learning import ENV, HOST, MODEL as LOCAL_MODEL, REVISION

        self.model = LOCAL_MODEL
        self.revision = REVISION
        url, _ = self.enterContext(temporary_database())
        db = Database(url, ENV)
        self.addCleanup(db.close)
        db.migrate()
        self.queue = Queue(db)
        self.queue.register_project("lab", daily_tokens=8_000_000)
        self.queue.enroll("repair-node", ["lab"], ["learning"], max_tokens=12000)
        host = {**HOST, "learning": {**HOST["learning"], "receipt_protocol": 2}}
        self.host = host
        self.queue.heartbeat("repair-node", host, [self.model], REVISION)
        Learning(db).configure("lab", 0, True, False, adaptive_enabled=True)
        self.enterContext(patch.dict(os.environ, RELAY_LEARNING_ARTIFACT_IMAGE=IMAGE))
        self.enterContext(patch.object(repairs, "repair_image", return_value=IMAGE))
        self.assertIsNone(self.queue.claim("repair-node"))
        self.job = self.queue.claim("repair-node")
        self.assertIsNotNone(self.job)
        case, = self.job["payload"]["cases"]
        path, = case["inputs"]["editable_files"]
        self.result = {"protocol": 2, "versions": VERSIONS, "experiment_id": self.job["payload"]["experiment_id"],
                       "cohort_digest": self.job["payload"]["cohort_digest"], "model_digest": self.model["digest"],
                       "cases": [{"id": case["id"], "answer": canonical({"files": {path: FIXED}}), "status": "answered",
                                  "mode": "dynamic", "elapsed_ms": 30, "tokens": 60, "calls": 1,
                                  "usage": {"measured_calls": 1, "measured_tokens": 60, "uncertain_calls": 0}}]}

    def finish(self):
        return self.queue.finish("repair-node", self.job["id"], self.job["lease_token"], True, self.result)

    def test_independent_behavior_and_coordinator_cost_persist_once(self):
        sandbox = Mock()
        sandbox.run.return_value = SandboxResult(0, '{"values":[0]}', "", {}, 1)
        with patch.object(repairs, "_sandbox", return_value=sandbox):
            self.assertEqual(self.finish()["status"], "succeeded")
            self.assertEqual(self.finish()["status"], "succeeded")
            self.assertEqual(sandbox.run.call_count, 2)
        result = self.queue.task("lab", self.job["id"])["result"]
        self.assertEqual(result["scores"][0]["artifact"]["status"], "failed")
        self.assertEqual(result["coordinator"]["reserved_tokens"], 12000)
        self.assertGreaterEqual(result["coordinator"]["wall_ms"], result["coordinator"]["attempt_wall_ms"])
        self.assertEqual(result["coordinator"]["attempt"], 1)
        self.assertNotIn("def quote", canonical(result))

    def test_foreground_claim_and_operator_cancel_proceed_while_grading(self):
        self.queue.enroll("foreground", ["lab"], ["learning", "fixture"], max_tokens=12000)
        self.queue.heartbeat("foreground", self.host, [self.model], self.revision)
        self.queue.enqueue("lab", "foreground-job", "fixture", {"value": 1})
        sandbox = Mock()
        def observation(*args, **kwargs):
            # This would deadlock/time out if the candidate was run inside the locked transaction.
            if sandbox.run.call_count == 1:
                with patch.object(repairs, "repair_image", side_effect=AssertionError("Foreground waited on image")):
                    foreground = self.queue.claim("foreground")
                    self.assertEqual(foreground["kind"], "fixture")
                # A duplicate HTTP completion in another Coordinator must be
                # refused before entering the evaluator.
                with self.assertRaisesRegex(ClusterError, "capacity"):
                    self.finish()
                self.queue.cancel("lab", self.job["id"])
            return SandboxResult(0, '{}', "", {}, 1)
        sandbox.run.side_effect = observation
        with patch.object(repairs, "_sandbox", return_value=sandbox), self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.finish()
        self.assertEqual(self.queue.task("lab", self.job["id"])["status"], "cancelled")
        self.assertIsNone(self.queue.task("lab", self.job["id"])["result"])
