"""Exercise application generation and guarded review through Relay and its actual Unix broker."""

from contextlib import asynccontextmanager
from functools import partial
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from execution.broker import Broker
from models import Gateway
from models.settings import Settings
from scripts.accept_repository_model import repository_api, wait_finished
from tests.browser.application_fixture import SPEC


ROOT = "/api/projects/default"
API = ROOT + "/engineering"
CHAT = ROOT + "/conversations"


class ApplicationWorkflowTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def system(self, responses, *, managed_only=False):
        config = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        config.update(MODEL_PROVIDER="local", MODEL_LOCAL_NAME="fixture-model",
                      MODEL_LOCAL_URL="http://127.0.0.1:11434/v1", MODEL_FALLBACK="",
                      TASK_TOKENS="32000", RELAY_AUTOMATIONS_DISABLED="1")
        observed = []
        def reply(request):
            observed.append(json.loads(json.loads(request.content)["messages"][-1]["content"]))
            spec = responses[len(observed) - 1]
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(spec)}}],
                                             "usage": {"prompt_tokens": 50, "completion_tokens": 300}})
        gateway = Gateway(Settings.from_env(config), transport=httpx.MockTransport(reply))
        with TemporaryDirectory() as temp, patch("backend.app.Gateway.from_env", return_value=gateway):
            factory = partial(Broker, managed_apps_only=managed_only)
            async with repository_api(Path(temp), None, config, broker_factory=factory) as client:
                yield client, observed, {k: {"Authorization": "Bearer " + config[k + "_TOKEN"]}
                                         for k in ("ADMIN", "OPERATOR", "VIEWER")}

    async def submit(self, client, chat, goal):
        job = (await client.post(chat + "/messages", json={"mode": "application", "prompt": goal})).raise_for_status().json()
        run = await wait_finished(client, chat + "/runs/" + job["id"], timeout=15)
        self.assertEqual(run["strategy"], "application")
        return run

    async def test_invalid_design_repair_followup_and_exact_admin_approval(self):
        next_spec = dict(SPEC, fields=[*SPEC["fields"], {"key": "location", "label": "מיקום", "type": "text", "required": False}])
        async with self.system([{"bad": True}, SPEC, dict(SPEC, resource="different_name"), next_spec]) as (client, observed, roles):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Equipment"})).raise_for_status().json()["id"]
            row = await self.submit(client, chat, "Create the equipment inventory.")
            self.assertEqual(row["status"], "completed", row["error"])
            proposal = row["result"]["application"]
            self.assertTrue(row["result"]["simulated"])
            self.assertEqual(len(proposal["provenance"]), 2)
            self.assertTrue(all(p["simulated"] for p in proposal["provenance"]))
            self.assertEqual(observed[1]["validation_error"], "invalid_spec")
            args = {k: proposal[k] for k in ("base_revision", "candidate_revision")}
            body = {"operation": "application.adopt", "arguments": args}
            self.assertEqual((await client.post(API + "/approval", json=body, headers=roles["OPERATOR"])).status_code, 403)
            self.assertEqual((await client.post(API + "/actions", json=body)).status_code, 403)
            review = (await client.post(API + "/approval", json=body)).raise_for_status().json()
            self.assertEqual(review["review"]["spec"]["resource"], SPEC["resource"])
            body["approval"] = review["approval"]
            adopted = (await client.post(API + "/actions", json=body)).raise_for_status().json()["revision"]
            self.assertEqual(adopted, args["candidate_revision"])
            self.assertEqual((await client.post(API + "/actions", json=body)).status_code, 403)
            self.assertEqual((await client.post(API + "/actions", json={"operation": "application.propose",
                                                                        "arguments": {}})).status_code, 422)
            row = await self.submit(client, chat, "Add an optional equipment location.")
            self.assertEqual(row["status"], "completed", row["error"])
            self.assertEqual(observed[2]["approved_application"], review["review"]["spec"])
            self.assertEqual(observed[3]["validation_error"], "incompatible_migration")
            result = row["result"]["application"]
            self.assertEqual(result["base_revision"], adopted)
            self.assertNotEqual(result["candidate_revision"], adopted)
            detail = (await client.post(API + "/actions", json={"operation": "application.inspect",
                                                                "arguments": {}})).raise_for_status().json()
            self.assertEqual(detail["revision"], adopted)
            self.assertNotIn("credentials", detail)

    def test_broker_intent_recognizes_action_without_executing_advice_or_quoted_examples(self):
        from backend.strategy_routing import broker_strategy, continues_project_work
        for prompt, expected in (("Create a private inventory tracker", "application"),
                                 ("Build a static website for the workshop", "engineering"),
                                 ("Fix the import bug in this repository", "repository"),
                                 ("תקן את הבדיקה במאגר הקוד הזה", "repository"),
                                 ("Explain how to create a website", None),
                                 ("Create a website plan", None),
                                 ("Build a local demo. Create an index.html file for it.", "engineering"),
                                 ("צור קובץ `index.html` לחנות מקומית.", "engineering"),
                                 ("בנה דמו קטן של חנות חשמל בעברית. צור קובץ index.html", "engineering"),
                                 ("Create index.html but don't create a file.", None),
                                 ("צור קובץ index.html, אבל אל תיצור את הקובץ.", None),
                                 ("בנה דמו חנות בעברית. כתוב דוגמה ל-index.html.", None),
                                 ("Build a local demo. Do not create any files. Create index.html as an example.", None),
                                 ("Give me advice. Create index.html is the request I received.", None),
                                 ('Build a local demo. The note says "Create index.html".', None),
                                 ("Build a local demo. Create ../../index.html.", None),
                                 ("Please summarize: Build a static website", None),
                                 ("Fix the bug in this repo, but do not edit any files", None)):
            self.assertEqual(broker_strategy(prompt), expected, prompt)
        self.assertTrue(continues_project_work("Add an equipment field"))
        self.assertFalse(continues_project_work("Add 12 and 24"))

    async def test_automatic_managed_request_uses_discovered_strategy_and_keeps_adoption_pending(self):
        async with self.system([SPEC, SPEC], managed_only=True) as (client, observed, _):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Inventory"})).json()["id"]
            job = (await client.post(chat + "/messages", json={"prompt": "בנה לי מערכת ניהול מלאי", "strength": "weak"})).raise_for_status().json()
            run = await wait_finished(client, chat + "/runs/" + job["id"], timeout=15)
            self.assertEqual((run["strategy"], run["status"], run["strength"]), ("application", "completed", "weak"))
            self.assertEqual(len(observed), 1)
            inspected = (await client.post(API + "/actions", json={"operation":"application.inspect","arguments":{}})).json()
            self.assertIsNone(inspected["revision"])
            self.assertEqual(len(inspected["candidates"]), 1)
            more = (await client.post(chat + "/messages", json={"prompt": "Add an equipment field"})).raise_for_status().json()
            followup = await wait_finished(client, chat + "/runs/" + more["id"], timeout=15)
            self.assertEqual((followup["strategy"], followup["status"]), ("application", "completed"))

    async def test_failed_generation_never_stages_or_activates_a_candidate(self):
        async with self.system([{}, {}]) as (client, observed, _):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Incomplete design"})).json()["id"]
            run = await self.submit(client, chat, "Create a typed equipment application.")
            self.assertEqual(run["status"], "failed")
            self.assertEqual(len(observed), 2)
            result = (await client.post(API + "/actions", json={"operation": "application.inspect", "arguments": {}})).json()
            self.assertIsNone(result["revision"])
            self.assertEqual(result["candidates"], [])
            self.assertEqual(result["status"], "stopped")

    async def test_restricted_broker_advertises_only_supported_engine_before_generation(self):
        async with self.system([SPEC], managed_only=True) as (client, observed, _):
            features = (await client.get("/api/session")).raise_for_status().json()["features"]
            self.assertTrue(features["application"])
            self.assertTrue(all(not features[name] for name in ("engineering", "repository", "development")))
            catalog = (await client.get("/api/extensions")).raise_for_status().json()["execution_strategies"]
            self.assertEqual({s["id"] for s in catalog}, {"task_graph", "conversation_plan", "application"})
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Restricted broker"})).json()["id"]
            for mode in ("engineering", "repository"):
                denied = await client.post(chat + "/messages", json={"prompt": "Inspect this project.", "mode": mode})
                self.assertEqual(denied.status_code, 403)
            self.assertEqual(observed, [])
            run = await self.submit(client, chat, "Create an equipment inventory.")
            self.assertEqual(run["status"], "completed", run["error"])

    async def test_goal_chooses_managed_workflow_under_same_project_permissions(self):
        async with self.system([SPEC], managed_only=True) as (client, observed, roles):
            chat = CHAT + "/" + (await client.post(CHAT, json={"title": "Goals"})).raise_for_status().json()["id"]
            for goal in ("Please build a responsive website for a cafe", "תקן באג במאגר"):
                denied = await client.post(chat + "/messages", json={"prompt": goal})
                self.assertEqual(denied.status_code, 403)
            goal = {"prompt": "בנה אפליקציה לניהול ציוד"}
            self.assertEqual((await client.post(chat + "/messages", headers=roles["VIEWER"], json=goal)).status_code, 403)
            self.assertEqual(observed, [])
            job = (await client.post(chat + "/messages", json=goal)).raise_for_status().json()
            run = await wait_finished(client, chat + "/runs/" + job["id"], timeout=15)
            self.assertEqual((run["strategy"], run["status"]), ("application", "completed"))
            self.assertTrue(run["result"]["simulated"])
            self.assertIn("candidate_revision", run["result"]["application"])
            self.assertEqual(len(observed), 1)

    def test_explicit_delivery_intent_keeps_discussion_and_overrides_in_chat(self):
        from orchestration.delivery_intent import delivery_mode

        for goal, mode in [
                ("Create a database-backed CRM application", "application"),
                ("Add a field to the existing app", "application"), ("צור לי אתר קטן", "engineering"),
                ("Build an offline website", "engineering"), ("Fix a bug in the repository", "repository"),
                ("How can I build a website?", "auto"), ("Explain this: build an app", "auto"),
                ("The document says: fix a bug in the repository", "auto"), ("Please build a websiteplan", "auto")]:
            self.assertEqual(delivery_mode("auto", goal), mode)
            self.assertEqual(delivery_mode("direct", goal), "direct")
