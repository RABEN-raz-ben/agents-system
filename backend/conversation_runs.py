"""Shared-capacity scheduling, bounded retries and durable DAG checkpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass, field
from decimal import Decimal

from backend.chat_research import select_research_query, submit_research
from memory.conversation_research import cancel_review
from execution.protocol import ExecutionError, source_path
from memory.conversations import ACTIVE, INTERRUPTED, MAX_NODE_ATTEMPTS, AttemptLimit, ConversationConflict
from memory.continuity import compact
from memory.store import packed
from models import BudgetExceeded, ModelError, ProviderIdentityError, ProviderUnavailable, RunBudget
from orchestration.capacity import EngineUnavailable, JobCapacity
from orchestration.adaptive import DYNAMIC_MODEL_CALLS
from orchestration.dynamic_workflow import DynamicGoalPlan, checkpoint_outcome, terminal_checkpoint
from orchestration.goals import GoalPlan
from orchestration.strength import STRENGTH_CAPS
from orchestration.planning import InvalidTask
from orchestration.reports import InvalidReport
from strategy_contract import DynamicStrategy


logger = logging.getLogger(__name__)


class DurableBudget(RunBudget):
    """Save reservations before dispatch so even a lost response consumes its allowance."""

    def __init__(self, record, limits, persist, *, token_ceiling=None, timeout_seconds=None):
        super().__init__(max_tokens=min(record["max_tokens"], limits.max_tokens,
                                        token_ceiling if token_ceiling is not None else limits.max_tokens),
                         max_cost_usd=0, timeout_seconds=timeout_seconds or limits.timeout_seconds)
        usage = record["usage"]
        self.calls = usage.get("calls", 0)
        self.uncertain_calls = usage.get("uncertain_calls", 0)
        self.input_tokens = usage.get("input_tokens", 0)
        self.output_tokens = usage.get("output_tokens", 0)
        self.cost = Decimal(str(usage.get("cost_usd", 0)))
        self.previous_elapsed_ms = usage.get("elapsed_ms", 0)
        self.pending_calls = self.reserved_input_tokens = self.reserved_output_tokens = 0
        self.persist = persist

    def reserve(self, estimate):
        super().reserve(estimate)
        self.pending_calls += 1
        self.reserved_input_tokens += estimate.input_tokens
        self.reserved_output_tokens += estimate.output_tokens
        self.persist(self.snapshot())

    def settle(self, estimate, actual):
        super().settle(estimate, actual)
        self.pending_calls -= 1
        self.reserved_input_tokens -= estimate.input_tokens
        self.reserved_output_tokens -= estimate.output_tokens
        self.persist(self.snapshot())

    def snapshot(self):
        result = super().snapshot()
        result["elapsed_ms"] += self.previous_elapsed_ms
        return {**result, "pending_calls": self.pending_calls,
                "reserved_input_tokens": self.reserved_input_tokens,
                "reserved_output_tokens": self.reserved_output_tokens}


@dataclass
class _Dispatch:
    task: asyncio.Task
    progress: asyncio.Event = field(default_factory=asyncio.Event)
    running: bool = False
    stop_status: str | None = None
    cancel_actor: str | None = None
    token_ceiling: int | None = None
    timeout_seconds: float | None = None
    runtime_route: tuple[int, str] | None = None


class WorkflowStalled(InvalidTask):
    pass


def _failure(error):
    if isinstance(error, BaseExceptionGroup):
        # TaskGroup can interrupt siblings on a hard failure. Prefer the hard cause if present.
        details = [_failure(item) for item in error.exceptions]
        return next((item for item in details if not item["retryable"]), details[0])
    if isinstance(error, ExecutionError):
        return {"code": error.code, "message": str(error),
                "retryable": error.code in {"broker_unavailable", "sandbox_unavailable", "sandbox_timeout", "review_expired",
                                              "dependency_approval_required"}}
    failures = (
        (ProviderUnavailable, "model_unavailable", "Requested model route is unavailable", True),
        (ProviderIdentityError, "model_identity_unconfirmed", "The local provider did not confirm the requested model", False),
        (BudgetExceeded, "budget_exhausted", "Run reached its model budget or deadline", False),
        (TimeoutError, "deadline", "Run reached its execution deadline", True),
        (AttemptLimit, "attempt_limit", "A step reached its lifetime attempt limit", False),
        (InvalidReport, "verification_failed", "The model response could not be verified", True),
        (WorkflowStalled, "workflow_stalled", "The adaptive workflow could not resolve a required dependency", False),
        (InvalidTask, "invalid_plan", "The saved plan is incompatible with current execution policy", False),
        (PermissionError, "denied", "Run capability denied", False),
        (ModelError, "model_error", "The selected model could not complete the request", False),
    )
    for error_type, code, message, retryable in failures:
        if isinstance(error, error_type):
            return {"code": code, "message": message, "retryable": retryable}
    return {"code": "execution_failed", "message": "Run execution failed", "retryable": False}


class ConversationRuns:
    def __init__(self, store, orchestrator, limits, capacity=None, *, engineering=None, repository=None, application=None,
                 memory=None, skills=None, integrations=None, runtime_policies=None):
        self.database = store
        self.store = store.conversations
        self.orchestrator = orchestrator
        self.engineering = engineering
        self.repository = repository
        self.application = application
        self.integrations = integrations
        self.skills = skills
        self.memory = memory
        self.runtime_policies = runtime_policies
        self.limits = limits
        self.capacity = capacity or JobCapacity(limits)
        self._jobs = {}
        self._started = False

    async def start(self):
        if not self.capacity.ready:
            raise EngineUnavailable("Restart the service to recover unfinished runs")
        if not self._started:
            self.store.recover()
            self._started = True

    async def close(self):
        self._started = False
        outcomes = await asyncio.gather(*(
            self._stop(run_id, job, "interrupted") for run_id, job in tuple(self._jobs.items())
        ), return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome

    def progress_signal(self, run_id):
        job = self._jobs.get(run_id)
        return job.progress if job else None

    async def queue_status(self):
        counts = await asyncio.to_thread(self.store.counts, tuple(self._jobs))
        return {"ready": self._started and self.capacity.ready, "queued": counts.get("queued", 0),
                "running": counts.get("running", 0)}

    def _admit(self):
        if not self._started:
            raise EngineUnavailable("Scheduler unavailable")
        self.capacity.require_space()

    def _dispatch(self, record, *, token_ceiling=None, timeout_seconds=None, runtime_route=None):
        run_id = record["id"]
        self.capacity.admitted()
        task = asyncio.create_task(self._drive(record), name=run_id)
        self._jobs[run_id] = _Dispatch(task, token_ceiling=token_ceiling, timeout_seconds=timeout_seconds,
                                       runtime_route=runtime_route)
        task.add_done_callback(self._finished)
        return record

    def _finished(self, task):
        run_id = task.get_name()
        self._jobs.pop(run_id, None)
        lost_state = not task.cancelled() and task.exception() is not None
        self.capacity.finished(lost_state=lost_state)
        if lost_state:
            logger.error("Scheduler lost durable conversation state for %s. Restart required.", run_id)

    async def submit(self, project, conversation, prompt, *, mode="auto", actor, editable_paths=None, replies=None,
                     strength=None, runtime_route=None):
        if not isinstance(prompt, str) or len(prompt) > self.limits.max_prompt_chars:
            raise InvalidTask("Task text is invalid or too long")
        if replies and not prompt.strip():
            prompt = ""
        if strength is not None and strength not in STRENGTH_CAPS:
            raise InvalidTask("Unknown execution strength")
        if runtime_route is not None:
            family, language = runtime_route
            if (mode != "dynamic" or strength != "medium" or replies or type(family) is not int
                    or not 1 <= family <= 10 or language not in ("en", "he")):
                raise InvalidTask("A runtime family and language require a medium dynamic conversation")
        engineering = mode == "engineering"
        repository = mode == "repository"
        plan = None
        if editable_paths is not None:
            if not repository or not isinstance(editable_paths, list) or not 1 <= len(editable_paths) <= 24:
                raise InvalidTask("Select up to 24 editable paths in repository mode")
            if len({source_path(path).casefold() for path in editable_paths}) != len(editable_paths):
                raise InvalidTask("Editable paths must be distinct")
        if mode == "auto" and not replies and self.integrations:
            if not self._started or not self.capacity.ready:
                raise EngineUnavailable("Scheduler unavailable")
            query = await select_research_query(self.store, self.integrations.gateway, self.capacity,
                                                project, conversation, prompt)
            if query:
                return await submit_research(self.store, self.integrations, project, conversation, prompt,
                                             self.limits.max_tokens, actor, query=query, strength=strength, capacity=self.capacity)
        if repository:
            if self.repository is None:
                raise ExecutionError("broker_unavailable", "Repository tasks require the local execution broker")
            plan = {
                "strategy": "repository", "version": 1, "mode": "workflow",
                "rationale": "Select the next repository action from observed evidence.",
                "scope": {"editable_paths": editable_paths},
                "timeout_seconds": self.limits.timeout_seconds,
                "nodes": [{"id": "repository", "agent": "software_engineer", "kind": "repository",
                           "objective": prompt, "dependencies": [], "capabilities": []}],
                "acceptance_criteria": [{"id": "original-checks", "description": "Pass the protected project tests."}],
            }
        matched_skill = (self.skills.match(project, prompt, automatic=True)
                         if mode == "auto" and self.skills and not replies else None)
        if mode == "skill" or matched_skill:
            if self.skills is None:
                raise InvalidTask("Reviewed skills are unavailable")
            if matched_skill:
                pin, inputs = matched_skill
            elif replies:
                request = prompt or next((item["comment"] for item in replies if item["comment"].strip()), "")
                pin, inputs = self.skills.match(project, request, text_input=packed({"task": prompt, "replies": replies}, 131_072))
            else:
                pin, inputs = self.skills.match(project, prompt)
            plan = {"strategy": "skill", "version": 1, "mode": "workflow", "skill": pin, "inputs": inputs,
                    "rationale": "Execute the enabled local workflow selected for this request.",
                    "nodes": [{"id": "skill", "kind": "skill", "agent": "workflow", "dependencies": [],
                               "objective": prompt, "capabilities": pin["capabilities"]}],
                    "acceptance_criteria": [{"id": "reviewed-steps", "description": "Complete the pinned workflow."}]}
        if mode == "application":
            if self.application is None:
                raise ExecutionError("broker_unavailable", "Application engineering requires the private broker")
            plan = {"strategy": "application", "version": 1, "mode": "workflow",
                    "rationale": "Design and verify a managed application for administrator review.",
                    "timeout_seconds": self.limits.timeout_seconds,
                    "nodes": [{"id": "application", "agent": "software_engineer", "kind": "application",
                               "objective": prompt, "dependencies": [], "capabilities": []}],
                    "acceptance_criteria": [{"id": "application-checks", "description": "Pass the declared application cases."}]}
        if engineering and self.engineering is None:
            raise ExecutionError("broker_unavailable", "Software engineering requires the local execution broker")
        self._admit()
        return self._dispatch(self.store.create_run(
            project, conversation, prompt, "workflow" if engineering or plan else mode, self.limits.max_tokens,
            actor=actor, engineering=engineering, plan=plan, replies=replies, strength=strength),
            runtime_route=runtime_route)

    async def resume(self, project, conversation, run_id, *, actor, max_additional_tokens=None, timeout_seconds=None):
        record = self.store.run(project, conversation, run_id)
        if record.get("strategy") == "application" and self.application is None:
            raise ExecutionError("broker_unavailable", "Application engineering requires the private broker")
        if record.get("strategy") == "repository" and self.repository is None:
            raise ExecutionError("broker_unavailable", "Repository tasks require the local execution broker")
        if record.get("strategy") == "engineering" and self.engineering is None:
            raise ExecutionError("broker_unavailable", "Software engineering requires the local execution broker")
        ceiling = None
        if max_additional_tokens is not None:
            if type(max_additional_tokens) is not int or max_additional_tokens <= 0:
                raise ValueError("A positive continuation token budget is required")
            used = record["usage"].get("input_tokens", 0) + record["usage"].get("output_tokens", 0)
            ceiling = used + max_additional_tokens
        if timeout_seconds is not None:
            timeout_seconds = min(timeout_seconds, self.limits.timeout_seconds)
        self._admit()
        return self._dispatch(self.store.resume(project, conversation, run_id, actor=actor),
                              token_ceiling=ceiling, timeout_seconds=timeout_seconds)

    async def cancel(self, project, conversation, run_id, *, actor):
        if self.store.status(project, conversation, run_id) not in ACTIVE:
            raise ConversationConflict("Run is already terminal")
        job = self._jobs.get(run_id)
        if job is None and cancel_review(self.store, project, conversation, run_id, actor):
            return self.store.run(project, conversation, run_id)
        if job is None or job.task.done():
            raise EngineUnavailable("Scheduler cannot stop this run")
        if job.stop_status is not None:
            raise ConversationConflict("Run is stopping")
        await self._stop(run_id, job, "cancelled", actor=actor)
        return self.store.run(project, conversation, run_id)

    async def _stop(self, run_id, job, status, *, actor=None):
        if job.task.done():
            return
        if job.stop_status is None:
            # A task still waiting for a slot, or cancelled before its first turn, cannot settle itself.
            if not job.running:
                self.store.finish(run_id, status, error=INTERRUPTED if status == "interrupted" else None,
                                  actor=actor)
            job.stop_status = status
            job.cancel_actor = actor
            job.task.cancel()
        outcome, = await asyncio.shield(asyncio.gather(job.task, return_exceptions=True))
        if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
            raise outcome

    async def _drive(self, record):
        run_id = record["id"]
        job = self._jobs[run_id]
        budget = None
        try:
            async with self.capacity.slots:
                self.store.start(run_id)
                job.running = True
                timeout = job.timeout_seconds or self.limits.timeout_seconds
                if record.get("strategy") in {"repository", "application"}:
                    lifetime = min(record["plan"]["timeout_seconds"], self.limits.timeout_seconds)
                    remaining = lifetime - record["usage"].get("elapsed_ms", 0) / 1000
                    if remaining <= 0:
                        raise BudgetExceeded("The engineering run used its cumulative execution time")
                    timeout = min(timeout, remaining)
                elif record["mode"] == "dynamic" or (record.get("plan") or {}).get("mode") == "dynamic":
                    remaining = self.limits.timeout_seconds - record["usage"].get("elapsed_ms", 0) / 1000
                    if remaining <= 0:
                        raise BudgetExceeded("The adaptive workflow used its cumulative execution time")
                    timeout = min(timeout, remaining)
                # Give the scheduler priority when the shared time limit expires,
                # even if a provider call also uses the remaining budget as its timeout.
                async with asyncio.timeout(timeout):
                    budget = DurableBudget(record, self.limits, lambda usage: self.store.set_usage(run_id, usage),
                                           token_ceiling=job.token_ceiling, timeout_seconds=timeout)
                    if record["mode"] == "dynamic":
                        budget.limit_calls(DYNAMIC_MODEL_CALLS)
                    result = await self._execute(record, budget, retrieve_memory=job.token_ceiling is None)
                self.store.finish(run_id, "completed", result=result, usage=budget.snapshot())
                self._learn(record, result=result)
        except asyncio.CancelledError:
            if job.running:
                status = job.stop_status or "interrupted"
                self.store.finish(run_id, status, error=INTERRUPTED if status == "interrupted" else None,
                                  usage=budget.snapshot() if budget else None, actor=job.cancel_actor)
            raise
        except Exception as error:
            failure = _failure(error)
            self.store.finish(run_id, "failed", error=failure,
                              usage=budget.snapshot() if budget else None)
            self._learn(record, error=failure)

    def _learn(self, record, **outcome):
        if self.memory:
            try:
                self.memory.record_outcome(record, **outcome)
            except (sqlite3.Error, ValueError, TypeError, KeyError):
                logger.warning("Could not record optional verified outcome for %s", record["id"])

    async def _execute(self, record, budget, *, retrieve_memory=True):
        run_id, conversation = record["id"], record["conversation"]
        message = self.store.run_message(conversation, run_id)
        replies = message["replies"]
        goal = message["content"] or "Respond to each comment in its language, using the paired quote as context."
        reference = {"replies": replies} if replies else {}
        if record.get("strategy") == "skill":
            plan = record["plan"]
            if self.skills is None or plan.get("version") != 1:
                raise InvalidTask("Unsupported saved skill plan")
            pin = plan["skill"]
            result = self.skills.execute(record["project"], pin["scope"], pin["slug"], pin["version"],
                                         plan["inputs"], expected=pin, actor="workflow",
                                         conversation_run=(conversation, run_id))
            return {"answer": json.dumps(result["output"], ensure_ascii=False, indent=2),
                    "skill": result, "execution": {"engine": "reviewed_skill", "model_calls": 0},
                    "sources": [], "simulated": False}
        if record.get("strategy") == "application":
            if record["plan"].get("version") != 1:
                raise InvalidTask("Unsupported saved application plan")
            return await self.application.run(
                record["project"], goal, budget, lambda kind, detail: self.store.event(run_id, kind, detail),
                lambda cursor: self.store.save_engineering_progress(run_id, "application", cursor, budget.snapshot()),
                record["steps"].get("application", {}).get("checkpoint"), **reference)
        if record.get("strategy") == "repository":
            plan = record["plan"]
            if plan.get("version") != 1:
                raise InvalidTask("Unsupported saved repository plan")
            state = record["steps"].get("repository", {}).get("checkpoint")
            return await self.repository.run(
                project=record["project"], goal=goal, scope=plan["scope"], budget=budget, state=state, **reference,
                emit=lambda kind, detail: self.store.event(run_id, kind, detail),
                persist=lambda cursor: self.store.save_engineering_progress(run_id, "repository", cursor, budget.snapshot()))
        context = self.store.context(conversation, run_id)
        engineering = record.get("strategy") == "engineering"
        runner = self.engineering if engineering else self.orchestrator
        if runner is None:
            raise ExecutionError("broker_unavailable", "Software engineering requires the local execution broker")

        def parse_plan(raw):
            options = {"strength": record["strength"]} if record.get("strength") else {}
            return runner.parse_plan(raw, **options) if engineering else GoalPlan.from_data(
                raw, runner.registry, self.limits, **options)

        job = self._jobs[run_id]
        visible_partial = False

        def emit(kind, detail):
            nonlocal visible_partial
            if kind == "node.retry" and visible_partial:
                self.store.event(run_id, "answer_reset", {})
                visible_partial = False
            self.store.event(run_id, kind, detail)
            job.progress.set()
            job.progress = asyncio.Event()

        async def publish(fragment):
            nonlocal visible_partial
            # Bound escaped JSON size even for a provider delivering a large single frame.
            for start in range(0, len(fragment), 2048):
                emit("answer_delta", {"text": fragment[start:start + 2048]})
                visible_partial = True

        emit("run.stage", {"stage": "understand"})
        checkpoints = {node: data["checkpoint"] for node, data in record["steps"].items()
                       if data["checkpoint"] is not None}
        memory = None
        compaction = None
        if self.memory:
            compaction = compact(self.database, conversation, run_id)
            if compaction:
                context.insert(0, {"role": "compacted", "content": packed(compaction, 8192)})
                emit("context.compacted", {"before_message": compaction["before_message"],
                                           "excerpts": len(compaction["excerpts"])})
            if engineering and "design" in checkpoints:
                memory = checkpoints["design"].get("consulted_memory")
            elif retrieve_memory:
                previous = next((row["content"] for row in reversed(context) if row["role"] == "user"), "")
                query = goal[:390] + (" " + previous[:100] if previous else "")
                remaining = budget.max_tokens - budget.input_tokens - budget.output_tokens
                memory = await self.memory.evidence(record["project"], query, (remaining - len(goal)) // 5)
            if memory and memory["items"]:
                emit("memory.retrieved", {"method": memory["method"], "sources": [
                    {"id": row["id"], "revision": row["revision"]} for row in memory["items"]
                ]})
        assignment = None
        previous = (self.store.planned_runtime_policy(run_id)
                    if record["plan"] and record["mode"] == "dynamic" else None)
        policy_route = job.runtime_route
        if previous:
            policy_route = (previous["scope"]["family"], previous["scope"]["language"])
        if self.runtime_policies and policy_route:
            seconds = job.timeout_seconds or self.limits.timeout_seconds
            if int(seconds) == seconds:
                assignment = await self.runtime_policies.select(record["project"], policy_route, runner,
                                                                budget.max_tokens, int(seconds))
        if previous and (not assignment or previous["id"] != assignment["id"]):
            raise InvalidTask("The saved runtime policy is no longer active or compatible")
        model = assignment["scope"]["model"] if assignment else None
        with runner.gateway.pin_runtime_model(model) if assignment else nullcontext():
            if record["plan"] is None:
                emit("run.stage", {"stage": "plan"})
                options = {"strength": record["strength"]} if record.get("strength") else {}
                if assignment:
                    options["strategy"] = DynamicStrategy.from_data(assignment["settings"])
                proposed = await runner.prepare(goal, context, record["mode"], budget, emit, **options)
                raw_plan = proposed.as_data()
                plan = parse_plan(raw_plan)
                runtime_trace = None
                if assignment:
                    from relay_cluster.runtime_policy import trace

                    runtime_trace = {**trace(assignment, True), "mode": plan.mode, "scope": assignment["scope"]}
                self.store.set_plan(run_id, raw_plan, runtime_policy=runtime_trace)
            else:
                plan = parse_plan(record["plan"])
            emit("run.stage", {"stage": "act"})

            async def execute(step, active_plan):
                await self._execute_node(runner, record, active_plan, step, goal, context, budget, checkpoints,
                                         emit, memory, reference, publish)

            if isinstance(plan, DynamicGoalPlan):
                budget.limit_calls(DYNAMIC_MODEL_CALLS)
                plan = await self._execute_graph(record, plan, goal, budget, checkpoints, emit, execute)
            else:
                await self._execute_fixed(plan, checkpoints, execute)
            if assignment:
                if not await asyncio.to_thread(self.runtime_policies.identity_current, runner.gateway, assignment):
                    raise ProviderIdentityError("Runtime policy model or source identity changed")
        result = checkpoints[plan.nodes[-1].id]
        if not isinstance(result.get("answer"), str) or not result["answer"].strip():
            raise InvalidReport("Final step did not provide a verified answer")
        if memory and memory["items"]:
            result = dict(result, memory={"method": memory["method"], "items": [
                dict(item, referenced=f"[{item['reference']}]" in result["answer"]) for item in memory["items"]
            ]})
        if compaction:
            result = dict(result, compacted={"before_message": compaction["before_message"],
                                              "excerpts": len(compaction["excerpts"])})
        return result

    @staticmethod
    async def _execute_fixed(plan, checkpoints, execute):
        pending = [step for step in plan.nodes if step.id not in checkpoints]
        while pending:
            ready = [step for step in pending if all(key in checkpoints for key in step.dependencies)]
            if not ready:
                raise InvalidTask("No actionable step in the saved execution plan")
            async with asyncio.TaskGroup() as group:
                for step in ready:
                    group.create_task(execute(step, plan))
            pending = [step for step in pending if step.id not in checkpoints]

    async def _execute_graph(self, record, plan, goal, budget, checkpoints, emit, execute):
        run_id = record["id"]

        async def run_step(step, active_plan):
            try:
                await execute(step, active_plan)
            except (AttemptLimit, ProviderUnavailable, InvalidReport):
                if step.kind != "specialist":
                    raise
                marker = terminal_checkpoint("failed")
                self.store.checkpoint(run_id, step.id, step.agent, marker, event=None)
                checkpoints[step.id] = marker

        while plan.nodes[-1].id not in checkpoints:
            can_replan = (plan.revision < min(plan.strategy.max_replans, self.limits.max_retries)
                          and 1 < len(plan.nodes) < self.limits.max_nodes)
            if can_replan:
                covered = {step.trigger.dependency for step in plan.nodes if step.trigger
                           and step.trigger.outcome == "failure"}
                failures = [step for step in plan.nodes if step.purpose != "repair" and step.id not in covered
                            and step.id in checkpoints and checkpoint_outcome(checkpoints[step.id]) == "failed"]
                if failures and self.store.claim_replan(run_id, failures[0].id):
                    previous = plan
                    failed = failures[0]
                    revised = await self.orchestrator.replan(
                        plan, failed, goal, checkpoints, budget, emit, strength=record.get("strength"))
                    if revised is not None:
                        self.store.revise_plan(run_id, previous.as_data(), revised.as_data(),
                                               {"revision": revised.revision, "node_id": failed.id,
                                                "reason": "A required contribution failed."})
                        plan = revised
                        emit("run.stage", {"stage": "correct", "node_id": failed.id})
                    else:
                        emit("run.replan_rejected", {"node_id": failed.id})
            ready = []
            skipped = False
            for step in plan.nodes:
                if step.id in checkpoints:
                    continue
                action = plan.action(step, checkpoints)
                if action == "run":
                    ready.append(step)
                elif action == "skip":
                    marker = terminal_checkpoint("skipped")
                    self.store.skip_node(run_id, step.id, step.agent, marker)
                    checkpoints[step.id] = marker
                    skipped = True
            if not ready and not skipped:
                emit("run.stalled", {"reason": "No admissible step can advance the workflow."})
                raise WorkflowStalled("No admissible step can advance the workflow")
            resources = self.orchestrator.gateway.resources
            parallel = min(plan.strategy.max_parallel, max(1, resources.parallelism)) if resources else plan.strategy.max_parallel
            if ready:
                async with asyncio.TaskGroup() as group:
                    for step in ready[:parallel]:
                        group.create_task(run_step(step, plan))
        return plan

    async def _execute_node(self, runner, record, plan, step, goal, context, budget, checkpoints, emit, memory, reference, publish):
        run_id = record["id"]
        meta = {"node_id": step.id, "agent": step.agent}
        prior = {key: checkpoints[key] for key in step.dependencies}
        try:
            for retry in range(self.limits.max_retries + 1):
                attempt = self.store.begin_node(run_id, step.id, step.agent)
                try:
                    retrieved = {"memory": memory} if memory and memory["items"] else {}
                    if runner is self.orchestrator and step.id == plan.nodes[-1].id:
                        retrieved["on_delta"] = publish
                    result = await runner.execute_step(
                        step, plan=plan, goal=goal, context=context, prior=prior, budget=budget,
                        project=record["project"], run_id=run_id, emit=emit, **retrieved, **reference)
                    if type(result) is not dict or (step.id == plan.nodes[-1].id and (
                        not isinstance(result.get("answer"), str) or not result["answer"].strip()
                    )):
                        raise InvalidReport("Execution step did not return a valid checkpoint")
                    self.store.checkpoint(run_id, step.id, step.agent, result)
                    checkpoints[step.id] = result
                    return
                except ProviderUnavailable as error:
                    if attempt >= MAX_NODE_ATTEMPTS:
                        raise AttemptLimit("This step reached its lifetime attempt limit") from None
                    if retry == self.limits.max_retries:
                        raise
                    emit("run.stage", {"stage": "correct", **meta})
                    emit("node.retry", {**meta, "attempt": attempt + 1, "error": _failure(error)})
                    await asyncio.sleep(0.1 * 2**retry)
        except asyncio.CancelledError:
            emit("node.cancelled", meta)
            raise
        except Exception as error:
            emit("node.failed", {**meta, "error": _failure(error)})
            raise
