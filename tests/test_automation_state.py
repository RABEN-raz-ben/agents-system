"""Automation queue, recovery and worker tests using a controlled clock and local callbacks."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import patch

from automation.runner import AutomationRunner
from automation.state import MAX_QUEUE, AutomationError, AutomationStore
from automation.triggers import stamp
from memory.store import Store


T0 = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)


def later(seconds):
    return T0 + timedelta(seconds=seconds)


def spec(*, title="Local workflow", trigger=None, steps=None, misfire="latest", expires_at=None,
         timeout=60, attempts=2):
    return {
        "title": title,
        "trigger": trigger or {"kind": "once", "at": stamp(later(300))},
        "steps": steps or [{"id": "a", "action": "test.read", "arguments": {}, "replay_safe": True}],
        "budget": {"max_tokens": 0, "timeout_seconds": timeout, "max_steps": 8,
                   "max_cost_usd": 0, "max_attempts": attempts},
        "misfire": misfire,
        "expires_at": expires_at,
        "grants": [],
    }


def interval(seconds=60):
    return {"kind": "interval", "anchor": stamp(later(1)), "seconds": seconds}


class AutomationStateTests(unittest.TestCase):
    def setUp(self):
        self.database = Store(":memory:")
        self.addCleanup(self.database.close)
        self.state = AutomationStore(self.database)
        self.state.set_global(True, "admin", T0)

    def make(self, project="default", **settings):
        return self.state.create(project, spec(**settings), "admin", T0)

    def run_step(self, run, position=0, *, at=T0, result=None):
        self.assertTrue(self.state.begin_step(run["id"], position, at))
        self.state.complete_step(run["id"], position, at, result=result or {"ok": True})

    def test_clock_jump_coalesces_missed_slots_and_backward_jump_does_not_replay(self):
        record = self.make(trigger=interval())
        self.state.enqueue_due(later(181))
        self.state.enqueue_due(later(181))
        self.state.enqueue_due(later(11))
        runs = self.state.runs("default")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["scheduled_for"], stamp(later(181)))
        self.assertEqual(self.state.get("default", record["id"])["next_due"], stamp(later(241)))
        self.state.claim(later(181), max_active=2)
        self.run_step(runs[0], at=later(181))
        self.state.complete(runs[0]["id"], later(182))
        self.state.enqueue_due(later(181))
        self.assertEqual(len(self.state.runs("default")), 1)

    def test_late_skip_and_overlap_miss_have_receipts(self):
        self.make(trigger=interval(), misfire="skip")
        self.state.enqueue_due(later(45))
        late, = self.state.runs("default")
        self.assertEqual((late["status"], late["error"]["code"]), ("skipped", "misfire"))
        self.state.enqueue_due(later(61))
        active = self.state.claim(later(61), max_active=2)
        self.state.enqueue_due(later(121))
        first = self.state.runs("default")[0]
        self.assertEqual((first["status"], first["error"]["code"]), ("skipped", "overlap"))
        self.assertIsNone(self.state.claim(later(121), max_active=2))
        self.assertEqual(active["status"], "running")

    def test_concurrent_manual_requests_are_deduplicated_and_scoped(self):
        schedule = self.make()["id"]
        self.database.conversations.create_project("other", "Other", actor="operator")

        def deliver(_):
            return self.state.manual("default", schedule, T0, idempotency_key="request-123456")["id"]

        with ThreadPoolExecutor(max_workers=3) as pool:
            runs = list(pool.map(deliver, range(12)))
        self.assertEqual(len(set(runs)), 1)
        self.assertEqual(len(self.state.runs("default")), 1)
        self.assertEqual(self.state.runs("other"), [])
        with self.assertRaises(KeyError):
            self.state.run("other", runs[0])
        with self.assertRaisesRegex(AutomationError, "already active"):
            self.state.manual("default", schedule, T0, idempotency_key="request-different")

    def test_exact_activation_is_idempotent_in_same_project(self):
        self.database.conversations.create_project("other", "Other", actor="operator")
        approved = self.make()
        repeated = self.state.create("default", dict(reversed(list(spec().items()))), "admin", later(1))
        self.assertEqual(approved["id"], repeated["id"])
        self.assertNotEqual(approved["id"], self.make("other")["id"])
        self.assertEqual(len(self.state.list("default")), 1)

    def test_held_queue_expires_then_cannot_resume(self):
        schedule = self.make(trigger={"kind": "event", "event": "owner.update"},
                             expires_at=stamp(later(4)))["id"]
        run = self.state.manual("default", schedule, T0)
        self.state.set_enabled("default", schedule, False, "operator", later(1))
        self.assertIsNone(self.state.claim(later(2), max_active=2))
        self.state.enqueue_due(later(4))
        self.assertEqual(self.state.run("default", run["id"])["status"], "expired")
        with self.assertRaisesRegex(AutomationError, "expired"):
            self.state.set_enabled("default", schedule, True, "admin", later(5))

    def test_webhook_rotation_and_delivery_history_do_not_bypass_pause(self):
        schedule = self.make(trigger={"kind": "event", "event": "service.failed"})["id"]
        self.assertIsNone(self.state.rotate_webhook("default", schedule, "old", "admin"))
        self.state.set_enabled("default", schedule, False, "operator", T0)

        def event(key, delivery):
            return self.state.enqueue_event("default", schedule, key_ref=key, event="service.failed",
                                            delivery_id=delivery, summary="Test host stopped", at=T0)

        self.assertEqual(event("old", "skipped").get("state"), "skipped")
        self.assertEqual(self.state.rotate_webhook("default", schedule, "fresh", "admin"), "old")
        self.assertEqual(self.state.webhook("default", schedule)["revision"], 2)
        self.state.set_enabled("default", schedule, True, "admin", T0)
        with self.assertRaises(KeyError):
            event("old", "old-request")
        self.assertEqual(event("fresh", "skipped")["state"], "duplicate")
        run = event("fresh", "valid-request")
        self.state.recover(T0)
        self.assertEqual(event("fresh", "valid-request"), {"id": run["id"], "state": "duplicate"})
        self.assertEqual(self.state.run("default", run["id"])["event"]["summary"], "Test host stopped")

    def test_delivery_burst_cannot_evict_replayable_webhook_signature(self):
        schedule = self.make(trigger={"kind": "event", "event": "service.failed"})["id"]
        self.state.rotate_webhook("default", schedule, "key", "admin")
        self.state.set_enabled("default", schedule, False, "operator", T0)

        def event(delivery, at):
            return self.state.enqueue_event("default", schedule, key_ref="key", event="service.failed",
                                            delivery_id=delivery, summary="", at=at)

        with patch("automation.state.MAX_DELIVERY_KEYS", 2):
            self.assertEqual(event("existing-a", T0)["state"], "skipped")
            self.assertEqual(event("existing-b", T0)["state"], "skipped")
            with self.assertRaisesRegex(AutomationError, "ledger is full"):
                event("new-key", later(599))
            self.assertEqual(event("existing-a", later(599))["state"], "duplicate")
            self.assertEqual(event("new-key", later(602))["state"], "skipped")

    def test_recovery_resumes_only_safe_unknown_attempts_and_keeps_checkpoints(self):
        steps = [{"id": name, "action": "test.read", "arguments": {}, "replay_safe": replay_safe}
                 for name, replay_safe in (("a", True), ("b", True), ("c", False))]
        schedule = self.make(steps=steps)["id"]
        run = self.state.manual("default", schedule, T0)
        self.state.claim(T0, max_active=2)
        self.run_step(run, result={"saved": "first"})
        self.assertTrue(self.state.begin_step(run["id"], 1, T0))
        self.state.recover(later(1))
        recovered = self.state.claim(later(1), max_active=2)
        self.assertEqual(recovered["id"], run["id"])
        self.assertEqual(recovered["steps"][0]["result"], {"saved": "first"})
        self.assertEqual(recovered["steps"][1]["attempts"], 1)
        self.run_step(run, 1, at=later(1))
        self.assertTrue(self.state.begin_step(run["id"], 2, later(1)))
        self.state.recover(later(2))
        uncertain = self.state.run("default", run["id"])
        self.assertEqual(uncertain["status"], "uncertain")
        self.assertEqual(self.state.get("default", schedule)["status"], "paused")
        self.assertEqual(uncertain["steps"][2]["status"], "uncertain")
        self.assertEqual(uncertain["steps"][1]["attempts"], 2)
        self.assertIsNone(self.state.claim(later(3), max_active=2))
        notice, = self.state.notifications("default")
        self.assertEqual(notice["kind"], "uncertain")
        self.assertIsNone(notice["read_at"])
        self.assertEqual(self.state.ack("default", notice["id"], "operator", later(3))["read_at"], stamp(later(3)))

    def test_queue_and_parallel_limits_and_global_cancel(self):
        for project in ("one", "two"):
            self.database.conversations.create_project(project, project, actor="operator")
        schedule_ids = [(project, self.make(project, title=f"Local workflow {index}")["id"])
                        for project in ("one", "two") for index in range(MAX_QUEUE // 2 + 1)]
        for project, key in schedule_ids[:MAX_QUEUE]:
            self.state.manual(project, key, T0)
        project, key = schedule_ids[-1]
        with self.assertRaisesRegex(AutomationError, "backlog"):
            self.state.manual(project, key, T0)
        self.assertIsNotNone(self.state.claim(T0, max_active=2))
        self.assertIsNotNone(self.state.claim(T0, max_active=2))
        self.assertIsNone(self.state.claim(T0, max_active=2))
        self.state.set_global(False, "admin", T0)
        self.state.recover(T0)
        self.assertTrue(all(item["status"] == "cancelled" for project in ("one", "two")
                            for item in self.state.runs(project)))
        self.assertFalse(self.state.global_enabled())
        self.assertIsNone(self.state.claim(T0, max_active=2))

    def test_history_is_bounded_without_forgetting_recent_delivery(self):
        schedule = self.make()["id"]
        keys = []
        with patch("automation.state.MAX_HISTORY", 2):
            for position in range(4):
                key = f"delivery-{position}"
                run = self.state.manual("default", schedule, T0, idempotency_key=key)
                keys.append(key)
                self.state.claim(T0, max_active=2)
                self.run_step(run)
                self.state.complete(run["id"], T0)
        self.assertEqual(len(self.state.runs("default")), 2)
        self.assertEqual(len(self.state.notifications("default")), 2)
        with self.assertRaisesRegex(AutomationError, "already received"):
            self.state.manual("default", schedule, T0, idempotency_key=keys[0])

    def test_review_receipt_creates_actionable_notice(self):
        schedule = self.make()["id"]
        run = self.state.manual("default", schedule, T0)
        self.state.claim(T0, max_active=2)
        self.run_step(run, result={"status": "approval_required", "approval_id": "receipt-id"})
        self.state.complete(run["id"], T0)
        notice, = self.state.notifications("default")
        self.assertEqual((notice["kind"], notice["run_id"]), ("approval_required", run["id"]))


class AutomationRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.database = Store(":memory:")
        self.addCleanup(self.database.close)
        self.clock = T0
        self.state = AutomationStore(self.database)
        self.state.set_global(True, "admin", T0)

    async def wait_status(self, run_id, expected):
        async with asyncio.timeout(3):
            while True:
                run = self.state.run("default", run_id)
                if run["status"] == expected:
                    return run
                await asyncio.sleep(.01)

    async def test_runner_retries_only_safe_steps_and_resumes_after_checkpoint(self):
        calls = []
        expected = {
            "a": {"healthy": True},
            "retry": {"answer": "saved"},
        }
        steps = [
            {"id": "a", "action": "check", "arguments": {}, "replay_safe": True},
            {"id": "retry", "action": "repeat", "arguments": {}, "replay_safe": True,
             "when": {"step": "a", "field": "healthy", "equals": True}},
            {"id": "skipped", "action": "unexpected", "arguments": {}, "replay_safe": False,
             "when": {"step": "a", "field": "healthy", "equals": 1}},
        ]

        async def execute(schedule, run, step, checkpoints):
            name = step["id"]
            calls.append(name)
            if name == "retry":
                self.assertEqual(checkpoints["a"], expected["a"])
                if calls.count("retry") == 1:
                    raise AutomationError("temporary", "Try again later", retryable=True)
            return expected[name]

        runner = AutomationRunner(self.state, execute, clock=lambda: self.clock, poll_seconds=.01)
        self.addAsyncCleanup(runner.close)
        schedule = self.state.create("default", spec(steps=steps), "admin", T0)["id"]
        run_id = self.state.manual("default", schedule, T0)["id"]
        await runner.start()
        async with asyncio.timeout(2):
            while calls != ["a", "retry"]:
                await asyncio.sleep(.01)
        self.clock = later(1)
        runner.wake()
        completed = await self.wait_status(run_id, "completed")
        self.assertEqual(calls, ["a", "retry", "retry"])
        self.assertEqual([step["status"] for step in completed["steps"]], ["completed", "completed", "skipped"])
        self.assertEqual(completed["steps"][1]["attempts"], 2)

    async def test_monotonic_deadline_is_not_extended_by_wall_clock_rollback(self):
        started = asyncio.Event()

        async def stuck(schedule, run, step, checkpoints):
            self.clock = later(-40)
            started.set()
            await asyncio.Event().wait()

        runner = AutomationRunner(self.state, stuck, clock=lambda: self.clock, poll_seconds=.02)
        self.addAsyncCleanup(runner.close)
        schedule = self.state.create("default", spec(timeout=1), "admin", T0)["id"]
        run_id = self.state.manual("default", schedule, T0)["id"]
        await runner.start()
        await asyncio.wait_for(started.wait(), 1)
        result = await self.wait_status(run_id, "expired")
        self.assertEqual(result["steps"][0]["attempts"], 1)

    async def test_kill_switch_cancels_dispatched_unsafe_step_without_replay(self):
        started, calls = asyncio.Event(), []
        step = {"id": "dispatch", "action": "manual.review", "arguments": {}, "replay_safe": False}

        async def dispatch(schedule, run, step, checkpoints):
            calls.append(run["id"])
            started.set()
            await asyncio.Event().wait()

        runner = AutomationRunner(self.state, dispatch, clock=lambda: self.clock, poll_seconds=.01)
        self.addAsyncCleanup(runner.close)
        schedule = self.state.create("default", spec(steps=[step]), "admin", T0)["id"]
        run_id = self.state.manual("default", schedule, T0)["id"]
        await runner.start()
        await asyncio.wait_for(started.wait(), 1)
        self.state.set_global(False, "admin", T0)
        runner.wake()
        await self.wait_status(run_id, "uncertain")
        self.state.set_global(True, "admin", T0)
        runner.wake()
        await asyncio.sleep(.05)
        self.assertEqual(calls, [run_id])

    async def test_monotonic_deadline_bounds_requeued_retry_even_after_wall_rollback(self):
        calls = []

        async def failed(schedule, run, step, checkpoints):
            calls.append(run["id"])
            raise AutomationError("temporary", "Local action failed", retryable=True)

        runner = AutomationRunner(self.state, failed, clock=lambda: self.clock, poll_seconds=.01)
        self.addAsyncCleanup(runner.close)
        schedule = self.state.create("default", spec(timeout=2), "admin", T0)["id"]
        run_id = self.state.manual("default", schedule, T0)["id"]
        await runner.start()
        async with asyncio.timeout(1):
            while not calls:
                await asyncio.sleep(.01)
        self.assertEqual(self.state.run("default", run_id)["status"], "queued")
        self.clock = later(-30)
        await self.wait_status(run_id, "expired")
        self.assertEqual(calls, [run_id])
