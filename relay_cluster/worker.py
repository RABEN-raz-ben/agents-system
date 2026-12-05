"""Run an enrolled Relay Worker against the coordinator API."""

import argparse
import asyncio
import os
import re
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from random import uniform
from time import monotonic

from lab.local_inventory import validate_inventory_target
from models import BudgetExceeded, ModelError
from models.hardware import NativeHardwareProbe

from .client import CoordinatorClient, CoordinatorDenied, CoordinatorUnavailable, LeaseLost, WORKER_ID
from .contracts import WORKFLOW_MODES
from .learning_worker import PROFILES as LEARNING_PROFILES, learning_status
from .worker_tasks import TaskRefused, eligible_model_name, execute_task, hardware_summary, local_inventory, runtime_device_digest

BASE = "/api/cluster/worker/"
_SHA = re.compile(r"[a-f0-9]{40}\Z")
_LEASE = re.compile(r"[A-Za-z0-9_-]{16,160}\Z")
_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


def _integer(raw, minimum, maximum, label):
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{1,8}", raw):
        raw = int(raw)
    if type(raw) is not int or not minimum <= raw <= maximum:
        raise ValueError("Invalid " + label)
    return raw


@dataclass(frozen=True)
class Settings:
    coordinator_url: str
    worker_id: str
    token: str = field(repr=False)
    model_url: str = "http://127.0.0.1:11434/v1"
    models: tuple[str, ...] = ()
    evaluator: bool = False
    poll_seconds: int = 3
    case_seconds: int = 120
    max_tokens: int = 24_000
    idle_poll_seconds: int = 30
    workflow: bool = False
    context_tokens: int | None = None
    learning_profile: str = "off"

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        models = tuple(name.strip() for name in env.get("RELAY_WORKER_MODELS", "").split(",") if name.strip())
        if len(models) > 8 or len(models) != len(set(models)) or not all(map(eligible_model_name, models)):
            raise ValueError("Choose up to eight unique installed local model names")
        evaluator = env.get("RELAY_WORKER_EVALUATOR", "0")
        if evaluator not in {"0", "1"}:
            raise ValueError("RELAY_WORKER_EVALUATOR must be 0 or 1")
        workflow = env.get("RELAY_WORKER_WORKFLOW", "0")
        if workflow not in {"0", "1"}:
            raise ValueError("RELAY_WORKER_WORKFLOW must be 0 or 1")
        learning_profile = env.get("RELAY_WORKER_LEARNING_PROFILE", "off").lower()
        if learning_profile != "off" and learning_profile not in LEARNING_PROFILES:
            raise ValueError("RELAY_WORKER_LEARNING_PROFILE must be off, light, balanced or dedicated")
        model_url = env.get("RELAY_WORKER_MODEL_URL", cls.model_url)
        validate_inventory_target(model_url, (models[0] if models else "worker",))
        context = env.get("RELAY_WORKER_CONTEXT_TOKENS")
        return cls(
            env.get("RELAY_COORDINATOR_URL", ""),
            env.get("RELAY_WORKER_ID", ""),
            env.get("RELAY_WORKER_TOKEN", ""),
            model_url=model_url,
            models=models,
            evaluator=evaluator == "1",
            poll_seconds=_integer(env.get("RELAY_WORKER_POLL_SECONDS", 3), 1, 30, "poll interval"),
            case_seconds=_integer(env.get("RELAY_WORKER_CASE_SECONDS", 120), 1, 600, "worker timeout"),
            max_tokens=_integer(env.get("RELAY_WORKER_MAX_TOKENS", 24_000), 1, 100_000, "worker model budget"),
            idle_poll_seconds=_integer(env.get("RELAY_WORKER_IDLE_POLL_SECONDS", 30), 1, 30, "idle poll ceiling"),
            workflow=workflow == "1",
            context_tokens=None if context is None else _integer(context, 512, 2_000_000, "worker context limit"),
            learning_profile=learning_profile,
        )


