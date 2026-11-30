"""Compare installed local models on bilingual workbench tasks using bundled synthetic records."""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from backend.conversation_runs import ConversationRuns
from memory.conversations import ACTIVE
from models import ModelError, RunBudget
from orchestration.adaptive import AdaptiveRun
from orchestration.reports import Report
from monitoring.report import measure_host, resources
from scripts.benchmark import make_gateway, task_engine


FIXTURES = Path(__file__).with_name("fixtures") / "bilingual_tasks.json"
DIMENSIONS = ("accuracy", "completeness", "grounding", "language_and_usability")


class ManagerOutput:
    """Capture the manager's own response, before its display is joined to workers' text."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.agent = None
        self.text = None

    async def generate(self, **kwargs):
        reply = await self.gateway.generate(**kwargs)
        if kwargs["agent"] == self.agent:
            self.text = reply.text
        return reply


def checks_for(case, answer):
    return {name: bool(re.search(pattern, answer, re.I)) for name, pattern in case["checks"].items()}


async def run_case(case, gateway, capture, engine, timeout):
    started = time.monotonic()
    answer = ""
    error = None
    estimated = False
    if engine is None:
        budget = RunBudget(max_tokens=4000, timeout_seconds=timeout)
        try:
            response = await gateway.generate(
                agent="evaluation",
                system="Answer the supplied task concisely in the requested language using only its records.",
                prompt=case["prompt"], budget=budget, max_output_tokens=256, allow_external=False,
            )
            answer = response.text
            estimated = response.estimated
        except ModelError as exc:
            error = str(exc)
        usage = budget.snapshot()
    else:
        capture.agent = engine.registry["manager"].model
        capture.text = None
        key = await engine.submit(case["prompt"], workers=[case["worker"]])
        job = await engine.wait(key)
        usage = job["usage"] or {}
        if job["status"] == "completed":
            answer = Report.parse(capture.text).display()
        else:
            error = job["error"] or job["status"]
        estimated = any(e["detail"].get("estimated", False) for e in engine.store.events(key)
                        if e["kind"] == "model.call")
    simulated = gateway.settings.provider == "mock"
    return {
        "id": case["id"], "language": case["language"], "worker": case["worker"] if engine else None,
        "prompt": case["prompt"], "reference": case["reference"], "answer": answer, "error": error,
        "seconds": round(time.monotonic() - started, 3), "usage": usage, "estimated": estimated,
        "checks": None if simulated else checks_for(case, answer),
        "human_review": {name: None for name in DIMENSIONS},
    }


async def run_adaptive_case(case, gateway, runtime, store, mode, timeout):
    started = time.monotonic()
    conversation = store.create_conversation("default", case["id"], actor="user")["id"]
    run_id = (await runtime.submit("default", conversation, case["prompt"], mode=mode, actor="user"))["id"]
    async with asyncio.timeout(timeout + 5):
        while store.status("default", conversation, run_id) in ACTIVE:
            await asyncio.sleep(0.025)
    record = store.run("default", conversation, run_id)
    events = store.events("default", conversation, run_id, limit=100)
    result = record["result"] or {}
    answer = result.get("answer", "")
    simulated = gateway.settings.provider == "mock" or result.get("simulated", False)
    return {
        "id": case["id"], "language": case["language"], "prompt": case["prompt"],
        "reference": case["reference"], "answer": answer, "error": record["error"],
        "seconds": round(time.monotonic() - started, 3), "usage": record["usage"],
        "estimated": any(e["detail"].get("estimated") for e in events if e["kind"] == "model.call"),
        "plan": record["plan"], "verification": result.get("verification"),
        "sources": result.get("sources", []), "checks": None if simulated else checks_for(case, answer),
        "human_review": {name: None for name in DIMENSIONS},
    }


async def evaluate(gateway, cases, mode, timeout, gpu=False):
    capture = ManagerOutput(gateway)
    async with task_engine(capture, mode, 1, timeout) as engine, measure_host(gpu) as samples:
        started = time.monotonic()
        if mode in {"direct", "multi_agent", "auto"}:
            core = AdaptiveRun(engine.registry, gateway, engine.tools, engine.limits)
            runtime = ConversationRuns(engine.store, core, engine.limits)
            await runtime.start()
            try:
                rows = [await run_adaptive_case(case, gateway, runtime, engine.store.conversations, mode, timeout)
                        for case in cases]
            finally:
                await runtime.close()
        else:
            rows = [await run_case(case, gateway, capture, engine, timeout) for case in cases]
        wall = time.monotonic() - started
    checks = [value for row in rows for value in (row["checks"] or {}).values()]
    completed = sum(row["error"] is None for row in rows)
    completed_tokens = sum(row["usage"]["output_tokens"] for row in rows if row["error"] is None)
    return {
        "model": gateway.describe()["models"][gateway.settings.provider], "mode": mode,
        "execution_boundary": "conversation_runtime" if mode in {"direct", "multi_agent", "auto"} else mode,
        "submitted": len(rows), "completed": completed, "anchor_hits": sum(checks) if checks else None,
        "anchor_total": len(checks), "wall_seconds": round(wall, 3),
        "completed_output_tokens": completed_tokens,
        "completed_output_tokens_per_wall_second": round(completed_tokens / wall, 2),
        "cost_usd": round(sum(row["usage"].get("cost_usd", 0) for row in rows), 8),
        "resources": resources(samples), "cases": rows,
    }


async def compare(gateways, modes, timeout, gpu):
    fixtures = FIXTURES.read_bytes()
    cases = json.loads(fixtures)
    return {
        "schema": 1, "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(), "fixtures_sha256": hashlib.sha256(fixtures).hexdigest(),
        "provider": gateways[0].settings.provider, "simulated": gateways[0].settings.provider == "mock",
        "timeout_seconds": timeout, "gpu_polling": gpu, "parallel_tasks": 1,
        "runs": [await evaluate(gateway, cases, mode, timeout, gpu)
                 for gateway in gateways for mode in modes],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("mock", "local"), default="mock")
    parser.add_argument("--model", action="append", help="Repeat for up to four installed model identifiers")
    parser.add_argument("--url", default=os.environ.get("MODEL_LOCAL_URL", "http://127.0.0.1:11434/v1"))
    parser.add_argument("--mode", choices=("model", "tasks", "both", "direct", "multi_agent", "adaptive", "auto"), default="both")
    parser.add_argument("--timeout", type=int, choices=range(1, 301), default=90, metavar="SECONDS")
    parser.add_argument("--gpu", action="store_true")
    args = parser.parse_args()
    models = args.model or [os.environ.get("MODEL_LOCAL_NAME", "qwen2.5:7b")]
    if len(models) > 4 or len(set(models)) != len(models) or (args.provider == "mock" and len(models) > 1):
        parser.error("Choose up to four distinct local models or one simulated model")
    try:
        gateways = [make_gateway(args.provider, model, args.url, args.timeout) for model in models]
    except ValueError as exc:
        parser.error(str(exc))
    modes = {"both": ("model", "tasks"), "adaptive": ("direct", "multi_agent")}.get(args.mode, (args.mode,))
    report = asyncio.run(compare(gateways, modes, args.timeout, args.gpu))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(run["submitted"] != run["completed"] for run in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
