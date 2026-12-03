"""Run Relay's conversation orchestrator with a detached workspace and no host integrations."""

import asyncio
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from agents import AgentRegistry
from backend.conversation_runs import ConversationRuns
from memory.conversations import ACTIVE
from memory.store import Store
from models import BudgetExceeded
from orchestration import EngineLimits
from orchestration.adaptive import AdaptiveRun
from tools.registry import ToolRegistry


MAX_PROMPT_CHARS = 16_000


async def run_detached_conversation(gateway, prompt, mode, budget, *, title, read_model_events=False, progress=None, strategy=None):
    """Only the supplied prompt and local model gateway enter this execution context."""
    seconds = budget.deadline - monotonic()
    if seconds <= 0:
        raise BudgetExceeded("Task deadline reached")
    limits = EngineLimits(max_active=1, max_queued=1, max_depth=4, max_tokens=budget.max_tokens,
                          timeout_seconds=seconds, max_prompt_chars=MAX_PROMPT_CHARS)
    with TemporaryDirectory(prefix="relay-detached-conversation-") as directory:
        store = Store(Path(directory) / "conversation.sqlite3")
        core = AdaptiveRun(AgentRegistry.load(), gateway, ToolRegistry(store, Path(directory) / "files"), limits,
                           strategy=strategy)
        runtime = ConversationRuns(store, core, limits)
        run_id = None
        try:
            await runtime.start()
            conversation = store.conversations.create_conversation("default", title, actor="detached")["id"]
            run_id = (await runtime.submit("default", conversation, prompt, mode=mode, actor="detached"))["id"]
            previous = None
            previous_plan = None
            while store.conversations.status("default", conversation, run_id) in ACTIVE:
                if progress:
                    active = store.conversations.run("default", conversation, run_id)
                    if active["plan"]:
                        nodes = len(active["plan"]["nodes"])
                        completed = sum(step["checkpoint"] is not None for step in active["steps"].values())
                        plan = active["plan"]
                        marker = (plan["mode"], plan.get("revision"))
                        if (completed != previous or marker != previous_plan) and completed < nodes:
                            previous, previous_plan = completed, marker
                            await progress({"phase": "working" if completed else "planned", "mode": plan["mode"],
                                            "nodes": nodes, "completed_nodes": completed,
                                            **({"revision": plan["revision"]} if plan["mode"] == "dynamic" else {})})
                await asyncio.sleep(.05)
            model_events = []
            if read_model_events:
                cursor = 0
                while events := store.conversations.events("default", conversation, run_id, after=cursor):
                    model_events.extend(event["detail"] for event in events if event["kind"] == "model.call")
                    cursor = events[-1]["id"]
            return store.conversations.run("default", conversation, run_id), model_events
        finally:
            try:
                await runtime.close()
                if run_id:
                    usage = store.conversations.run("default", conversation, run_id)["usage"] or {}
                    for key in ("calls", "uncertain_calls", "input_tokens", "output_tokens"):
                        setattr(budget, key, usage.get(key, 0))
                    budget.cost = Decimal(str(usage.get("cost_usd", 0)))
            finally:
                store.close()
