import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from agents import AgentRegistry
from backend.conversation_runs import ConversationRuns
from memory.conversations import ConversationConflict
from memory.store import SCHEMA, SCHEMA_VERSION, Store
from models import ProviderUnavailable
from models.budget import Usage
from orchestration import EngineBusy, EngineLimits
from orchestration.goals import Criterion, GoalPlan, Step
from tools.engineering_skills import PackageError, skill_instructions, skill_pin
from scripts.archive import DATABASE, MANIFEST, backup, restore, verify


class ConversationStorageTests(unittest.TestCase):
    def test_only_an_accepted_send_clears_failed_messages_in_its_own_chat(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            chat, other = [repo.create_conversation("default", title, actor="operator")["id"]
                           for title in ("Current", "Other")]
            def send(conversation, prompt, **kwargs):
                return repo.create_run("default", conversation, prompt, "auto", 100, actor="operator", **kwargs)["id"]

            earlier = send(chat, "Earlier")
            repo.start(earlier)
            repo.finish(earlier, "completed", result={"answer": "Saved answer"})
            for conversation in (chat, other):
                failed = send(conversation, "Try this")
                repo.finish(failed, "failed", error={"code": "unavailable", "retryable": False})
            with self.assertRaises(KeyError):
                # A malformed internal plan fails after inserting the replacement turn.
                send(chat, "Rejected", plan={"strategy": "research"})
            def transcript(conversation):
                return [msg["content"] for msg in repo.conversation("default", conversation)["messages"]]

            self.assertEqual(transcript(chat), ["Earlier", "Saved answer", "Try this"])
            send(chat, "Try this")
            self.assertEqual(transcript(chat), ["Earlier", "Saved answer", "Try this"])
            self.assertEqual(transcript(other), ["Try this"])

    def test_interrupted_memory_run_keeps_original_guidance_revision(self):
        with closing(Store(":memory:")) as store:
            chats = store.conversations
            chat = chats.create_conversation("default", "Memory", actor="operator")["id"]
            run = chats.create_run("default", chat, "Recall the decision", "direct", 400, actor="operator")["id"]
            original = dict(skill_pin("learning-memory"), digest="0" * 64)
            chats.start(run)
            self.assertEqual(chats.bind_engineering_skill(run, original), original)
            chats.finish(run, "interrupted")
            chats.resume("default", chat, run, actor="operator")
            chats.start(run)
            saved = chats.bind_engineering_skill(run, skill_pin("learning-memory"))
            self.assertEqual(saved, original)
            with self.assertRaises(PackageError):
                skill_instructions(saved)
            events = chats.events("default", chat, run)
            self.assertEqual([e["detail"] for e in events if e["kind"] == "skill.selected"], [original])

    def test_old_schema_upgrade_and_archive_preserves_original_for_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "previous"
            path.mkdir()
            (path / "workspace").mkdir()
            with closing(sqlite3.connect(path / DATABASE)) as connection:
                connection.executescript(SCHEMA.read_text() + "\nPRAGMA user_version=1;")
                connection.execute(
                    "INSERT INTO tasks VALUES('prior','legacy','question','completed',?,NULL,'{}','A','B')",
                    (json.dumps("exact answer"),))
                connection.commit()
            with self.assertRaisesRegex(ValueError, "Start the current workbench"):
                Store(path / DATABASE, allow_schema_upgrade=False)
            snapshot = root / "snapshot"
            restored = root / "restored"
            self.assertEqual(backup(path, snapshot)["schema"], 1)
            self.assertEqual(verify(snapshot)["schema"], 1)
            self.assertEqual(restore(snapshot, restored)["schema"], 1)
            with closing(Store(restored / DATABASE)) as upgraded:
                self.assertEqual(upgraded.task("prior")["result"], "exact answer")
                self.assertEqual(upgraded.conversations.project("legacy")["created_at"], "A")
                conversation = upgraded.conversations.create_conversation("legacy", "Discussion", actor="operator")
                new_run = upgraded.conversations.create_run("legacy", conversation["id"], "New turn", "direct", 100,
                                                            actor="operator")
                upgraded.conversations.start(new_run["id"])
                upgraded.conversations.finish(new_run["id"], "completed", result={"answer": "Exact. 1234"})
            with closing(sqlite3.connect(path / DATABASE)) as original:
                self.assertEqual(original.execute("PRAGMA user_version").fetchone()[0], 1)
            next_archive = root / "next"
            self.assertEqual(backup(restored, next_archive)["schema"], SCHEMA_VERSION)
            destination = root / "round-trip"
            restore(next_archive, destination)
            with closing(Store(destination / DATABASE)) as upgraded:
                self.assertEqual(upgraded.conversations.run("legacy", conversation["id"], new_run["id"])["result"],
                                 {"answer": "Exact. 1234"})
            manifest = next_archive / MANIFEST
            metadata = json.loads(manifest.read_text())
            manifest.write_text(json.dumps({**metadata, "schema": 1}))
            with self.assertRaisesRegex(ValueError, "manifest schema mismatch"):
                verify(next_archive)

    def test_interrupted_answer_replays_once_and_resumes_from_a_clean_cursor(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            conversation = repo.create_conversation("default", "Chat", actor="operator")["id"]
            key = ("default", conversation)
            run_id = repo.create_run(*key, "Hello", "direct", 100, actor="operator")["id"]
            repo.start(run_id)
            repo.event(run_id, "answer_delta", {"text": "א"})
            repo.event(run_id, "answer_delta", {"text": " ב"})
            repo.finish(run_id, "interrupted")
            run = repo.conversation(*key)["runs"][0]
            self.assertEqual(run["partial_answer"], "א ב")
            replay = repo.events(*key, run_id, after=run["answer_cursor"])
            self.assertEqual([event["kind"] for event in replay], ["run.status"])
            resumed = repo.resume(*key, run_id, actor="operator")
            self.assertGreater(resumed["answer_cursor"], run["answer_cursor"])
            self.assertFalse(resumed.get("partial_answer"))
            repo.start(run_id)
            repo.event(run_id, "answer_delta", {"text": "חדש"})
            self.assertEqual(repo.run(*key, run_id)["partial_answer"], "חדש")
            repo.finish(run_id, "completed", result={"answer": "חדש"})
            transcript = repo.conversation(*key)
            self.assertNotIn("partial_answer", transcript["runs"][0])
            self.assertEqual([msg["content"] for msg in transcript["messages"]], ["Hello", "חדש"])

    def test_project_scope_paging_and_legacy_project_discovery(self):
        with closing(Store(":memory:")) as store:
            repo = store.conversations
            store.create_task("new-run", "legacy", "Legacy task")
            self.assertEqual(repo.project("legacy")["id"], "legacy")
            repo.create_project("other", "Other", actor="operator")
            self.assertEqual([item["id"] for item in repo.projects(after="default", limit=1)], ["legacy"])
            first = repo.create_conversation("legacy", "א", actor="operator")
            second = repo.create_conversation("legacy", "ב", actor="operator")
            self.assertEqual(repo.conversations("legacy", limit=1), [second])
            self.assertEqual(repo.conversations("legacy", before=second["id"]), [first])
            with self.assertRaises(KeyError):
                repo.conversations("other", before=first["id"])
            run_id = repo.create_run("legacy", first["id"], "Ask", "auto", 100, actor="operator")["id"]
            with self.assertRaises(KeyError):
                repo.run("other", first["id"], run_id)
            with self.assertRaises(KeyError):
                repo.events("legacy", second["id"], run_id)


class _Fixture:
    def __init__(self, controller, *, workflow=False):
        self.registry = AgentRegistry.load()
        self.controller = controller
        self.prepared = 0
        self.executed = []
        if workflow:
            self.plan = GoalPlan("workflow", "fixture", (
                Step("step-1", "research", "Extract evidence", (), (), "specialist"),
                Step("step-2", "quality_assurance", "Check evidence", ("step-1",), (), "specialist"),
                Step("synthesis", "manager", "Prepare answer", ("step-1", "step-2"), (), "synthesis"),
            ), (Criterion("criterion-1", "Keep the exact amount"),))
        else:
            self.plan = GoalPlan("direct", "fixture", (Step("answer", "manager", "Answer", (), (), "answer"),), ())

    async def prepare(self, goal, context, mode, budget, emit):
        self.prepared += 1
        return self.plan

    async def execute_step(self, step, *, goal, context, prior, budget, **kwargs):
        self.executed.append((step.id, goal, context, prior))
        estimate = Usage(9, 6, budget.cost)
        budget.reserve(estimate)
        actual = None
        try:
            await self.controller(step)
            actual = Usage(6, 4, budget.cost)
            if step.kind == "specialist":
                return {"finding": "1,024"}
            return {"answer": "Exact amount: 1,024", "verification": {"status": "verified"}, "simulated": True}
        finally:
            budget.settle(estimate, actual)


async def _no_wait(step):
    return None


class ConversationRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / DATABASE
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.repo = self.store.conversations
        self.project = "default"
        self.conversation = self.repo.create_conversation(self.project, "Thread", actor="operator")["id"]
        self.key = self.project, self.conversation

    async def service(self, fixture, limits=None):
        service = ConversationRuns(self.store, fixture, limits or EngineLimits(max_tokens=100))
        await service.start()
        self.addAsyncCleanup(service.close)
        return service

    async def wait(self, service, run_id):
        job = service._jobs.get(run_id)
        if job is not None:
            await asyncio.wait_for(asyncio.shield(job.task), 3)
        return self.repo.run(*self.key, run_id)

    async def test_engineering_selection_projects_only_metadata_and_pins_result(self):
        import httpx
        from models.gateway import Gateway
        from models.settings import Settings
        from tools.engineering_skills import skill_instructions, skill_pin

        requests = []
        selection = ['{"slug":"performance-engineering"}', 'insufficient samples',
                     '{"slug":null}', '{"slug":"../unknown"}']

        def respond(request):
            messages = json.loads(request.content)["messages"]
            requests.append(messages)
            return httpx.Response(200, json={"choices": [{"message": {"content": selection.pop(0)}}],
                                             "usage": {"prompt_tokens": 30, "completion_tokens": 8}})

        runner = _Fixture(_no_wait)
        runner.gateway = Gateway(Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture"}),
                                 transport=httpx.MockTransport(respond))
        service = await self.service(runner, EngineLimits(max_tokens=16000))

        async def consult(prompt):
            run = await service.submit(*self.key, prompt, mode="engineering_consult",
                                       engineering_skill="auto", actor="operator")
            return await self.wait(service, run["id"])

        completed = await consult("למה זמן התגובה התארך?")
        self.assertEqual(completed["status"], "completed", completed["error"])
        pin = skill_pin("performance-engineering")
        self.assertEqual(completed["result"]["engineering_skill"], pin)
        self.assertEqual(completed["result"]["verification"], "advisory")
        self.assertEqual(completed["usage"]["calls"], 2)
        self.assertTrue(completed["result"]["simulated"])
        self.assertNotIn(skill_instructions(pin), str(requests[0]))
        self.assertIn(skill_instructions(pin), requests[1][0]["content"])
        self.assertIn("project.insights", requests[1][1]["content"])
        abstained = await consult("Which day follows Monday?")
        self.assertEqual(abstained["result"]["verification"], "needs_clarification")
        rejected = await consult("Try another specialty")
        self.assertEqual(rejected["status"], "failed")
        self.assertEqual(rejected["error"]["code"], "verification_failed")
        self.assertFalse(selection)

    async def test_interrupt_resume_reuses_checkpoints_and_keeps_cumulative_budget(self):
        reached = asyncio.Event()
        stalled = asyncio.Event()

        async def interrupt_at_review(step):
            if step.id == "step-2":
                reached.set()
                await stalled.wait()

        initial = _Fixture(interrupt_at_review, workflow=True)
        scheduler = await self.service(initial)
        started = await scheduler.submit(*self.key, "Compute the exact amount", mode="workflow", actor="operator")
        run_id = started["id"]
        await asyncio.wait_for(reached.wait(), 3)
        await scheduler.close()
        stopped = self.repo.run(*self.key, run_id)
        self.assertEqual(stopped["status"], "interrupted")
        self.assertEqual(stopped["steps"]["step-1"]["checkpoint"], {"finding": "1,024"})
        self.assertIsNone(stopped["steps"]["step-2"]["checkpoint"])
        self.assertEqual(stopped["usage"]["total_tokens"], 25)

        recovery = _Fixture(_no_wait, workflow=True)
        resumed = await self.service(recovery)
        resumed_id = (await resumed.resume(*self.key, run_id, actor="operator"))["id"]
        self.assertEqual(resumed_id, run_id)
        finished = await self.wait(resumed, run_id)
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(recovery.prepared, 0)
        self.assertEqual([step[0] for step in recovery.executed], ["step-2", "synthesis"])
        self.assertEqual(recovery.executed[0][3], {"step-1": {"finding": "1,024"}})
        self.assertEqual(finished["usage"]["total_tokens"], 45)
        self.assertEqual(finished["usage"]["calls"], 4)
        messages = self.repo.conversation(*self.key)["messages"]
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
        self.assertEqual(messages[-1]["content"], "Exact amount: 1,024")
        events = self.repo.events(*self.key, run_id)
        self.assertEqual([entry["kind"] for entry in events].count("run.planned"), 1)
        self.assertEqual(self.repo.events(*self.key, run_id, after=events[-2]["id"]), [events[-1]])

    async def test_hard_exit_charges_lost_provider_reservation(self):
        run = self.repo.create_run(*self.key, "Finish", "direct", 25, actor="operator")
        child = """
import os, sys
from backend.conversation_runs import DurableBudget
from memory.store import Store
from models.budget import Usage
from orchestration import EngineLimits
from decimal import Decimal
repo = Store(sys.argv[1]).conversations
record = repo.run("default", sys.argv[2], sys.argv[3])
repo.start(record["id"])
budget = DurableBudget(record, EngineLimits(), lambda usage: repo.set_usage(record["id"], usage))
budget.reserve(Usage(12, 8, Decimal(0)))
os._exit(0)
"""
        output = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", child, str(self.db_path),
                                                          self.conversation, run["id"]],
                                         check=True, capture_output=True, timeout=8)
        self.assertEqual(output.returncode, 0)
        recovered = await self.service(_Fixture(_no_wait))
        stopped = self.repo.run(*self.key, run["id"])
        self.assertEqual(stopped["status"], "interrupted")
        self.assertEqual(stopped["usage"]["uncertain_calls"], 1)
        self.assertEqual(stopped["usage"]["total_tokens"], 20)
        self.assertEqual(stopped["usage"]["reserved_tokens"], 0)
        await recovered.resume(*self.key, run["id"], actor="operator")
        outcome = await self.wait(recovered, run["id"])
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["error"]["code"], "budget_exhausted")
        self.assertFalse(outcome["resumable"])
        self.assertEqual(outcome["usage"]["total_tokens"], 20)

    async def test_retries_are_bounded_and_failed_turn_can_have_a_followup(self):
        async def failing(step):
            raise ProviderUnavailable("provider diagnostics are private")

        service = await self.service(_Fixture(failing))
        run = await service.submit(*self.key, "Needs a route", actor="operator")
        initial = await self.wait(service, run["id"])
        self.assertEqual(initial["error"]["code"], "model_unavailable")
        self.assertNotIn("diagnostics", initial["error"]["message"])
        self.assertEqual(initial["steps"]["answer"]["attempts"], 2)
        self.assertTrue(initial["resumable"])
        await service.resume(*self.key, run["id"], actor="operator")
        terminal = await self.wait(service, run["id"])
        self.assertEqual(terminal["error"]["code"], "attempt_limit")
        self.assertEqual(terminal["steps"]["answer"]["attempts"], 4)
        self.assertFalse(terminal["resumable"])
        self.assertEqual(terminal["usage"]["uncertain_calls"], 4)
        with self.assertRaises(ConversationConflict):
            await service.resume(*self.key, run["id"], actor="operator")
        fixed = _Fixture(_no_wait)
        service.orchestrator = fixed
        failed_message = self.repo.conversation(*self.key)["messages"][0]
        self.assertEqual(failed_message["content"], "Needs a route")
        following = await service.submit(*self.key, "Follow up", actor="operator")
        await self.wait(service, following["id"])
        self.assertEqual(fixed.executed[0][2], [])
        page = self.repo.conversation(*self.key, limit=2)
        self.assertEqual([item["content"] for item in page["messages"]], ["Follow up", "Exact amount: 1,024"])
        self.assertGreater(page["messages"][0]["id"], failed_message["id"])
        self.assertIsNone(page["next_cursor"])
        self.assertEqual([item["id"] for item in page["runs"]], [following["id"]])
        self.assertEqual(self.repo.run(*self.key, run["id"])["usage"], terminal["usage"])

    async def test_queued_cancellation_releases_capacity_and_blocks_old_resume(self):
        held = asyncio.Event()
        release = asyncio.Event()

        async def block(step):
            held.set()
            await release.wait()

        service = await self.service(_Fixture(block), EngineLimits(max_active=1, max_queued=1, max_tokens=100))
        first = await service.submit(*self.key, "Running now", actor="operator")
        await asyncio.wait_for(held.wait(), 3)
        with self.assertRaises(ConversationConflict):
            await service.submit(*self.key, "Concurrent turn", actor="operator")
        other = self.repo.create_conversation("default", "Other", actor="operator")["id"]
        second = await service.submit("default", other, "Waiting", actor="operator")
        with self.assertRaises(EngineBusy):
            await service.submit("default", other, "Queue is full", actor="operator")
        self.assertEqual(await service.queue_status(), {"ready": True, "running": 1, "queued": 1})
        cancelled = await service.cancel("default", other, second["id"], actor="operator")
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertTrue(cancelled["resumable"])
        third = await service.submit("default", other, "Next turn", actor="operator")
        self.assertFalse(self.repo.run("default", other, second["id"])["resumable"])
        release.set()
        await self.wait(service, first["id"])
        other_job = service._jobs.get(third["id"])
        if other_job:
            await asyncio.wait_for(asyncio.shield(other_job.task), 3)
        self.assertEqual(self.repo.status("default", other, third["id"]), "completed")
