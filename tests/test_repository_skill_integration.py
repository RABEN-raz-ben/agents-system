"""ASGI and real broker dispatch, with in-process transport and scripted model/sandbox."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from backend.app import create_app
from execution.broker import Broker
from execution.client import BrokerClient
from models.gateway import Gateway
from models.settings import Settings
from scripts.accept_repository_model import REPAIR, seed, snapshot, submit, wait_finished
from tests.test_repository_workflow import InvoiceModel, InvoiceSandbox


class RepositorySkillIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_inspection_and_verified_maintenance_in_same_conversation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = {role + "_TOKEN": role * 12 for role in ("ADMIN", "OPERATOR", "VIEWER")}
            cfg.update(DATA_DIR=str(root / "state"), RELAY_EXECUTION_SOCKET=str(root / "broker.sock"),
                       RELAY_AUTOMATIONS_DISABLED="1", MODEL_PROVIDER="local", MODEL_LOCAL_NAME="invoice-fixture",
                       TASK_TOKENS="56000")
            sandbox, maintenance = InvoiceSandbox(), InvoiceModel()
            broker = Broker(root / "broker", sandbox, None)
            observed_calls = []

            async def in_process(client, project, op, arguments=None):
                observed_calls.append((op, (arguments or {}).get("kind")))
                return broker.dispatch(project, op, arguments or {})

            decisions = iter([{"plan": ["Read pricing and explain its behavior"]},
                              {"action": "read", "path": "pricing.py"},
                              {"action": "report", "paths": ["pricing.py"], "summary": "line_cents adds two inputs.",
                               "gaps": ["No test run requested"]}])
            inspect_goal = "רק תסביר כיצד מחושב המחיר בשורה"
            async def respond(request):
                prompt = json.loads(json.loads(request.content)["messages"][-1]["content"])
                if prompt["task"] != inspect_goal:
                    return await maintenance.respond(request)
                return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(next(decisions))}}],
                                                 "usage": {"prompt_tokens": 32, "completion_tokens": 20}})

            gateway = Gateway(Settings.from_env(cfg), transport=httpx.MockTransport(respond))
            with patch.object(BrokerClient, "call", in_process), patch("backend.app.Gateway.from_env", return_value=gateway):
                app = create_app(cfg)
                async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                        base_url="http://testserver", headers={"Authorization": "Bearer " + cfg["ADMIN_TOKEN"]}) as api:
                    chat = await seed(api)
                    before = await snapshot(api)
                    observed_calls.clear()
                    response = await api.post(chat + "/messages", json={"prompt": inspect_goal, "mode": "repository_inspect"})
                    run_id = response.raise_for_status().json()["id"]
                    inspected = await wait_finished(api, chat + "/runs/" + run_id, timeout=10)
                    self.assertEqual(inspected["status"], "completed", inspected["error"])
                    report = inspected["result"]["context_pack"]
                    self.assertEqual(report["skills"][0]["slug"], "repository-intelligence")
                    self.assertEqual(report["evidence"][0]["path"], "pricing.py")
                    self.assertIn("unit_cents + quantity", report["evidence"][0]["content"])
                    self.assertIn(("repository.explore", "read"), observed_calls)
                    self.assertTrue(all(op in {"probe", "repository.inspect", "repository.explore"}
                                        for op, _ in observed_calls), observed_calls)
                    self.assertFalse(sandbox.failures)
                    repaired = await wait_finished(api, await submit(api, chat, REPAIR), timeout=10)
                    self.assertEqual(repaired["status"], "completed", repaired["error"])
                    pins = repaired["result"]["repository"]["skills"]
                    self.assertEqual({pin["slug"] for pin in pins}, {"repository-intelligence", "autonomous-debugging",
                                                                    "quality-improvement", "feature-engineering"})
                    self.assertEqual(sandbox.failures, [2, 1, 0])
                    self.assertTrue(repaired["result"]["simulated"])
                    self.assertEqual(before, await snapshot(api))
