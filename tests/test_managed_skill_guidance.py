"""Managed application design through the application broker with a scripted gateway transport."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx
from agents import AgentRegistry
from execution.broker import Broker
from models import Gateway, RunBudget
from models.settings import Settings
from orchestration.application import ApplicationEngineer
from tests.browser.application_fixture import SPEC
from tools.engineering_skills import skill_pin, skill_instructions


class ManagedSkillGuidanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_descriptor_and_gates_under_legacy_and_pinned_guidance(self):
        messages = []
        def respond(request):
            messages.append(json.loads(request.content)["messages"])
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(SPEC)}}],
                                             "usage": {"prompt_tokens": 40, "completion_tokens": 80}})

        gateway = Gateway(Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture"}),
                          transport=httpx.MockTransport(respond))
        goal = "Prepare a Hebrew inventory form, including required-field validation."
        pin = skill_pin("feature-engineering")
        revisions = []
        for guidance in (None, pin):
            with TemporaryDirectory() as temp:
                host = Broker(Path(temp), None, None, managed_apps_only=True)
                class LocalTransport:
                    async def call(self, project, operation, arguments=None):
                        return host.dispatch(project, operation, arguments or {})

                runner = ApplicationEngineer(LocalTransport(), gateway, AgentRegistry.load())
                events = []
                result = await runner.run("default", goal, RunBudget(max_tokens=16000), lambda k,v: events.append((k,v)),
                                          lambda _: None, skill=guidance)
                artifact = result["application"]
                self.assertTrue(result["simulated"])
                self.assertEqual(artifact["tests"]["failed"], 0)
                self.assertGreaterEqual(artifact["tests"]["passed"], 2)
                self.assertEqual(("skill.selected", pin) in events, guidance is not None)
                revisions.append(artifact["candidate_revision"])
        self.assertEqual(*revisions)
        self.assertEqual(messages[0][1], messages[1][1])
        self.assertNotIn(skill_instructions(pin), messages[0][0]["content"])
        self.assertIn(skill_instructions(pin), messages[1][0]["content"])
