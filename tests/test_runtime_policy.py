"""Runtime approval and rollback through normal workflow and conversation engines."""

import asyncio
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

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
from relay_cluster.learning_research import RULE, preregistration
from relay_cluster.queue import Queue
from relay_cluster.runtime_policy import RuntimePolicies, evidence_binding, research_eligibility, resolve
from relay_cluster import worker_tasks
from relay_cluster.worker import Settings, Worker
from models.hardware import GPU, Hardware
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
HOST = {"cpu_cores": 8, "ram_mib": 16384, "vram_mib": 0, "device_digest": "9" * 64, "arch": "arm64", "os": "Darwin"}
SCOPE = {"path": "worker", "family": 1, "language": "en", "context_tokens": 8192,
         "max_tokens": 24_000, "timeout_seconds": 90, "hardware": HOST}
AGGREGATE = {"source": "protected_real_tasks", "dataset_digest": "a" * 64, "evaluator_digest": "b" * 64,
            "preregistration_digest": "c" * 64, "baseline_digest": "d" * 64, "candidate_digest": "e" * 64,
            "comparisons": 1, "pairs": 30, "gains": 11, "regressions": 0, "security_losses": 0, "unanswered": 0}


def attestation(scope, identifier=EXPERIMENT, baseline=DEFAULT, candidate=None, **fields):
    study = {"id": identifier, "baseline": baseline, "candidate": candidate or variant("single_agent")}
    exact = {**scope, "model": MODEL["name"], "model_digest": MODEL["digest"], "revision": REVISION}
    return {**AGGREGATE, "binding_digest": evidence_binding("lab", study, exact), **fields}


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
                           "baseline_dynamic": 3, "candidate_dynamic": 4,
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
            if result["execution"]["runtime_policy"]["applied"] is False:
                # A mismatched host ran the default two-agent graph. Reporting
                # the single-agent policy as applied contradicts the actual graph.
                forged = {**result, "execution": {**result["execution"], "runtime_policy":
                          {**result["execution"]["runtime_policy"], "applied": True}}}
                with self.assertRaisesRegex(ClusterError, "invalid_input"):
                    self.queue.finish("node", task["id"], task["lease_token"], True, forged)
        self.queue.finish("node", task["id"], task["lease_token"], True, result)
        return self.queue.task(project, task["id"])["result"]["execution"]

    async def test_worker_policy_changes_normal_graph_and_rollback_restores_it(self):
        policy = self.service.stage("lab", EXPERIMENT, SCOPE, attestation(SCOPE))
        self.assertEqual(policy["state"], "pending")
        before = await self._run_workflow("pending")
        self.assertNotIn("runtime_policy", before)
        self.assertEqual(before["agents"], 2)
        self.service.approve("lab", policy["id"], policy["review_digest"])
        replay = self.service.stage("lab", EXPERIMENT, SCOPE, attestation(SCOPE))
        self.assertEqual((replay["id"], replay["state"]), (policy["id"], "active"))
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
        policy = self.service.stage("lab", EXPERIMENT, local_scope, attestation(local_scope))
        self.service.approve("lab", policy["id"], policy["review_digest"])
        directory = Path(self.enterContext(TemporaryDirectory()))
        store = Store(directory / "local.sqlite3")
        self.addCleanup(store.close)
        self.enterContext(patch("backend.runtime_policy.clean_revision", return_value=REVISION))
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
        first = self.service.stage("lab", EXPERIMENT, SCOPE, attestation(SCOPE))
        self.service.approve("lab", first["id"], first["review_digest"])
        successor = "4" * 32
        baseline, candidate = variant("single_agent"), variant("dynamic", DynamicStrategy(max_agents=2))
        self._insert_study(successor, baseline, candidate)
        second_attestation = attestation(SCOPE, successor, baseline, candidate)
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.service.stage("lab", successor, SCOPE, second_attestation)
        second = self.service.stage("lab", successor, SCOPE, {**second_attestation, "candidate_digest": "f" * 64})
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
        body = {"experiment_id": EXPERIMENT, "scope": SCOPE, "evidence": attestation(SCOPE)}
        with TestClient(app, base_url="https://relay.test") as client:
            self.assertEqual(client.post(route, json=body, headers=worker).status_code, 401)
            for bad in ({"source": "synthetic"}, {"regressions": 1}, {"security_losses": 1}, {"gains": 3},
                        {"unanswered": 1}, {"comparisons": 2}, {"binding_digest": "0" * 64},
                        {"case_answers": []}):
                denied = client.post(route, headers=admin, json={**body, "evidence": {**attestation(SCOPE), **bad}})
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


    def test_runtime_scope_matches_every_pin_and_revocation_uses_default(self):
        policy = self.service.stage("lab", EXPERIMENT, SCOPE, attestation(SCOPE))
        self.service.approve("lab", policy["id"], policy["review_digest"])
        scope = {key: value for key, value in policy["scope"].items() if key != "default_strategy"}
        with self.db.transaction() as conn:
            self.assertEqual(resolve(conn, "lab", scope, DynamicStrategy())["id"], policy["id"])
            for mismatch in ({"revision": "f" * 40}, {"model_digest": "sha256:" + "8" * 64},
                             {"hardware": {**HOST, "cpu_cores": 2}},
                             {"hardware": {**HOST, "device_digest": "1" * 64}}, {"model": "other:local"},
                             {"context_tokens": 4096}, {"max_tokens": 23_999}, {"timeout_seconds": 91},
                             {"path": "conversation"}, {"language": "he"}, {"family": 2}):
                with self.subTest(mismatch=mismatch):
                    self.assertIsNone(resolve(conn, "lab", {**scope, **mismatch}, DynamicStrategy()))
            self.assertIsNone(resolve(conn, "lab", scope, DynamicStrategy(max_agents=1)))
        row = self.service.revoke("lab", policy["id"], policy["review_digest"])
        self.assertEqual(row["state"], "revoked")
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.service.approve("lab", row["id"], row["review_digest"])
        with self.db.transaction() as conn:
            self.assertIsNone(resolve(conn, "lab", scope, DynamicStrategy()))

    def test_research_only_modes_and_scope_rebinding_are_denied(self):
        for number, mode in enumerate(("model", "artifact"), 1):
            study = str(number + 4) * 32
            candidate = variant(mode)
            self._insert_study(study, DEFAULT, candidate)
            with self.subTest(mode=mode), self.assertRaisesRegex(ClusterError, "invalid_input"):
                self.service.stage("lab", study, SCOPE, attestation(SCOPE, study, DEFAULT, candidate))
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.service.stage("lab", EXPERIMENT, {**SCOPE, "language": "he"}, attestation(SCOPE))

    def test_revoked_predecessor_cannot_reactivate_on_rollback(self):
        first = self.service.stage("lab", EXPERIMENT, SCOPE, attestation(SCOPE))
        self.service.approve("lab", first["id"], first["review_digest"])
        successor = "9" * 32
        baseline, candidate = variant("single_agent"), variant("dynamic", DynamicStrategy(max_agents=2))
        self._insert_study(successor, baseline, candidate)
        second = self.service.stage("lab", successor, SCOPE, attestation(
            SCOPE, successor, baseline, candidate, candidate_digest="f" * 64))
        self.service.approve("lab", second["id"], second["review_digest"])
        self.service.revoke("lab", first["id"], first["review_digest"])
        result = self.service.rollback("lab", second["id"], second["review_digest"])
        self.assertIsNone(result["restored"])
        self.assertFalse(any(policy["state"] == "active" for policy in self.service.list("lab")))

    def test_adaptive_scope_preregistration_and_corrected_gate(self):
        exact = {**SCOPE, "max_tokens": 12_000, "timeout_seconds": 60}
        registered = {"revision": REVISION, "model": MODEL["name"], "model_digest": MODEL["digest"],
                      "hardware": HOST, "limits": {"tokens": 12_000, "seconds": 60, "context_tokens": 8192}}
        plan = {"adaptive": 2, "scope": registered, "rule": RULE}
        plan["preregistration"] = preregistration(plan, DEFAULT, variant("single_agent"))
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM learning_experiments WHERE id=%s", (EXPERIMENT,)).fetchone()
            metrics = row["metrics"]
            metrics.update({stage: {**metrics["fresh"], "paired": SIZES[stage]}
                            for stage in ("diagnostic", "reference")})
            for stage in ("development", "fresh"):
                metrics[stage].update(gains=13, exact_mcnemar_p=2/8192,
                                      strata=[{"family": 1, "language": "en", "paired": 3}])
            conn.execute("UPDATE learning_experiments SET plan=%s,metrics=%s WHERE id=%s",
                         (as_json(plan), as_json(metrics), EXPERIMENT))
        row.update(plan=plan, metrics=metrics)
        self.assertEqual(research_eligibility(row)["status"], "eligible_for_review")
        self.assertEqual(research_eligibility({**row, "candidate": variant("model")})["status"], "research_only")
        for mismatch in ({"max_tokens": 24_000}, {"hardware": {**HOST, "device_digest": "2" * 64}},
                         {"language": "he"}, {"family": 5}):
            scope = {**exact, **mismatch}
            with self.subTest(mismatch=mismatch), self.assertRaisesRegex(ClusterError, "conflict"):
                self.service.stage("lab", EXPERIMENT, scope, attestation(scope))
        policy = self.service.stage("lab", EXPERIMENT, exact, attestation(exact))
        self.assertEqual(policy["state"], "pending")
        for changed in ({"fresh": {**metrics["fresh"], "exact_mcnemar_p": .001}},
                        {"diagnostic": {**metrics["diagnostic"], "security_losses": 1}},
                        {"reference": {**metrics["reference"], "paired": 2}}):
            with self.subTest(stage=list(changed)), self.db.transaction() as conn:
                conn.execute("UPDATE learning_experiments SET metrics=%s WHERE id=%s",
                             (as_json({**metrics, **changed}), EXPERIMENT))
            with self.assertRaisesRegex(ClusterError, "conflict"):
                self.service.approve("lab", policy["id"], policy["review_digest"])
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_experiments SET metrics=%s,plan=%s WHERE id=%s",
                         (as_json(metrics), as_json({**plan, "preregistration": "f" * 64}), EXPERIMENT))
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.service.approve("lab", policy["id"], policy["review_digest"])


class RuntimeEligibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_rechecks_source_before_and_after_execution(self):
        revision = {"sha": REVISION, "dirty": False}
        changed = {**revision, "dirty": True}
        executor = AsyncMock(return_value={"execution": {"runtime_policy": {"applied": True}}})
        worker = Worker(SimpleNamespace(), None, revision, executor=executor, revision_probe=lambda: next(probes))
        task = {"kind": "workflow", "runtime_policy": {"id": EXPERIMENT}}
        probes = iter((revision, changed))
        outcome = await worker._execute_task(task, 60, 4000)
        self.assertEqual(outcome, {"success": False, "result": {}, "error": "runtime_revision_changed"})
        executor.return_value = {"execution": {"runtime_policy": {"applied": False}}}
        probes = iter((changed,))
        outcome = await worker._execute_task(task, 60, 4000)
        self.assertTrue(outcome["success"])
        self.assertTrue(executor.await_args.kwargs["revision"]["dirty"])


    async def test_negotiated_class_digest_is_present_before_first_claim(self):
        host = Hardware("Darwin", "arm64", cpu="fixture", logical_cores=8, physical_cores=8,
                        ram_total_mib=16_384, gpus=(GPU("fixture", "metal"),))
        settings = Settings("https://relay.example.org", "test", "a" * 32, workflow=True, context_tokens=8192)
        worker = Worker(settings, None, {"sha": REVISION, "dirty": False},
                        hardware_probe=lambda: host, inventory=AsyncMock(return_value=[MODEL]))
        with patch.object(worker, "_call", return_value={"active": True, "lease_seconds": 15,
                                                         "runtime_policy_protocol": 1}) as call:
            await worker._heartbeat()
        first, second = [args.args[1]["hardware"] for args in call.await_args_list]
        self.assertNotIn("device_digest", first)
        self.assertEqual(second["device_digest"], worker_tasks.runtime_device_digest(host))
        self.assertEqual(second["runtime_context_tokens"], 8192)
        self.assertNotEqual(second["device_digest"], worker_tasks.runtime_device_digest(
            Hardware("Darwin", "arm64", cpu="different", logical_cores=8, physical_cores=8,
                     ram_total_mib=16_384, gpus=host.gpus)))


    async def test_learning_heartbeat_negotiates_v2_while_legacy_remains_compatible(self):
        settings = Settings.from_env({"RELAY_WORKER_LEARNING_PROFILE": "balanced"})
        host = Hardware("Linux", "x86_64", cpu="fixture", logical_cores=8, ram_total_mib=32_768,
                        ram_available_mib=16_384)
        worker = Worker(settings, None, {"sha": REVISION, "dirty": False},
                        hardware_probe=lambda: host, inventory=AsyncMock(return_value=[MODEL]))
        legacy = {"active": True, "lease_seconds": 15}
        supported = {**legacy, "learning_receipt_protocol": 2, "runtime_policy_protocol": 1}
        with patch.object(worker, "_call", side_effect=[legacy, supported, supported]) as call:
            await worker._heartbeat()
            await worker._heartbeat()
        old, discovery, upgraded = [args.args[1]["hardware"] for args in call.await_args_list]
        for body in (old, discovery):
            self.assertEqual(set(body["learning"]), {"ready", "reason", "profile", "max_tokens", "max_seconds"})
            self.assertNotIn("device_digest", body)
        self.assertEqual(upgraded["learning"]["receipt_protocol"], 2)
        self.assertIn("device_digest", upgraded)
        self.assertNotIn("runtime_context_tokens", upgraded)
