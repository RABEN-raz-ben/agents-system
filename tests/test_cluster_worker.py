import asyncio
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from models import Gateway
from models.hardware import GPU, Hardware, Inventory, ResidentModel
from relay_cluster.client import CoordinatorClient, CoordinatorDenied, CoordinatorUnavailable, LeaseLost, coordinator_origin
from relay_cluster.contracts import inventory, workload
from relay_cluster.db import ClusterError
from relay_cluster.queue import _check_workflow_checkpoint
from relay_cluster.routing import model_options
from relay_cluster.worker import BASE, Settings, Worker
from relay_cluster.worker_tasks import TaskRefused, execute_task, hardware_summary, local_inventory

TOKEN = "A" * 40
REVISION = {"sha": "1" * 40, "dirty": False}
PIN = {"provider": "local", "name": "qwen2.5:7b", "digest": "sha256:" + "d" * 64}


def task(**fields):
    return dict({"id": "task1", "project": "one", "kind": "fixture", "payload": {"value": 45},
                 "model": None, "lease_token": "B" * 40, "attempt": 1,
                 "timeout_seconds": 5, "max_tokens": 1000, "checkpoint": None}, **fields)


class CoordinatorClientTests(unittest.IsolatedAsyncioTestCase):
    def test_secure_operator_selected_origin(self):
        for good in ("http://127.0.0.1:8020/", "http://[::1]:8080", "https://relay.example.org"):
            self.assertEqual(coordinator_origin(good), good.rstrip("/"))
        for bad in ("http://localhost:8080", "http://192.0.2.10:8080", "https://relay.example.org/path",
                    "https://admin:secret@relay.example.org", "https://relay.example.org?",
                    "https://relay.example.org:0", "http://127.1", "https://relay.example.org\\@192.0.2.1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                coordinator_origin(bad)

    async def test_redirect_does_not_receive_token(self):
        seen = []

        def response(request):
            seen.append(request)
            return httpx.Response(307, headers={"Location": "https://somewhere.example.org/collect"})

        async with CoordinatorClient("https://relay.example.org", "worker_a", TOKEN,
                                     transport=httpx.MockTransport(response)) as client:
            with self.assertRaises(CoordinatorUnavailable):
                await client.call("POST", BASE + "claim", {})
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].headers["X-Relay-Worker"], "worker_a")
        self.assertEqual(seen[0].headers["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(seen[0].url.host, "relay.example.org")

    async def test_distinguishes_denial_stale_and_ambiguous_receipts(self):
        replies = iter((httpx.Response(403, text="private denial"), httpx.Response(409),
                        httpx.Response(200, content=b'{"key": 1, "key": 2}'),
                        httpx.Response(200, content=b" " * 262_145), httpx.Response(429)))
        transport = httpx.MockTransport(lambda _: next(replies))
        async with CoordinatorClient("https://relay.example.org", "worker_a", TOKEN,
                                     transport=transport) as client:
            for error in (CoordinatorDenied, LeaseLost, CoordinatorUnavailable, CoordinatorUnavailable,
                          CoordinatorUnavailable):
                with self.assertRaises(error) as raised:
                    await client.call("POST", BASE + "renew", {})
                self.assertNotIn("private denial", str(raised.exception))

    def test_neutral_settings_exclude_fallback_and_do_not_repr_token(self):
        env = {"RELAY_COORDINATOR_URL": "http://127.0.0.1:8020", "RELAY_WORKER_ID": "worker_a",
               "RELAY_WORKER_TOKEN": TOKEN, "MODEL_FALLBACK": "external", "DATABASE_URL": "postgresql://SECRET"}
        operator = Settings.from_env(env)
        self.assertNotIn(TOKEN, repr(operator))
        self.assertNotIn("SECRET", repr(operator))
        with self.assertRaises(ValueError):
            Settings.from_env({**env, "RELAY_WORKER_MODEL_URL": "http://host.example.org/v1"})
        with self.assertRaises(ValueError):
            Settings.from_env({**env, "RELAY_WORKER_MODELS": "large:cloud"})


class WorkerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = Settings("https://relay.example.org", "worker_a", TOKEN)
        self.hardware = Hardware("Darwin", "arm64", logical_cores=8, ram_total_mib=8192)
        self.calls = []

    async def run_fixture(self, reply, *, execute=execute_task):
        def handle(request):
            action = request.url.path.removeprefix(BASE)
            body = json.loads(request.content)
            self.calls.append((action, body))
            item = reply(action, body)
            return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)

        async with CoordinatorClient(self.settings.coordinator_url, self.settings.worker_id, self.settings.token,
                                     transport=httpx.MockTransport(handle)) as client:
            worker = Worker(self.settings, client, REVISION, hardware_probe=lambda: self.hardware,
                            inventory=AsyncMock(return_value=[PIN]), executor=execute)
            return await worker.run_once()

    async def test_announces_and_finishes_assigned_work(self):
        replies = {"heartbeat": {"active": True, "lease_seconds": 30}, "claim": {"task": task()},
                   "checkpoint": {"ok": True}, "finish": {"ok": True, "status": "succeeded"}}
        executor = AsyncMock(return_value={"value": 45})
        self.assertTrue(await self.run_fixture(lambda action, _: replies[action], execute=executor))
        self.assertGreater(executor.await_args.kwargs["timeout"], 0)
        self.assertLessEqual(executor.await_args.kwargs["timeout"], 4.5)
        self.assertEqual([action for action, _ in self.calls], ["heartbeat", "claim", "checkpoint", "finish"])
        announcement = self.calls[0][1]
        self.assertEqual(announcement["hardware"]["cpu_cores"], 8)
        self.assertEqual(announcement["models"], [PIN])
        finish = self.calls[-1][1]
        self.assertEqual(finish, {"task_id": "task1", "lease_token": "B" * 40,
                                  "success": True, "result": {"value": 45}})

    async def test_stale_lease_before_start_skips_execution(self):
        execute = AsyncMock()
        replies = {"heartbeat": {"active": True, "lease_seconds": 30}, "claim": {"task": task()},
                   "checkpoint": httpx.Response(409)}
        self.assertFalse(await self.run_fixture(lambda action, _: replies[action], execute=execute))
        execute.assert_not_awaited()
        self.assertEqual([action for action, _ in self.calls], ["heartbeat", "claim", "checkpoint"])

    async def test_ambiguous_checkpoint_never_dispatches_task(self):
        execute = AsyncMock()
        replies = {"heartbeat": {"active": True, "lease_seconds": 30}, "claim": {"task": task()},
                   "checkpoint": {}}
        with self.assertRaises(CoordinatorUnavailable):
            await self.run_fixture(lambda action, _: replies[action], execute=execute)
        execute.assert_not_awaited()

    async def test_lost_finish_receipt_retries_exact_same_lease_without_reexecution(self):
        execute = AsyncMock(return_value={"value": 45})
        finishes = []

        def reply(action, body):
            if action == "finish":
                finishes.append(body)
                return httpx.Response(503) if len(finishes) == 1 else {"ok": True, "status": "succeeded"}
            return {"heartbeat": {"active": True, "lease_seconds": 30}, "claim": {"task": task()},
                    "checkpoint": {"ok": True}}[action]

        self.assertTrue(await self.run_fixture(reply, execute=execute))
        execute.assert_awaited_once()
        self.assertEqual(len(finishes), 2)
        self.assertEqual(finishes[0], finishes[1])

    async def test_worker_paused_before_claim(self):
        executor = AsyncMock()
        self.assertFalse(await self.run_fixture(lambda *_: {"active": False, "lease_seconds": 30}, execute=executor))
        executor.assert_not_awaited()
        self.assertEqual(len(self.calls), 1)

    async def test_idle_polling_backs_off_but_completed_work_restores_responsiveness(self):
        worker = Worker(replace(self.settings, poll_seconds=2, idle_poll_seconds=8), None, REVISION)
        worker.run_once = AsyncMock(side_effect=[False, False, False, False, True, False, RuntimeError("stop")])
        with patch("relay_cluster.worker.uniform", return_value=0), patch("relay_cluster.worker.asyncio.sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "stop"):
                await worker.serve()
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 4, 8, 8, .25, 2])

    async def test_lease_loss_cancels_running_work(self):
        running = asyncio.Event()
        cancelled = asyncio.Event()

        async def execute(*_, **__):
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        replies = {"heartbeat": {"active": True, "lease_seconds": 3}, "claim": {"task": task()},
                   "checkpoint": {"ok": True}, "renew": httpx.Response(409)}
        timeout = asyncio.timeout(2)
        async with timeout:
            self.assertFalse(await self.run_fixture(lambda action, _: replies[action], execute=execute))
        self.assertTrue(running.is_set() and cancelled.is_set())
        self.assertNotIn("finish", [action for action, _ in self.calls])


class WorkerExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings("https://relay.example.org", "worker_a", TOKEN, models=(PIN["name"],))

    async def test_model_pin_verified_before_and_after_generation(self):
        provider = AsyncMock()
        provider.generate.return_value = SimpleNamespace(
            text="verified answer", simulated=False, provider="local", model=PIN["name"],
            estimated=False, truncated=False,
        )
        job = task(kind="prompt", model=PIN, payload={"prompt": "Synthetic calculation", "context": ["synthetic"]})
        with patch("relay_cluster.worker_tasks._verify_pin", new_callable=AsyncMock, return_value=True) as check, \
                patch("relay_cluster.worker_tasks.make_gateway", return_value=provider):
            result = await execute_task(job, settings=self.settings, revision=REVISION, timeout=5, max_tokens=1000)
        self.assertEqual(result["answer"], "verified answer")
        self.assertEqual(check.await_count, 2)
        self.assertFalse(provider.generate.await_args.kwargs["allow_external"])
        self.assertEqual(provider.generate.await_args.kwargs["budget"].max_tokens, 1000)
        self.assertNotIn(TOKEN, str(provider.generate.await_args))

    async def test_conflicting_pin_and_unapproved_evaluator_fail_before_execution(self):
        with patch("relay_cluster.worker_tasks._verify_pin", new_callable=AsyncMock, return_value=False), \
                patch("relay_cluster.worker_tasks.make_gateway") as solver:
            with self.assertRaisesRegex(TaskRefused, "model_identity_changed"):
                await execute_task(task(kind="prompt", model=PIN), settings=self.settings, revision=REVISION,
                                   timeout=5, max_tokens=1000)
            solver.assert_not_called()
        with self.assertRaisesRegex(TaskRefused, "evaluator_role_required"):
            await execute_task(task(kind="evaluation"), settings=self.settings, revision=REVISION,
                               timeout=5, max_tokens=1000)

    async def test_workflow_runs_real_relay_dag_with_a_scripted_local_transport(self):
        calls = []

        async def respond(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertNotIn("Authorization", request.headers)
            body = json.loads(request.content)
            self.assertEqual(body["model"], PIN["name"])
            calls.append(body["messages"])
            if "Return one JSON object with mode" in body["messages"][0]["content"]:
                content = json.dumps({"mode": "multi_agent", "rationale": "Separate both analyses", "work": [
                    {"objective": "Describe orchard care", "role": "Growing specialist"},
                    {"objective": "Describe orchard signs", "role": "Editor"},
                ], "acceptance_criteria": []})
            else:
                await asyncio.sleep(.07)
                content = "The synthetic orchard has trees and signs."
            return httpx.Response(200, json={
                "model": PIN["name"],
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20},
            })

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": PIN["name"],
                                   "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1"},
                                   transport=httpx.MockTransport(respond))
        job = task(kind="workflow", model=PIN, payload={"prompt": "Describe orchard care and orchard signs.",
                                                        "mode": "multi_agent"})
        progress = AsyncMock()
        with patch("relay_cluster.worker_tasks._verify_pin", new_callable=AsyncMock, return_value=True) as verify, \
                patch("relay_cluster.worker_tasks.make_gateway", return_value=gateway) as create:
            result = await execute_task(job, settings=replace(self.settings, workflow=True), revision=REVISION,
                                        timeout=5, max_tokens=24_000, progress=progress)
        self.assertEqual(result["answer"], "The synthetic orchard has trees and signs.")
        self.assertEqual(result["execution"], {"requested_mode": "multi_agent", "mode": "multi_agent", "nodes": 3})
        self.assertGreaterEqual(len(calls), 4)
        self.assertEqual(len(calls), result["usage"]["calls"])
        self.assertEqual(verify.await_count, 2)
        create.assert_called_once_with("local", PIN["name"], self.settings.model_url, 5, env={})
        self.assertNotIn(TOKEN, json.dumps(calls))
        checkpoints = [call.args[0] for call in progress.await_args_list]
        self.assertEqual([checkpoint["phase"] for checkpoint in checkpoints], ["planned", "working", "finishing"])
        for checkpoint in checkpoints:
            _check_workflow_checkpoint(job, checkpoint)
        with self.assertRaises(ClusterError):
            _check_workflow_checkpoint(job, {**checkpoints[-1], "answer": "private intermediate output"})

    async def test_workflow_denies_unapproved_mode_and_host_inputs(self):
        job = task(kind="workflow", model=PIN, payload={"prompt": "Approved text", "mode": "repository"})
        with patch("relay_cluster.worker_tasks._verify_pin", new_callable=AsyncMock, return_value=True), \
                patch("relay_cluster.worker_tasks.make_gateway") as create:
            with self.assertRaisesRegex(TaskRefused, "workflow_opt_in_required"):
                await execute_task(job, settings=self.settings, revision=REVISION, timeout=5, max_tokens=5000)
            with self.assertRaisesRegex(TaskRefused, "invalid_workflow"):
                await execute_task(job, settings=replace(self.settings, workflow=True), revision=REVISION,
                                   timeout=5, max_tokens=5000)
            job["payload"].update(mode="direct", path="/private/path")
            with self.assertRaisesRegex(TaskRefused, "invalid_workflow"):
                await execute_task(job, settings=replace(self.settings, workflow=True), revision=REVISION,
                                   timeout=5, max_tokens=5000)
            create.assert_not_called()

    def test_workflow_routing_requires_both_grant_and_advertisement_with_a_pinned_model(self):
        hardware = {"cpu_cores": 8, "ram_mib": 8192, "vram_mib": 0, "os": "Darwin", "arch": "arm64"}
        pending = {"kind": "workflow", "requirements": {}, "payload": {"prompt": "Synthetic", "mode": "specialist"},
                   "max_tokens": 5000}
        profile = {"id": "worker_a", "kinds": ["prompt"], "hardware": hardware,
                   "max_tokens": 6000, "models": [PIN], "revision": REVISION["sha"]}
        self.assertEqual(model_options(pending, profile), [])
        profile["kinds"].append("workflow")
        self.assertEqual(model_options(pending, profile), [])
        hardware["workflow_modes"] = ["specialist"]
        valid, _, _ = inventory(hardware, profile["models"], profile["revision"])
        self.assertEqual(valid["workflow_modes"], ["specialist"])
        self.assertEqual(model_options(pending, profile), [PIN])
        profile["models"] = []
        self.assertEqual(model_options(pending, profile), [])
        for bad in ({"prompt": "Synthetic", "mode": "repository"},
                    {"prompt": "Synthetic", "mode": "direct", "url": "https://example.test"}):
            with self.subTest(bad=bad), self.assertRaises(ClusterError):
                workload("workflow", bad, {})

    async def test_dynamic_controls_send_only_sanitized_aggregate(self):
        settings = replace(self.settings, evaluator=True)
        job = task(kind="evaluation", payload={"profile": "quick", "family_ids": [1], "seed": "private-seed"})
        result = await execute_task(job, settings=settings, revision=REVISION, timeout=5, max_tokens=1000)
        self.assertEqual(result["evidence"], "evaluator_controls")
        self.assertEqual(result["outcomes"], {"pass": 6})
        self.assertEqual(result["calls"], 0)
        self.assertEqual(result["node"], settings.worker_id)
        for key in ("seed", "rows", "expected", "rubric", "oracle_commitment"):
            self.assertNotIn(key, json.dumps(result))

    async def test_inventory_uses_installed_pins_and_catalog_languages(self):
        installed = Inventory(installed=(PIN["name"],), loaded=(ResidentModel(PIN["name"], 4000, None, 4096),),
                              quantizations=((PIN["name"], "Q4_K_M"),))
        available = AsyncMock(return_value=installed)
        with patch("relay_cluster.worker_tasks.inspect_inventory", return_value=({PIN["name"]: PIN["digest"]}, "installed")), \
                patch("relay_cluster.worker_tasks.OllamaInventory", return_value=available):
            result = await local_inventory(self.settings.model_url, self.settings.models)
        self.assertEqual(result[0]["digest"], PIN["digest"])
        self.assertEqual(result[0]["context_tokens"], 4096)
        self.assertEqual(result[0]["languages"], ["en", "he"])
        self.assertEqual(result[0]["quantization"], "Q4_K_M")
        self.assertFalse(result[0]["tools"])

    def test_hardware_uses_available_cores_and_single_device_vram(self):
        profile = Hardware("Linux", "x86_64", logical_cores=32, available_cores=8, ram_total_mib=32768,
                           memory_limit_mib=8192, ram_available_mib=4096,
                           gpus=(GPU("synthetic1", "cuda", 4096, 3072), GPU("synthetic2", "cuda", 2048, 1024)))
        current = hardware_summary(profile)
        self.assertEqual((current["cpu_cores"], current["ram_mib"], current["vram_mib"]), (8, 8192, 4096))
        self.assertEqual(current["available_vram_mib"], 3072)