def _checkout_revision(root=None):
    root = Path(__file__).resolve().parents[1] if root is None else root
    if not (root / ".git").exists():
        raise ValueError("The worker requires an identifiable Relay checkout")

    def git(*args):
        return subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), *args], capture_output=True, text=True,
                              check=True, timeout=4).stdout.strip()

    try:
        sha = git("rev-parse", "HEAD")
        dirty = bool(git("status", "--porcelain"))
    except (OSError, subprocess.SubprocessError):
        raise ValueError("The worker requires an identifiable Relay checkout") from None
    if not _SHA.fullmatch(sha):
        raise ValueError("The worker checkout does not have a complete Git revision")
    return {"sha": sha, "dirty": dirty}


class Worker:
    """One worker process holds at most one active task lease."""

    def __init__(self, settings, client, revision, *, hardware_probe=None, inventory=local_inventory,
                 executor=execute_task, revision_probe=None):
        self.settings = settings
        self.client = client
        self.revision = revision
        self.hardware_probe = hardware_probe or NativeHardwareProbe()
        self.inventory = inventory
        self.execute = executor
        self.revision_probe = revision_probe
        self._inventory_stamp = None
        self._runtime_coordinator = False
        self._receipt_coordinator = False
        self._runtime_device = None
        self._announcement = None
        self._clean_learning_revision = revision.get("dirty") is False

    async def _call(self, action, body=None, **options):
        return await self.client.call("POST", BASE + action, {} if body is None else body, **options)

    async def _acknowledge(self, action, body, **options):
        receipt = await self._call(action, body, **options)
        if type(receipt) is not dict or receipt.get("ok") is not True:
            raise CoordinatorUnavailable("Coordinator did not confirm the worker transition")

    async def _learning_revision_current(self):
        if self.revision_probe is None:
            return self.revision.get("dirty") is False
        try:
            observed = await asyncio.to_thread(self.revision_probe)
            return observed == self.revision and observed.get("dirty") is False
        except ValueError:
            return False

    async def _heartbeat(self, *, refresh=True, negotiate=True):
        refresh_inventory = self._announcement is None or (refresh and monotonic() - self._inventory_stamp >= 30)
        learning = self.settings.learning_profile in LEARNING_PROFILES
        if refresh_inventory:
            options = {"learning_max_weight_mib": LEARNING_PROFILES[self.settings.learning_profile].weight_mib} if learning else {}
            models = await self.inventory(self.settings.model_url, self.settings.models, **options)
            if self.settings.context_tokens is not None:
                models = [{**model, **{key: min(model[key], self.settings.context_tokens)
                                      for key in ("context_tokens", "learning_context_tokens")
                                      if model.get(key) is not None}} for model in models]
            if learning:
                self._clean_learning_revision = await self._learning_revision_current()
            self._inventory_stamp = monotonic()
        else:
            models = self._announcement["models"]
        if refresh_inventory or learning:
            observed = await asyncio.to_thread(self.hardware_probe)
            hardware = hardware_summary(observed)
            if self.settings.workflow:
                hardware["workflow_modes"] = list(WORKFLOW_MODES)
            if self.settings.workflow or learning:
                self._runtime_device = runtime_device_digest(observed)
            if self.settings.evaluator:
                hardware["strategy_evaluation"] = True
            if learning:
                revision = self.revision if self._clean_learning_revision else {**self.revision, "dirty": True}
                hardware["learning"] = learning_status(self.settings, revision, observed, hardware, models)
            self._announcement = {"revision": self.revision["sha"], "hardware": hardware, "models": models}
        hardware = dict(self._announcement["hardware"])
        if learning and not self._receipt_coordinator:
            hardware["learning"] = {key: value for key, value in hardware["learning"].items()
                                    if key != "receipt_protocol"}
        if self._runtime_coordinator and self._runtime_device:
            hardware["device_digest"] = self._runtime_device
            if self.settings.workflow and self.settings.context_tokens is not None:
                hardware["runtime_context_tokens"] = self.settings.context_tokens
        announcement = {**self._announcement, "hardware": hardware}
        value = await self._call("heartbeat", announcement)
        if (type(value) is not dict or type(value.get("active")) is not bool
                or type(value.get("lease_seconds")) is not int or not 3 <= value["lease_seconds"] <= 900):
            raise CoordinatorUnavailable("Coordinator heartbeat response is incompatible")
        runtime = value.get("runtime_policy_protocol") == 1
        receipts = value.get("learning_receipt_protocol") == 2
        new_fields = ((runtime and not self._runtime_coordinator and self._runtime_device)
                      or (learning and receipts and not self._receipt_coordinator))
        self._runtime_coordinator, self._receipt_coordinator = runtime, receipts
        if negotiate and new_fields:
            # Register the complete scope before the Coordinator can schedule its first study.
            return await self._heartbeat(refresh=False, negotiate=False)
        return value

    @staticmethod
    def _lease(task):
        if (type(task) is not dict or not {"id", "project", "kind", "payload", "model", "lease_token",
                                          "attempt", "timeout_seconds", "max_tokens", "checkpoint"} <= task.keys()
                or not isinstance(task["id"], str) or not _TASK_ID.fullmatch(task["id"])
                or not isinstance(task["lease_token"], str) or not _LEASE.fullmatch(task["lease_token"])
                or type(task["payload"]) is not dict
                or type(task["timeout_seconds"]) is not int or not 1 <= task["timeout_seconds"] <= 1800
                or type(task["max_tokens"]) is not int or not 0 <= task["max_tokens"] <= 1_000_000):
            raise CoordinatorUnavailable("Coordinator returned an incompatible task lease")
        return {"task_id": task["id"], "lease_token": task["lease_token"]}

    async def _keepalive(self, lease, lease_seconds, claim_started, attempt_seconds):
        interval = max(.25, lease_seconds / 3)
        attempt_deadline = claim_started + attempt_seconds
        # The request start is a conservative lower bound for when the server
        # granted the lease. A failed request never extends that local bound.
        expiry = min(claim_started + lease_seconds, attempt_deadline)
        next_check = claim_started + interval
        while True:
            await asyncio.sleep(max(0, min(next_check, expiry) - monotonic()))
            remaining = expiry - monotonic()
            if remaining <= 0:
                raise LeaseLost("Lease renewal deadline elapsed")
            try:
                async with asyncio.timeout(remaining):
                    receipt = await self._heartbeat(refresh=False)
                    if not receipt["active"]:
                        raise LeaseLost("Worker paused")
                    renew_started = monotonic()
                    await self._acknowledge("renew", lease)
            except TimeoutError:
                raise LeaseLost("Lease renewal deadline elapsed") from None
            except CoordinatorUnavailable:
                next_check = monotonic() + .5
                continue
            expiry = min(renew_started + lease_seconds, attempt_deadline)
            next_check = renew_started + interval

    async def _execute_task(self, task, timeout, max_tokens, **options):
        try:
            async with asyncio.timeout(timeout):
                learning = task["kind"] == "learning"
                if learning and not await self._learning_revision_current():
                    raise TaskRefused("learning_revision_changed")
                revision = self.revision
                if task.get("runtime_policy") and not await self._learning_revision_current():
                    revision = {**revision, "dirty": True}
                output = await self.execute(task, settings=self.settings, revision=revision,
                                            timeout=timeout, max_tokens=max_tokens, **options)
                if (task.get("runtime_policy") and output.get("execution", {}).get("runtime_policy", {}).get("applied")
                        and not await self._learning_revision_current()):
                    raise TaskRefused("runtime_revision_changed")
                if learning and not await self._learning_revision_current():
                    raise TaskRefused("learning_revision_changed")
            return {"success": True, "result": output}
        except TimeoutError:
            error = "task_timeout"
        except BudgetExceeded:
            error = "budget_exhausted"
        except ModelError:
            error = "model_unavailable"
        except TaskRefused as exc:
            value = str(exc)
            error = value if re.fullmatch(r"[a-z][a-z_]{0,63}", value) else "task_refused"
        except (ValueError, KeyError, OSError, RecursionError):
            error = "worker_task_error"
        return {"success": False, "result": {}, "error": error}

    async def _finish(self, lease, result, **options):
        completion = {**lease, **result}
        for retry in range(3):
            try:
                # Same immutable payload and lease on every retry. Never execute again on ambiguity.
                await self._acknowledge("finish", completion, **options)
                return True
            except LeaseLost:
                return False
            except CoordinatorUnavailable:
                if retry == 2:
                    raise
                await asyncio.sleep((retry + 1) / 4)

    async def run_once(self):
        heartbeat = await self._heartbeat()
        if not heartbeat["active"]:
            return False
        requested_at = monotonic()
        reply = await self._call("claim")
        if type(reply) is not dict or "task" not in reply:
            raise CoordinatorUnavailable("Coordinator claim response is incompatible")
        task = reply["task"]
        if task is None:
            return False
        lease = self._lease(task)
        try:
            await self._acknowledge("checkpoint", {**lease, "checkpoint": {"phase": "running"}})
        except LeaseLost:
            return False
        # Leave time for the terminal receipt to cross the network before the
        # PostgreSQL attempt deadline. No synchronized worker wall clock needed.
        from .learning_artifacts import FINISH_RESERVE_SECONDS, repair_task

        repair = repair_task(task)
        remaining = task["timeout_seconds"] - (monotonic() - requested_at) - .5
        if repair:
            remaining -= FINISH_RESERVE_SECONDS
        if remaining <= 0:
            return await self._finish(lease, {"success": False, "result": {}, "error": "task_timeout"})
        timeout = min(self.settings.case_seconds, remaining)
        max_tokens = min(self.settings.max_tokens, task["max_tokens"])

        async def progress(checkpoint):
            await self._acknowledge("checkpoint", {**lease, "checkpoint": checkpoint})

        options = {"progress": progress} if task["kind"] in {"workflow", "learning"} else {}
        if task["kind"] == "learning" or task.get("runtime_policy"):
            options["probe"] = self.hardware_probe
        work = asyncio.create_task(self._execute_task(task, timeout, max_tokens, **options))
        renewal = asyncio.create_task(self._keepalive(lease, heartbeat["lease_seconds"],
                                                     requested_at, task["timeout_seconds"]))
        try:
            done, _ = await asyncio.wait((work, renewal), return_when=asyncio.FIRST_COMPLETED)
            if renewal in done:
                # Keepalive ends when renewal is no longer confirmed within the lease.
                renewal.result()
                raise LeaseLost("Lease could not be renewed")
            if repair and work.result().get("success"):
                # Keep renewing while the Coordinator evaluates the submitted files.
                return await self._finish(lease, work.result(), repair_finish=True)
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            return await self._finish(lease, work.result())
        except LeaseLost:
            return False
        finally:
            for pending in (work, renewal):
                pending.cancel()
            await asyncio.gather(work, renewal, return_exceptions=True)

    async def serve(self, once=False, *, stop=None):
        failures = 0
        idle_delay = self.settings.poll_seconds
        idle_ceiling = max(self.settings.poll_seconds, self.settings.idle_poll_seconds)
        while stop is None or not stop.is_set():
            try:
                worked = await self.run_once()
                failures = 0
                if once:
                    return
                if worked:
                    idle_delay = self.settings.poll_seconds
                    delay = .25
                else:
                    delay = idle_delay
                    idle_delay = min(idle_ceiling, idle_delay * 2)
            except CoordinatorUnavailable:
                if once:
                    raise
                idle_delay = self.settings.poll_seconds
                failures = min(failures + 1, 6)
                delay = min(60, 2 ** failures)
            delay += uniform(0, delay / 4)
            if stop is None:
                await asyncio.sleep(delay)
            else:
                try:
                    async with asyncio.timeout(delay):
                        await stop.wait()
                except TimeoutError:
                    pass


async def _run(settings, once):
    async with CoordinatorClient(settings.coordinator_url, settings.worker_id, settings.token) as client:
        worker = Worker(settings, client, _checkout_revision(), revision_probe=_checkout_revision)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        try:
            loop.add_signal_handler(signal.SIGTERM, stop.set)
        except (NotImplementedError, RuntimeError):
            await worker.serve(once=once)
        else:
            try:
                await worker.serve(once=once, stop=stop)
            finally:
                loop.remove_signal_handler(signal.SIGTERM)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Register, poll and process up to one available task")
    opts = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        if not WORKER_ID.fullmatch(settings.worker_id):
            raise ValueError("Supply a valid RELAY_WORKER_ID")
        asyncio.run(_run(settings, opts.once))
    except KeyboardInterrupt:
        return 130
    except (CoordinatorDenied, CoordinatorUnavailable, LeaseLost, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
