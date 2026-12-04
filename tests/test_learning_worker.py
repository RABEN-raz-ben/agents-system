import asyncio
import json
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import httpx

from lab.dynamic.cohort import digest, generate
from lab.dynamic.grading import structured_grade
from models import BudgetExceeded, ModelError
from models.hardware import GPU, Hardware, Inventory
from relay_cluster.learning_worker import PROFILES, learning_status
from relay_cluster.db import ClusterError
from relay_cluster.learning_receipts import VERSIONS, score_case
from relay_cluster.worker import Settings, Worker
from relay_cluster.worker_tasks import TaskRefused, execute_task, hardware_summary, local_inventory
from scripts.benchmark import make_gateway


REVISION = {"sha": "1" * 40, "dirty": False}
MODEL = {"provider": "local", "name": "qwen2.5:3b", "digest": "sha256:" + "e" * 64}
HOST = Hardware("Darwin", "arm64", logical_cores=8, ram_total_mib=16384,
                ram_available_mib=12288, unified_memory=True, power="ac")
PUBLIC_CASE = {"id": "d01-test", "prompt": "Return the sum in a JSON object.",
               "inputs": {"values": [1, 2, 3]}, "language": "en", "lane": "structured"}


def job(*cases, mode="model"):
    cases = list(cases) or [PUBLIC_CASE]
    return {"kind": "learning", "model": MODEL, "max_tokens": 12_000, "timeout_seconds": 60,
            "payload": {"protocol": 1, "experiment_id": "learning-test", "cohort_digest": digest(cases),
                        "strategy": {"version": 1, "mode": mode, "settings": None},
                        "cases": cases}}


class LearningReceiptTests(unittest.TestCase):
    def setUp(self):
        self.case = generate("quick", "sanitized-learning-receipts", family_ids=(2,))[0]
        self.strategy = {"mode": "auto", "version": 1, "settings": None}
        self.wire = {"id": self.case.public.id, "status": "answered", "mode": "direct", "elapsed_ms": 200,
                     "answer": json.dumps(self.case.expected), "tokens": 39, "calls": 1,
                     "usage": {"measured_tokens": 39, "measured_calls": 1, "uncertain_calls": 0}}

    def score(self, wire, protocol=2):
        return score_case(self.case, wire, self.strategy, protocol=protocol, max_tokens=12000, max_seconds=60)

    def test_grade_equivalence_and_allowlisted_diagnosis_without_text(self):
        first = next(iter(self.case.expected))
        for answer, reason in ((self.wire["answer"], "passed"), ("invalid", "invalid_output"),
                               ("{}", "missing_fields"), (json.dumps({**self.case.expected, first: "private-text"}),
                                                        "incorrect_values"),
                               (json.dumps({**self.case.expected, "private-text": True}), "unexpected_claims")):
            with self.subTest(reason=reason):
                row = self.score({**self.wire, "answer": answer})
                grade = structured_grade(self.case, answer)
                self.assertEqual(row["passed"], grade.passed)
                self.assertEqual(row["grader_reason"], grade.reason)
                self.assertEqual(row["dimensions"], grade.dimensions)
                self.assertEqual(row["reason"], reason)
                self.assertEqual((row["requested_mode"], row["actual_mode"]), ("auto", "direct"))
                self.assertNotIn("private-text", json.dumps(row))
                self.assertTrue({"answer", "expected", "inputs", "rubric", "queue_ms", "wall_ms"}.isdisjoint(row))

    def test_unconfirmed_response_preserves_reservation_without_measured_quality(self):
        wire = {**self.wire, "answer": None, "mode": None, "status": "timeout",
                "calls": 2, "tokens": 400, "usage": {"measured_tokens": 39, "measured_calls": 1, "uncertain_calls": 1}}
        row = self.score(wire)
        self.assertFalse(row["token_usage_known"])
        self.assertEqual((row["measured_tokens"], row["charged_tokens"]), (39, 400))
        self.assertEqual((row["reason"], row["dimensions"], row["grader_reason"]), ("timeout", {}, None))

    def test_forged_worker_claims_and_impossible_measurements_are_rejected(self):
        for update in ({"grader_reason": "passed"}, {"dimensions": {}}, {"reason": "security"},
                       {"actual_mode": "dynamic"}, {"mode": "model"}, {"calls": True},
                       {"usage": {**self.wire["usage"], "measured_calls": False}},
                       {"usage": {**self.wire["usage"], "measured_tokens": 38}},
                       {"usage": {**self.wire["usage"], "raw": "private"}},
                       {"usage": {"measured_calls": 0, "measured_tokens": 0, "uncertain_calls": 1}}):
            with self.subTest(update=update), self.assertRaises(ClusterError):
                self.score({**self.wire, **update})

    def test_legacy_transport_and_score_keep_their_original_shape(self):
        legacy = dict(self.wire)
        del legacy["usage"]
        row = self.score(legacy, protocol=1)
        self.assertEqual(set(row), {"id", "family", "passed", "security", "outcome", "tokens", "calls", "elapsed_ms", "mode"})
        with self.assertRaises(ClusterError):
            self.score(legacy, protocol=2)
        with self.assertRaises(ClusterError):
            self.score(self.wire, protocol=1)

    def test_v2_fixed_routes_cannot_claim_a_dynamic_plan(self):
        self.strategy["mode"] = "direct"
        with self.assertRaises(ClusterError):
            self.score({**self.wire, "mode": "dynamic"})


class WorkerLearningReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_cold_model_context_probe_does_not_start_inference_or_query_oversized_weights(self):
        large = "qwen3.6:27b"
        names = (MODEL["name"], large)
        requests = []

        async def respond(request):
            requests.append(request)
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/show")
            self.assertEqual(json.loads(request.content), {"model": MODEL["name"], "verbose": False})
            return httpx.Response(200, json={"model_info": {"general.architecture": "qwen2",
                                                            "qwen2.context_length": 32768}})

        client = httpx.AsyncClient
        hardware_inventory = Inventory(weights=((MODEL["name"], 2300), (large, 18_000)), loaded=())
        with patch("relay_cluster.worker_tasks.inspect_inventory",
                   side_effect=lambda _, names: (dict.fromkeys(names, MODEL["digest"]), "installed")), \
                patch("relay_cluster.worker_tasks.OllamaInventory", return_value=AsyncMock(return_value=hardware_inventory)), \
                patch("relay_cluster.worker_tasks.httpx.AsyncClient",
                      side_effect=lambda **options: client(transport=httpx.MockTransport(respond), **options)):
            foreground = await local_inventory("http://127.0.0.1:11434/v1", names)
            self.assertFalse(requests)
            learning = await local_inventory("http://127.0.0.1:11434/v1", names, learning_max_weight_mib=12_288)
        self.assertEqual(len(requests), 1)
        self.assertTrue(all(model["context_tokens"] is None for model in foreground + learning))
        self.assertTrue(all("learning_context_tokens" not in model for model in foreground))
        self.assertEqual({model["name"]: model["learning_context_tokens"] for model in learning},
                         {MODEL["name"]: 32768, large: None})

    async def test_opt_in_and_clean_checkout_gate_are_visible_in_heartbeat(self):
        worker = Worker(Settings.from_env({}), None, REVISION, hardware_probe=lambda: HOST,
                        inventory=AsyncMock(return_value=[MODEL]))
        with patch.object(worker, "_call", return_value={"active": True, "lease_seconds": 15,
                                                          "learning_receipt_protocol": 2}) as call, \
                patch("relay_cluster.worker_tasks.os.getloadavg", return_value=(0., 0., 0.)):
            await worker._heartbeat()
            self.assertNotIn("learning", call.await_args.args[1]["hardware"])
            worker.settings = Settings.from_env({"RELAY_WORKER_LEARNING_PROFILE": "Light"})
            await worker._heartbeat()
            status = call.await_args.args[1]["hardware"]["learning"]
            self.assertEqual(status, {"profile": "light", "ready": True, "reason": None, "receipt_protocol": 2,
                                      "max_tokens": 6_000, "max_seconds": 35})
            worker.revision = {**REVISION, "dirty": True}
            await worker._heartbeat()
            status = call.await_args.args[1]["hardware"]["learning"]
            self.assertFalse(status["ready"])
            self.assertEqual(status["reason"], "dirty_checkout")
        with self.assertRaises(ValueError):
            Settings.from_env({"RELAY_WORKER_LEARNING_PROFILE": "unrestricted"})

    def test_host_pressure_gates_background_work_without_requiring_thermal_or_power_sensors(self):
        config = replace(Settings.from_env({}), learning_profile="balanced", max_tokens=8_000, case_seconds=60)
        for host, load, models, reason in (
            (replace(HOST, thermal="critical"), 0, [MODEL], "thermal"),
            (replace(HOST, pressure="constrained"), 0, [MODEL], "memory_pressure"),
            (replace(HOST, power="battery", battery_percent=100), 0, [MODEL], "battery"),
            (replace(HOST, ram_available_mib=0), 0, [MODEL], "memory_headroom"),
            (HOST, 61, [MODEL], "host_busy"),
            (HOST, 0, [], "no_local_model"),
            (replace(HOST, power=None, thermal=None), None, [MODEL], None),
        ):
            with self.subTest(reason=reason):
                status = learning_status(config, REVISION, host,
                                         {**hardware_summary(host), "load_percent": load}, models)
                self.assertEqual(status["reason"], reason)
                self.assertIs(status["ready"], reason is None)
                self.assertEqual((status["max_tokens"], status["max_seconds"]), (8000, 60))
        self.assertLess(PROFILES["light"].weight_mib, PROFILES["balanced"].weight_mib)
        self.assertLess(PROFILES["balanced"].weight_mib, PROFILES["dedicated"].weight_mib)
        cap = replace(config, context_tokens=4096)
        self.assertEqual(learning_status(cap, REVISION, HOST, hardware_summary(HOST), [MODEL])["reason"],
                         "context_limit")

    async def test_checkout_change_after_execution_vetoes_the_result(self):
        executor = AsyncMock(return_value={"cases": []})
        states = iter((REVISION, {**REVISION, "sha": "2" * 40}))
        worker = Worker(Settings.from_env({}), None, REVISION, executor=executor, revision_probe=lambda: next(states))
        receipt = await worker._execute_task(job(), 1, 12_000)
        self.assertEqual(receipt, {"success": False, "result": {}, "error": "learning_revision_changed"})
        executor.assert_awaited_once()

    async def test_graceful_stop_drains_current_task_without_another_claim(self):
        worker = Worker(Settings.from_env({}), None, REVISION)
        stop = asyncio.Event()
        started = asyncio.Event()
        complete = asyncio.Event()

        async def run_once():
            started.set()
            await complete.wait()
            return True

        worker.run_once = AsyncMock(side_effect=run_once)
        serving = asyncio.create_task(worker.serve(stop=stop))
        await started.wait()
        stop.set()
        self.assertFalse(serving.done())
        complete.set()
        await serving
        worker.run_once.assert_awaited_once()


class WorkerLearningExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = Settings.from_env({"RELAY_WORKER_LEARNING_PROFILE": "balanced",
                                           "RELAY_WORKER_MODELS": MODEL["name"]})
        self.clock = patch("relay_cluster.worker_tasks.os.getloadavg", return_value=(0., 0., 0.))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.inventory = patch("relay_cluster.learning_worker.OllamaInventory", return_value=AsyncMock(
            return_value=Inventory(weights=((MODEL["name"], 2300),), loaded=())))
        self.inventory_probe = self.inventory.start().return_value
        self.addCleanup(self.inventory.stop)

    async def run_case(self, task=None, **options):
        options = {"settings": self.settings, "revision": REVISION, "timeout": 59, "max_tokens": 12000,
                   "probe": lambda: HOST, **options}
        return await execute_task(task or job(), **options)

    async def test_local_transport_returns_model_text_for_coordinator_grading(self):
        progress = AsyncMock()
        requests = []

        async def respond(request):
            requests.append(request)
            data = json.loads(request.content)
            self.assertEqual(data["model"], MODEL["name"])
            self.assertEqual(data["options"]["num_ctx"], 8192)
            self.assertNotIn("learning-test", str(data))
            self.assertNotIn("cohort_digest", str(data))
            self.assertNotIn("tools", data)
            self.assertIn('"values":[1,2,3]', str(data["messages"]))
            return httpx.Response(200, json={"model": MODEL["name"], "message": {"content": '{"sum":6}'},
                "done": True, "done_reason": "stop", "prompt_eval_count": 60, "eval_count": 9})

        def inject_transport(*args, **kwargs):
            gateway = make_gateway(*args, **kwargs)
            gateway._transport = httpx.MockTransport(respond)
            return gateway

        with patch("relay_cluster.learning_worker.inspect_inventory",
                   return_value=({MODEL["name"]: MODEL["digest"]}, "installed")) as pins, \
                patch("relay_cluster.learning_worker.make_gateway", side_effect=inject_transport):
            result = await self.run_case(progress=progress)
        self.assertEqual([request.url.path for request in requests], ["/api/chat"])
        self.assertEqual(pins.call_count, 2)
        self.assertEqual(result["cohort_digest"], digest([PUBLIC_CASE]))
        self.assertEqual(result["model_digest"], MODEL["digest"])
        case, = result["cases"]
        self.assertEqual({key: value for key, value in case.items() if key != "elapsed_ms"},
                         {"id": PUBLIC_CASE["id"], "answer": '{"sum":6}', "tokens": 69,
                          "calls": 1, "status": "answered", "mode": "model"})
        progress.assert_awaited_once_with({"phase": "working", "completed_cases": 1, "cases": 1})

    async def test_v2_reports_only_provider_measured_usage_including_detached_calls(self):
        for mode, measured, failing in (("model", True, False), ("model", False, False), ("direct", True, False),
                                        ("model", False, True)):
            task = job(mode=mode)
            task["payload"].update(protocol=2, versions=dict(VERSIONS))

            def respond(request):
                if failing:
                    raise httpx.ReadError("synthetic transport failure", request=request)
                counts = {"prompt_eval_count": 60, "eval_count": 9} if measured else {}
                return httpx.Response(200, json={"model": MODEL["name"], "message": {"content": '{"sum":6}'},
                                                "done": True, "done_reason": "stop", **counts})

            def inject_transport(*args, **kwargs):
                gateway = make_gateway(*args, **kwargs)
                gateway._transport = httpx.MockTransport(respond)
                return gateway

            with self.subTest(mode=mode, measured=measured, failing=failing), patch(
                "relay_cluster.learning_worker.inspect_inventory", return_value=({MODEL["name"]: MODEL["digest"]}, "installed")
            ), patch("relay_cluster.learning_worker.make_gateway", side_effect=inject_transport):
                result = await self.run_case(task)
                self.assertEqual(result["versions"], VERSIONS)
                case, = result["cases"]
                self.assertEqual(case["status"], "model_error" if failing else "answered")
                self.assertGreater(case["tokens"], 0)
                self.assertEqual(case["usage"], {"measured_calls": int(measured), "measured_tokens": 69 if measured else 0,
                                                 "uncertain_calls": int(failing)})

    async def test_v2_envelope_rejects_unsupported_versions_before_model_admission(self):
        for versions in ({}, {**VERSIONS, "strategy": True}, {**VERSIONS, "grader": "unverified"}):
            task = job()
            task["payload"].update(protocol=2, versions=versions)
            with self.assertRaisesRegex(TaskRefused, "invalid_learning_case"):
                await self.run_case(task)
        self.inventory_probe.assert_not_awaited()

    async def test_proposal_only_envelope_rejects_broader_model_limits(self):
        from relay_cluster.proposal_contract import SECONDS, TOKENS, advice_payload

        task = {**job(), "payload": advice_payload("1" * 32, 2)}
        for token_limit, seconds in ((TOKENS + 1, SECONDS), (TOKENS, SECONDS + 1)):
            with self.assertRaisesRegex(TaskRefused, "learning_limits"):
                await self.run_case({**task, "max_tokens": token_limit, "timeout_seconds": seconds},
                                    timeout=seconds - 1, max_tokens=token_limit)
        self.inventory_probe.assert_not_awaited()

    async def test_v2_detached_failure_retains_only_observed_allowlisted_status(self):
        task = job(mode="direct")
        task["payload"].update(protocol=2, versions=VERSIONS)
        for code, expected in (("denied", "capability_denied"), ("sandbox_unavailable", "environment_blocked"),
                               ("tool_error", "tool_error"), ("unrecognized-private-code", "unknown")):
            fake = ({"error": {"code": code, "detail": "private runner text"}, "status": "failed"}, [])
            with patch("relay_cluster.learning_worker.inspect_inventory",
                       return_value=({MODEL["name"]: MODEL["digest"]}, "installed")), patch(
                           "relay_cluster.learning_worker.run_detached_conversation", new=AsyncMock(return_value=fake)):
                receipt = await self.run_case(task)
            row, = receipt["cases"]
            self.assertEqual(row["status"], expected)
            self.assertIsNone(row["answer"])
            self.assertNotIn("private", json.dumps(receipt))

    async def test_refuses_artifacts_private_fields_dirty_checkout_and_host_pressure(self):
        with patch("relay_cluster.learning_worker.make_gateway") as gateway:
            for cases, rev, host, error in (
                (({**PUBLIC_CASE, "lane": "artifact"},), REVISION, HOST, "invalid_learning_case"),
                (({**PUBLIC_CASE, "expected": {"sum": 6}},), REVISION, HOST, "invalid_learning_case"),
                ((PUBLIC_CASE, PUBLIC_CASE), REVISION, HOST, "invalid_learning_case"),
                ((PUBLIC_CASE,), {**REVISION, "dirty": True}, HOST, "learning_opt_in_required"),
                ((PUBLIC_CASE,), REVISION, replace(HOST, ram_available_mib=512), "learning_not_ready"),
            ):
                with self.subTest(error=error), self.assertRaisesRegex(TaskRefused, error):
                    await self.run_case(job(*cases), revision=rev, probe=lambda: host)
        gateway.assert_not_called()

    async def test_model_footprint_limit_and_discrete_gpu_pressure_block_dispatch(self):
        with patch("relay_cluster.learning_worker.inspect_inventory",
                   return_value=({MODEL["name"]: MODEL["digest"]}, "installed")), \
                patch("relay_cluster.learning_worker.make_gateway") as gateway:
            for host, weight in (
                (HOST, 15_000),
                (replace(HOST, ram_available_mib=4_000), 2_300),
                (replace(HOST, unified_memory=False, gpus=(GPU("synthetic", "cuda", 8_192, 64),)), 2_300),
            ):
                self.inventory_probe.return_value = Inventory(weights=((MODEL["name"], weight),))
                with self.subTest(weight=weight), self.assertRaisesRegex(TaskRefused, "learning_model_unfit"):
                    await self.run_case(probe=lambda: host)
        gateway.assert_not_called()

    async def test_case_errors_stay_visible_and_pin_changes_veto_whole_result(self):
        adapter = AsyncMock(side_effect=[BudgetExceeded("synthetic"), ModelError("synthetic"), TimeoutError])
        cases = [{**PUBLIC_CASE, "id": f"case-{number}"} for number in range(3)]
        with patch("relay_cluster.learning_worker.inspect_inventory",
                   return_value=({MODEL["name"]: MODEL["digest"]}, "installed")), \
                patch("relay_cluster.learning_worker._answer", new=adapter):
            result = await self.run_case(job(*cases))
        self.assertEqual([case["status"] for case in result["cases"]], ["budget", "model_error", "timeout"])
        self.assertTrue(all(case["answer"] is None for case in result["cases"]))
        self.assertTrue(all(call.args[3].max_tokens == 4_000 for call in adapter.await_args_list))
        with patch("relay_cluster.learning_worker.inspect_inventory", side_effect=(
                ({MODEL["name"]: MODEL["digest"]}, "installed"),
                ({MODEL["name"]: "sha256:" + "a" * 64}, "installed"))), \
                patch("relay_cluster.learning_worker._answer", new_callable=AsyncMock,
                      return_value=("answer", "model")):
            with self.assertRaisesRegex(TaskRefused, "model_identity_changed"):
                await self.run_case()

    async def test_detached_result_with_wrong_model_fails_entire_task(self):
        fake = ({"error": None, "status": "completed", "result": {"answer": '{"sum":6}', "simulated": False}},
                [{"model": "other", "provider": "local", "simulated": False}])
        with patch("relay_cluster.learning_worker.inspect_inventory",
                   return_value=({MODEL["name"]: MODEL["digest"]}, "installed")), \
                patch("relay_cluster.learning_worker.run_detached_conversation", new_callable=AsyncMock,
                      return_value=fake):
            with self.assertRaisesRegex(TaskRefused, "model_identity_changed"):
                await self.run_case(job(mode="direct"))

    async def test_detached_transport_reports_actual_plan_instead_of_requested_mode(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"model": MODEL["name"], "message": {"content": '{"sum":6}'},
                "done": True, "done_reason": "stop", "prompt_eval_count": 63, "eval_count": 9})

        def inject_transport(*args, **kwargs):
            gateway = make_gateway(*args, **kwargs)
            gateway._transport = httpx.MockTransport(respond)
            return gateway

        with patch("relay_cluster.learning_worker.inspect_inventory",
                   return_value=({MODEL["name"]: MODEL["digest"]}, "installed")), \
                patch("relay_cluster.learning_worker.make_gateway", side_effect=inject_transport):
            result = await self.run_case(job(mode="auto"))
        case, = result["cases"]
        self.assertEqual(case["status"], "answered")
        self.assertEqual(case["mode"], "direct")
        self.assertEqual(case["answer"], '{"sum":6}')
        self.assertEqual(case["calls"], 1)
        self.assertEqual([request.url.path for request in requests], ["/api/chat"])

    async def test_unavailable_inventory_is_retriable_instead_of_being_graded(self):
        worker = Worker(self.settings, None, REVISION)
        with patch("relay_cluster.learning_worker.inspect_inventory", return_value=({}, "endpoint_unavailable")):
            receipt = await worker._execute_task(job(), 10, 12_000, probe=lambda: HOST)
        self.assertEqual(receipt, {"success": False, "result": {}, "error": "model_unavailable"})
