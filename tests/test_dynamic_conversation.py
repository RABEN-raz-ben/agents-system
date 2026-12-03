"""Exercise the graph through Relay's real conversation store, budget and gateway."""

import asyncio
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from agents import AgentRegistry
from backend.conversation_runs import ConversationRuns
from backend.local_conversation import run_detached_conversation
from memory.store import Store
from models import Gateway, RunBudget
from orchestration.adaptive import AdaptiveRun
from orchestration.planning import EngineLimits
from strategy_contract import DynamicStrategy
from tests.test_adaptive import response
from tools.registry import ToolRegistry


GOAL = "Plan how the museum can label a sound exhibit and describe tactile objects for visitors."


def work(key, role, objective, **extra):
    return {"key": key, "role": role, "objective": objective,
            "reason": "This contribution covers a distinct visitor need.",
            "success": "A concrete proposal follows from the exhibit facts.", **extra}


AUDIO = work("audio", "Sound Exhibit Captioner", "Develop an accessible audio caption")
TACTILE = work("tactile", "Tactile Exhibit Guide", "Describe the shape of the exhibit")
REVIEW = work("review", "Nonvisual Navigation Reviewer", "Inspect both proposals for navigation gaps",
              purpose="review", depends_on=["audio", "tactile"])


def graph(*steps):
    return response(json.dumps({"rationale": "Use exhibit-specific evidence.", "work": steps}))


def gateway(handler):
    async def handle(req):
        payload = json.loads(req.content)
        inputs = payload["messages"][-1]["content"]
        return await handler(payload["messages"][0]["content"], json.loads(inputs), payload)
    return Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=httpx.MockTransport(handle))


