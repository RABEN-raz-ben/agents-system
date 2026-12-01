"""Background wakeups and bounded sequential execution of approved step contracts."""

from __future__ import annotations

import asyncio
import logging

from memory.store import packed

from .state import AutomationError, MAX_STEP_RESULT, details, utc_now
from .triggers import instant

logger = logging.getLogger(__name__)


class AutomationRunner:
    def __init__(self, state, execute_step, *, clock=utc_now, poll_seconds=1, max_active=2):
        if not 1 <= max_active <= 2 or not 0 < poll_seconds <= 30:
            raise ValueError("Automation scheduler limits are out of range")
        self.state = state
        self.execute_step = execute_step
        self.clock = clock
        self.poll_seconds = poll_seconds
        self.max_active = max_active
        self._jobs = {}
        self._signal = asyncio.Event()
        self._loop = None
        self._closing = False
        self._orphans = set()
        self._deadlines = {}

    async def start(self):
        if self._loop is None:
            self._closing = False
            self.state.recover(self.clock())
            self._loop = asyncio.create_task(self._poll(), name="relay-automation")

    async def close(self):
        self._closing = True
        loop, self._loop = self._loop, None
        if loop is not None:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        jobs = list(self._jobs.values())
        for task in jobs:
            task.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        self.state.recover(self.clock())
        self._jobs.clear()
        self._orphans.clear()
        self._deadlines.clear()

    def wake(self):
        self._signal.set()

    async def _poll(self):
        unhealthy = False
        while True:
            self._signal.clear()
            try:
                self.tick()
                unhealthy = False
            except Exception:
                # Keep ticking after transient SQLite or time-source errors without logging untrusted values.
                if not unhealthy:
                    logger.error("Automation scheduler could not advance durable state")
                    unhealthy = True
            try:
                await asyncio.wait_for(self._signal.wait(), self.poll_seconds)
            except TimeoutError:
                pass

    def tick(self):
        if self._closing:
            return
        current = self.clock()
        for run_id in tuple(self._orphans):
            self.state.interrupt(run_id, current, closing=True)
            if not self.state.active(run_id):
                self._deadlines.pop(run_id, None)
            self._orphans.remove(run_id)
        clock = asyncio.get_running_loop().time()
        for run_id, deadline in tuple(self._deadlines.items()):
            if clock >= deadline:
                if run_id in self._jobs:
                    self._jobs[run_id].cancel()
                else:
                    self.state.expire_run(run_id, current)
                self._deadlines.pop(run_id)
        self.state.enqueue_due(current)
        for run_id in self.state.cancelled(self._jobs):
            self._jobs[run_id].cancel()
        while len(self._jobs) < self.max_active:
            run = self.state.claim(current, max_active=self.max_active)
            if run is None:
                break
            job = asyncio.create_task(self._drive(run), name=f"automation:{run['id']}")
            self._jobs[run["id"]] = job
            job.add_done_callback(self._finished)

    def _finished(self, task):
        run_id = task.get_name().removeprefix("automation:")
        self._jobs.pop(run_id, None)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Automation worker could not save its final state")
        # If even checkpoint persistence failed the next iteration retries recovery.
        self._orphans.add(run_id)
        self.wake()

    @staticmethod
    def _condition(step, checkpoints):
        condition = step.get("when")
        if condition is None:
            return True
        prior = checkpoints.get(condition["step"], {})
        field, expected = condition["field"], condition["equals"]
        return field in prior and type(prior[field]) is type(expected) and prior[field] == expected

    async def _drive(self, run):
        identifier, project = run["id"], run["project"]
        schedule = self.state.get(project, run["schedule_id"])
        spec = schedule["spec"]
        duration = min(spec["budget"]["timeout_seconds"],
                       (instant(run["deadline_at"]) - self.clock()).total_seconds())
        checkpoints = {step["id"]: step["result"] for step in run["steps"] if step["status"] == "completed"}
        deadline = asyncio.get_running_loop().time() + max(0, duration)
        deadline = min(deadline, self._deadlines.get(identifier, deadline))
        self._deadlines[identifier] = deadline
        try:
            async with asyncio.timeout_at(deadline):
                for position, step in enumerate(spec["steps"]):
                    if run["steps"][position]["status"] in {"completed", "skipped"}:
                        continue
                    if not self._condition(step, checkpoints):
                        self.state.complete_step(identifier, position, self.clock(), skipped=True)
                        continue
                    if not self.state.begin_step(identifier, position, self.clock()):
                        self.state.interrupt(identifier, self.clock())
                        return
                    if not await self._perform(schedule, project, identifier, step, position, checkpoints):
                        return
                self.state.complete(identifier, self.clock())
        except TimeoutError:
            self.state.interrupt(identifier, self.clock())
        except asyncio.CancelledError:
            self.state.interrupt(identifier, self.clock(), closing=self._closing)
            raise

    async def _perform(self, schedule, project, identifier, step, position, checkpoints):
        try:
            run = self.state.run(project, identifier, detail=False)
            result = await self.execute_step(schedule, run, step, dict(checkpoints))
        except AutomationError as error:
            self.state.fail_step(identifier, details(error.code, str(error)[:450]), self.clock(),
                                 retryable=error.retryable, uncertain=error.uncertain)
            return False
        except TimeoutError:
            raise
        except Exception:
            self.state.fail_step(identifier, details("execution_failed", "The workflow action failed."),
                                 self.clock(), uncertain=True)
            return False
        try:
            if type(result) is not dict:
                raise ValueError("An action must return an object")
            packed(result, MAX_STEP_RESULT)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            self.state.fail_step(
                identifier, details("receipt_limit", "The action receipt did not fit the workflow limits."),
                self.clock(), uncertain=True,
            )
            return False
        self.state.complete_step(identifier, position, self.clock(), result=result)
        checkpoints[step["id"]] = result
        return True
