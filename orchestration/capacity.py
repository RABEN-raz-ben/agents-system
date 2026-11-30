"""Event-loop-local admission and execution limits shared by all task entry points."""

import asyncio


class EngineBusy(RuntimeError):
    pass


class EngineUnavailable(RuntimeError):
    pass


class JobCapacity:
    def __init__(self, limits):
        self.slots = asyncio.Semaphore(limits.max_active)
        self.maximum = limits.max_active + limits.max_queued
        self.ready = True
        self._population = 0

    def require_space(self):
        if not self.ready:
            raise EngineUnavailable("Scheduler unavailable")
        if self._population >= self.maximum:
            raise EngineBusy("Task queue is full")

    def admitted(self):
        self._population += 1

    def finished(self, *, lost_state=False):
        self._population -= 1
        if lost_state:
            self.ready = False