class DynamicConversationTests(unittest.IsolatedAsyncioTestCase):
    async def detached(self, handler, goal=GOAL, mode="dynamic", *, strategy=None, max_tokens=24_000):
        return await run_detached_conversation(gateway(handler), goal, mode, RunBudget(max_tokens=max_tokens),
                                               title="Exhibit", read_model_events=True, strategy=strategy)

    async def test_parallel_contributions_join_in_review_then_synthesis(self):
        working = set()
        concurrent = asyncio.Event()

        async def handler(system, data, payload):
            if "Return a JSON object {rationale, work}" in system:
                self.assertEqual(data["task"], GOAL)
                return graph(REVIEW, AUDIO, TACTILE)
            role = data.get("assigned_role")
            if role in {AUDIO["role"], TACTILE["role"]}:
                working.add(role)
                self.assertIn("assignment", data)
                if len(working) == 2:
                    concurrent.set()
                await asyncio.wait_for(concurrent.wait(), 2)
                return response(role)
            if role == REVIEW["role"]:
                self.assertEqual({item["text"] for item in data["dependency_evidence"]}, working)
                return response("Each visitor can follow the exhibit independently.")
            self.assertIn("Resolve discrepancies", system)
            self.assertEqual(len(data["evidence"]), 3)
            return response("Offer a caption and a tactile description near the exhibit.")

        run, calls = await self.detached(handler)
        self.assertEqual(run["status"], "completed", run["error"])
        self.assertEqual(run["plan"]["mode"], "dynamic")
        self.assertEqual([item["node_id"] for item in calls].count("planner"), 1)
        self.assertEqual({step["assigned_role"] for step in run["plan"]["nodes"][:-1]},
                         {AUDIO["role"], TACTILE["role"], REVIEW["role"]})
        self.assertEqual(run["result"]["answer"], "Offer a caption and a tactile description near the exhibit.")
        self.assertEqual(run["usage"]["calls"], 5)

    async def test_failure_replans_once_and_reuses_completed_work(self):
        calls_by_role = []
        optional = work("later", "Caption Editor", "Refine the caption when the audio succeeds",
                        depends_on=["audio"], when={"step": "audio", "outcome": "success"})
        async def handler(system, data, payload):
            if "Return a JSON object {rationale, work}" in system:
                return graph(AUDIO, TACTILE, optional)
            if "one alternate text-only" in system:
                self.assertEqual(data["failed"]["assigned_role"], AUDIO["role"])
                self.assertEqual([row["assigned_role"] for row in data["completed"]], [TACTILE["role"]])
                return response(json.dumps({"objective": "Derive an alternate caption from visitor directions",
                                            "role": "Audible Orientation Editor", "reason": "Caption work needs a new approach.",
                                            "success": "A short alternate caption."}))
            role = data.get("assigned_role")
            calls_by_role.append(role)
            if role == AUDIO["role"]:
                return response(" ")
            if role == "Audible Orientation Editor":
                self.assertIn("failed", data["dependency_outcomes"].values())
                return response("An audible introduction is available.")
            if role:
                return response(role)
            evidence = {item["text"] for item in data["evidence"]}
            self.assertIn(TACTILE["role"], evidence)
            self.assertIn("An audible introduction is available.", evidence)
            return response("Use the audible introduction and the tactile guide.")

        run, calls = await self.detached(handler)
        self.assertEqual(run["status"], "completed", run["error"])
        self.assertEqual(run["plan"]["revision"], 1)
        self.assertEqual(run["steps"]["step-1"]["checkpoint"], {"workflow_outcome": "failed"})
        self.assertEqual(calls_by_role.count(TACTILE["role"]), 1)
        self.assertEqual(calls_by_role.count(AUDIO["role"]), 2)
        self.assertEqual(sum(item["node_id"] == "replanner" for item in calls), 1)
        self.assertEqual(run["steps"]["repair-1"]["attempts"], 1)

    async def test_small_goal_and_invalid_graph_keep_bounded_paths(self):
        async def one(system, data, payload):
            if "Return a JSON object {rationale, work}" in system:
                self.assertEqual(data["max_workers"], 1)
                return graph(work("answer", "Arithmetic Reviewer", "Calculate the result"))
            return response("4")
        strategy = DynamicStrategy(max_agents=1, max_parallel=1, max_replans=0, independent_review=False)
        record, calls = await self.detached(one, "Calculate 2 + 2", strategy=strategy)
        self.assertEqual(record["status"], "completed", record["error"])
        self.assertEqual(len(record["plan"]["nodes"]), 1)
        self.assertEqual([item["node_id"] for item in calls], ["planner", "answer"])

        async def forbidden(system, data, payload):
            if "Return a JSON object {rationale, work}" in system:
                return graph(dict(AUDIO, tools=["file.write"]), TACTILE)
            self.assertNotIn("assignment", data)
            return response("4")
        record, calls = await self.detached(forbidden, "Calculate 2 + 2")
        self.assertEqual(record["status"], "completed", record["error"])
        self.assertEqual(record["plan"]["mode"], "workflow")
        self.assertEqual(record["mode"], "dynamic")
        self.assertEqual(sum(item["node_id"] == "planner" for item in calls), 1)

    async def test_insufficient_budget_never_dispatches_a_model(self):
        async def unexpected(system, data, payload):
            self.fail("An over-budget model call reached the provider")
        record, calls = await self.detached(unexpected, max_tokens=16)
        self.assertEqual(record["status"], "failed")
        self.assertIn(record["error"]["code"], {"budget_exhausted", "model_unavailable"})
        self.assertEqual(record["usage"]["calls"], 0)
        self.assertEqual(calls, [])
        self.assertEqual(record["plan"]["mode"], "direct")

    async def test_stalled_required_dependency_stops(self):
        async def handler(system, data, payload):
            if "Return a JSON object {rationale, work}" in system:
                return graph(AUDIO, REVIEW | {"depends_on": ["audio"]})
            self.assertEqual(data["assigned_role"], AUDIO["role"])
            return response(" ")
        strategy = DynamicStrategy(max_agents=2, max_parallel=1, max_replans=0, independent_review=True)
        record, calls = await self.detached(handler, strategy=strategy)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error"]["code"], "workflow_stalled")
        self.assertFalse(record["resumable"])
        self.assertEqual([item["node_id"] for item in calls], ["planner"])
        self.assertEqual(record["steps"]["step-1"]["attempts"], 2)
        self.assertEqual(record["usage"]["calls"], 3)
        self.assertEqual(record["plan"]["revision"], 0)

    async def test_reopening_running_graph_does_not_repeat_a_checkpoint(self):
        provider_entered = asyncio.Event()
        role_calls = []

        async def handler(system, data, payload):
            if "Return a JSON object {rationale, work}" in system:
                return graph(AUDIO, TACTILE)
            role = data.get("assigned_role")
            if role:
                role_calls.append(role)
            if role == TACTILE["role"] and role_calls.count(role) == 1:
                provider_entered.set()
                await asyncio.Event().wait()
            return response("Offer descriptions near the exhibit.")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / "chat.db"
            limits = EngineLimits()
            strategy = DynamicStrategy(max_parallel=1)
            transport = gateway(handler)

            def runtime(store):
                core = AdaptiveRun(AgentRegistry.load(), transport, ToolRegistry(store, root / "files"),
                                   limits, strategy=strategy)
                return ConversationRuns(store, core, limits)

            with closing(Store(db)) as store:
                worker = runtime(store)
                await worker.start()
                conversation = store.conversations.create_conversation("default", "Exhibit", actor="tester")["id"]
                key = ("default", conversation)
                initial = await worker.submit(*key, GOAL, mode="dynamic", actor="tester")
                await asyncio.wait_for(provider_entered.wait(), 2)
                await worker.close()

            with closing(Store(db)) as reopened:
                record = reopened.conversations.run(*key, initial["id"])
                self.assertEqual(record["status"], "interrupted")
                self.assertEqual(record["mode"], "dynamic")
                self.assertTrue(record["steps"]["step-1"]["checkpoint"])
                again = runtime(reopened)
                await again.start()
                try:
                    await again.resume(*key, initial["id"], actor="tester")
                    async with asyncio.timeout(2):
                        while reopened.conversations.status(*key, initial["id"]) in {"queued", "running"}:
                            await asyncio.sleep(0.01)
                    finished = reopened.conversations.run(*key, initial["id"])
                    self.assertEqual(finished["status"], "completed", finished["error"])
                    self.assertEqual(role_calls.count(AUDIO["role"]), 1)
                    self.assertEqual(role_calls.count(TACTILE["role"]), 2)
                    self.assertEqual(finished["usage"]["uncertain_calls"], 1)
                    self.assertEqual(finished["plan"], record["plan"])
                finally:
                    await again.close()


if __name__ == "__main__":
    unittest.main()
