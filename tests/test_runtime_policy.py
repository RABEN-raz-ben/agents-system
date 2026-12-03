"""Runtime approval and rollback through normal workflow and conversation engines."""

import asyncio
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from agents import AgentRegistry
from backend.control_plane import create_control_plane
from backend.conversation_runs import ConversationRuns
from backend.runtime_policy import LocalRuntimePolicies
from memory.store import Store
from orchestration.adaptive import AdaptiveRun
from orchestration.planning import EngineLimits
from relay_cluster.contracts import as_json
from relay_cluster.db import ClusterError, Database
from relay_cluster.learning_protocol import DEFAULT, SIZES, variant
from relay_cluster.queue import Queue
from relay_cluster.runtime_policy import RuntimePolicies
from relay_cluster import worker_tasks
from scripts.cluster_test_database import temporary_database
from strategy_contract import DynamicStrategy
from tests.test_adaptive import response
from tests.test_cluster_postgres import DSN, ENV
from tests.test_dynamic_conversation import AUDIO, GOAL, TACTILE, gateway, graph
from tools.registry import ToolRegistry


REVISION = "1" * 40
EXPERIMENT = "2" * 32
MODEL = {"provider": "local", "name": "qwen2.5:3b", "digest": "sha256:" + "3" * 64,
         "context_tokens": 8192, "languages": ["en"]}
HOST = {"cpu_cores": 8, "ram_mib": 16384, "vram_mib": 0, "arch": "arm64", "os": "Darwin"}
SCOPE = {"path": "worker", "family": 1, "language": "en", "context_tokens": 8192,
         "max_tokens": 24_000, "timeout_seconds": 90, "hardware": HOST}
EVIDENCE = {"source": "protected_real_tasks", "dataset_digest": "a" * 64, "evaluator_digest": "b" * 64,
            "preregistration_digest": "c" * 64, "baseline_digest": "d" * 64, "candidate_digest": "e" * 64,
            "pairs": 30, "gains": 11, "regressions": 0, "security_losses": 0, "unanswered": 0}


async def contestant(system, data, payload):
    """Scripted provider reacts to the actual orchestration instruction."""
    if "Return a JSON object {rationale, work}" in system:
        return graph(AUDIO, TACTILE) if data["max_workers"] >= 2 else graph(AUDIO)
    return response("Provide audio captions and a tactile exhibit guide.")


@unittest.skipUnless(DSN, "requires disposable PostgreSQL from scripts.cluster_test_database")
class RuntimePolicyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.url, _ = self.enterContext(temporary_database())
        self.db = Database(self.url, ENV)
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.queue = Queue(self.db)
        self.service = RuntimePolicies(self.db)
        self.queue.register_project("lab", daily_tokens=500_000)
        self.queue.register_project("other", daily_tokens=500_000)
        self.token = self.queue.enroll("node", ["lab", "other"], ["workflow"], max_tokens=24_000)["token"]
        self.queue.heartbeat("node", {**HOST, "workflow_modes": ["dynamic"], "runtime_context_tokens": 8192},
                             [MODEL], REVISION)
        self._insert_study(EXPERIMENT, DEFAULT, variant("single_agent"))

    def _insert_study(self, identifier, baseline, candidate):
        metrics = {stage: {"paired": SIZES[stage], "gains": 0 if stage == "regressions" else 11,
                           "regressions": 0, "security_losses": 0,
                           "exact_mcnemar_p": .001, "candidate_passed": SIZES[stage],
                           "baseline_unanswered": 0, "candidate_unanswered": 0}
                   for stage in ("development", "fresh", "regressions")}
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO learning_policies(project) VALUES ('lab') ON CONFLICT DO NOTHING")
            conn.execute("""INSERT INTO learning_experiments
                (id,project,fingerprint,model,model_digest,revision,baseline,candidate,area,hypothesis,plan,state,reason,metrics)
                VALUES (%s,'lab',%s,%s,%s,%s,%s,%s,'reasoning','A bounded candidate','{}','reviewable',
                        'repeatable_quality_gain',%s)""",
                (identifier, identifier, MODEL["name"], MODEL["digest"], REVISION, as_json(baseline),
                 as_json(candidate), as_json(metrics)))

    async def _run_workflow(self, key, *, project="lab", family=1, hardware=HOST):
        queued = self.queue.enqueue(project, key, "workflow", {"prompt": GOAL, "mode": "dynamic"},
                                    {"benchmark_family": family, "language": "en"},
                                    max_tokens=24_000, timeout_seconds=90)
        task = self.queue.claim("node")
        self.assertEqual(task["id"], queued["id"])
        settings = SimpleNamespace(workflow=True, model_url="http://127.0.0.1:11434/v1",
                                   models=(MODEL["name"],), context_tokens=8192, case_seconds=90)

        async def progress(checkpoint):
            self.queue.checkpoint("node", task["id"], task["lease_token"], checkpoint)

        with patch.object(worker_tasks, "make_gateway", return_value=gateway(contestant)), \
                patch.object(worker_tasks, "_verify_pin", return_value=True), \
                patch.object(worker_tasks, "hardware_summary", return_value=hardware):
            result = await worker_tasks.execute_task(task, settings=settings, revision={"sha": REVISION, "dirty": False},
                                                     timeout=90, max_tokens=24_000, progress=progress, probe=lambda: None)
        if "runtime_policy" in task:
            forged = {**result, "execution": {**result["execution"], "runtime_policy": {
                "id": "f" * 32, "version": 1, "applied": True}}}
            with self.assertRaisesRegex(ClusterError, "invalid_input"):
                self.queue.finish("node", task["id"], task["lease_token"], True, forged)
        self.queue.finish("node", task["id"], task["lease_token"], True, result)
        return self.queue.task(project, task["id"])["result"]["execution"]

    async def test_worker_policy_changes_normal_graph_and_rollback_restores_it(self):
        policy = self.service.stage("lab", EXPERIMENT, SCOPE, EVIDENCE)
        self.assertEqual(policy["state"], "pending")
        before = await self._run_workflow("pending")
        self.assertNotIn("runtime_policy", before)
        self.assertEqual(before["agents"], 2)
        self.service.approve("lab", policy["id"], policy["review_digest"])
        after = await self._run_workflow("active")
        self.assertEqual(after["agents"], 1)
        self.assertEqual(after["runtime_policy"], {"id": policy["id"], "version": 1, "applied": True})
        self.assertNotIn("runtime_policy", await self._run_workflow("other-project", project="other"))
        self.assertNotIn("runtime_policy", await self._run_workflow("other-family", family=2))
        mismatch = await self._run_workflow("different-host", hardware={**HOST, "ram_mib": 32768})
        self.assertEqual(mismatch["agents"], 2)
        self.assertFalse(mismatch["runtime_policy"]["applied"])
        self.service.rollback("lab", policy["id"], policy["review_digest"])
        self.assertEqual(await self._run_workflow("after-rollback"), before)

    async def test_local_conversation_uses_same_policy_gate_and_durable_trace(self):
        local_scope = {**SCOPE, "path": "conversation"}
        policy = self.service.stage("lab", EXPERIMENT, local_scope, EVIDENCE)
        self.service.approve("lab", policy["id"], policy["review_digest"])
        directory = Path(self.enterContext(TemporaryDirectory()))
        store = Store(directory / "local.sqlite3")
        self.addCleanup(store.close)
        db = LocalRuntimePolicies(self.db, directory)
        provider = gateway(contestant)
        limits = EngineLimits(max_depth=4)
        runner = AdaptiveRun(AgentRegistry.load(), provider, ToolRegistry(store, directory / "files"), limits)
        runtime = ConversationRuns(store, runner, limits, runtime_policies=db)
        self.addAsyncCleanup(runtime.close)
        await runtime.start()
        store.conversations.create_project("lab", "Lab", actor="admin")
        conversation = store.conversations.create_conversation("lab", "Test", actor="admin")["id"]

        async def run():
            record = await runtime.submit("lab", conversation, GOAL, actor="admin", mode="dynamic",
                                          strength="medium", runtime_route=(1, "en"))
            await asyncio.wait_for(runtime._jobs[record["id"]].task, 3)
            return store.conversations.run("lab", conversation, record["id"])

        with patch.object(provider, "pinned_runtime_model", return_value=(MODEL["name"], 8192)), \
                patch.object(db, "model_digest", return_value=MODEL["digest"]), \
                patch("backend.build_info.read_source_checkout",
                      return_value={"commit": REVISION, "tracked_changes": False}), \
                patch.object(worker_tasks, "hardware_summary", return_value=HOST):
            active = await run()
            self.assertEqual(active["status"], "completed", active["error"])
            self.assertEqual(len(active["plan"]["nodes"]), 1)
            selected = store.conversations.planned_runtime_policy(active["id"])
            self.assertEqual(selected["id"], policy["id"])
            self.assertTrue(selected["applied"])
            self.service.rollback("lab", policy["id"], policy["review_digest"])
            restored = await run()
            self.assertEqual(restored["status"], "completed", restored["error"])
            self.assertEqual(len(restored["plan"]["nodes"]), 3)
            self.assertIsNone(store.conversations.planned_runtime_policy(restored["id"]))

    async def test_rollback_reactivates_previous_policy_for_the_same_scope(self):
        first = self.service.stage("lab", EXPERIMENT, SCOPE, EVIDENCE)
        self.service.approve("lab", first["id"], first["review_digest"])
        successor = "4" * 32
        self._insert_study(successor, variant("single_agent"), variant("dynamic", DynamicStrategy(max_agents=2)))
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.service.stage("lab", successor, SCOPE, EVIDENCE)
        second = self.service.stage("lab", successor, SCOPE, {**EVIDENCE, "candidate_digest": "f" * 64})
        self.assertEqual(second["previous"], first["id"])
        self.service.approve("lab", second["id"], second["review_digest"])
        changed = await self._run_workflow("second-policy")
        self.assertEqual(changed["agents"], 2)
        self.assertEqual(changed["runtime_policy"]["id"], second["id"])
        self.service.rollback("lab", second["id"], second["review_digest"])
        restored = await self._run_workflow("restored-policy")
        self.assertEqual(restored["agents"], 1)
        self.assertEqual(restored["runtime_policy"]["id"], first["id"])

    def test_admin_denials_and_no_synthetic_or_regression_promotion(self):
        secret = secrets.token_urlsafe(32)
        app = create_control_plane({**ENV, "DATABASE_URL": self.url, "RELAY_CONTROL_ADMIN_TOKEN": secret})
        route = "/api/cluster/projects/lab/learning/runtime-policies"
        admin = {"Authorization": "Bearer " + secret}
        worker = {"Authorization": "Bearer " + self.token, "X-Relay-Worker": "node"}
        body = {"experiment_id": EXPERIMENT, "scope": SCOPE, "evidence": EVIDENCE}
        with TestClient(app, base_url="https://relay.test") as client:
            self.assertEqual(client.post(route, json=body, headers=worker).status_code, 401)
            for bad in ({"source": "synthetic"}, {"regressions": 1}, {"security_losses": 1}, {"gains": 3}):
                denied = client.post(route, headers=admin, json={**body, "evidence": {**EVIDENCE, **bad}})
                self.assertEqual(denied.status_code, 422)
            self.assertEqual(client.post(route.replace("/lab/", "/other/"), json=body, headers=admin).status_code, 409)
            response = client.post(route, json=body, headers=admin)
            self.assertEqual(response.status_code, 201, response.text)
            policy = response.json()
            approve = f"{route}/{policy['id']}/approve"
            self.assertEqual(client.post(approve, headers=admin, json={"review_digest": "0" * 64}).status_code, 409)
            self.assertEqual(client.post(approve, headers=worker,
                                         json={"review_digest": policy["review_digest"]}).status_code, 401)
            with self.db.transaction() as conn:
                conn.execute("UPDATE learning_experiments SET state='inconclusive' WHERE id=%s", (EXPERIMENT,))
            self.assertEqual(client.post(approve, headers=admin,
                                         json={"review_digest": policy["review_digest"]}).status_code, 409)
