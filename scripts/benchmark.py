"""Measure the local gateway or entire task graph using only built-in public fixtures."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from agents import AgentRegistry
from memory.store import Store
from models import Gateway, ModelError, RunBudget
from monitoring.report import measure_host, resources
from orchestration import Engine, EngineLimits
from orchestration.reports import Report
from tools.registry import ToolRegistry


# Expected values stay in the scorer process and never accompany the model request.
CASES = (
    ("arithmetic", "There are 13 shelves with 7 boxes each. How many boxes?", "91"),
    ("hebrew", "במחסן היו 18 מחברות, התקבלו 7 ונמסרו 4. כמה נותרו? ענה בספרות.", "21"),
    ("extraction", "Inventory records: amber 4, blue 9, silver 8. Which color has the most?", "blue"),
    ("order", "Sort 18, 3, 10, 7 in increasing order. Give the third number.", "10"),
)


@dataclass
class ManagerOutput:
    text: str | None = None


class BenchmarkGateway:
    """Observe the final manager reply of each benchmark task before display formatting."""

    def __init__(self, gateway, manager):
        self.gateway = gateway
        self.manager = manager
        self.output = ContextVar("benchmark_manager_output", default=None)

    async def generate(self, **kwargs):
        reply = await self.gateway.generate(**kwargs)
        output = self.output.get()
        if output is not None and kwargs["agent"] == self.manager:
            output.text = reply.text
        return reply


async def measured_task(engine, prompt, workers):
    # Engine.submit creates an asyncio task which inherits this observation. Retries
    # replace only this case's reply, even when identical prompts run in parallel.
    output = ManagerOutput()
    token = engine.gateway.output.set(output)
    try:
        key = await engine.submit(prompt, workers=workers)
    finally:
        engine.gateway.output.reset(token)
    job = await engine.wait(key)
    report = Report.parse(output.text) if job["status"] == "completed" else None
    estimated = any(e["detail"].get("estimated", False) for e in engine.store.events(key)
                    if e["kind"] == "model.call")
    return job, report, estimated


def make_gateway(provider, model, url, timeout, env=None, *, ollama_context=None):
    if provider not in {"local", "mock"}:
        raise ValueError("Benchmark supports mock and local providers")
    env = os.environ if env is None else env
    # A deployment's routing/fallback settings and credentials do not enter a benchmark.
    return Gateway.from_env({
        "MODEL_PROVIDER": provider, "MODEL_LOCAL_NAME": model,
        "MODEL_LOCAL_URL": url, "MODEL_LOCAL_SERVICE": env.get("MODEL_LOCAL_SERVICE", ""),
        "MODEL_TIMEOUT_SECONDS": str(timeout), "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1",
    }, ollama_context=ollama_context)


async def one_case(case, gateway, engine, timeout):
    label, question, expected = case
    started = time.monotonic()
    budget = RunBudget(max_tokens=4000, timeout_seconds=timeout)
    observed = ""
    error = None
    simulated = gateway.settings.provider == "mock"
    usage = {}
    estimated = False
    try:
        if engine is None:
            reply = await gateway.generate(
                agent="benchmark", system="Answer exactly with the requested number or single word.",
                prompt=question, allow_external=False, budget=budget, max_output_tokens=32,
            )
            observed = reply.text
            estimated = reply.estimated
        else:
            job, report, estimated = await measured_task(
                engine, question + " Make the summary field exactly the answer alone.", ["research", "software_engineer"])
            usage = job["usage"]
            if report is not None:
                observed = report.summary
            else:
                error = job["error"] or job["status"]
    except ModelError as exc:
        error = str(exc)
    if engine is None:
        usage = budget.snapshot()
    observed = observed.strip()
    # A shortened incorrect answer must still be distinguishable from an exact one.
    preview = observed if len(observed) <= 140 else observed[:139] + "…"
    return {
        "case": label, "wall_seconds": round(time.monotonic() - started, 4),
        "status": "failed" if error else "completed", "error": error,
        "correct": None if simulated else (not error and observed.casefold() == expected),
        "observed_answer": preview, "expected": expected,
        "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
        "uncertain_calls": usage.get("uncertain_calls", 0), "estimated": estimated,
        "calls": usage.get("calls", 0), "cost_usd": usage.get("cost_usd", 0),
    }


@asynccontextmanager
async def task_engine(gateway, mode, level, timeout):
    if mode == "model":
        yield None
        return
    with TemporaryDirectory(prefix="relay-benchmark-") as tmp:
        store = Store(Path(tmp) / "bench.db")
        try:
            registry = AgentRegistry.load()
            observer = BenchmarkGateway(gateway, registry["manager"].model)
            engine = Engine(store, observer, ToolRegistry(store, Path(tmp) / "files"),
                            EngineLimits(max_active=level, timeout_seconds=timeout),
                            registry=registry)
            await engine.start()
            try:
                yield engine
            finally:
                await engine.close()
        finally:
            store.close()


async def workload(gateway, mode, level, repeat, timeout, gpu):
    async with task_engine(gateway, mode, level, timeout) as engine, measure_host(gpu) as samples:
        slots = asyncio.Semaphore(level)
        async def limited(case):
            async with slots:
                return await one_case(case, gateway, engine, timeout)

        started = time.monotonic()
        results = await asyncio.gather(*(limited(case) for case in CASES * repeat))
        wall = time.monotonic() - started
    measured = [r for r in results if r["correct"] is not None]
    times = sorted(r["wall_seconds"] for r in results)
    completed = sum(r["status"] == "completed" for r in results)
    output_tokens = sum(r["output_tokens"] for r in results)
    completed_tokens = sum(r["output_tokens"] for r in results if r["status"] == "completed")
    return {
        "parallel": level, "submitted": len(results), "completed": completed,
        "wall_seconds": round(wall, 4), "requests_per_second": round(completed / wall, 3),
        "latency_p50_seconds": round(median(times), 4),
        "latency_p95_seconds": times[math.ceil(.95 * len(times)) - 1],
        "quality_exact": sum(r["correct"] for r in measured) if measured else None,
        "quality_total": len(measured), "output_tokens": output_tokens,
        "input_tokens": sum(r["input_tokens"] for r in results),
        "completed_output_tokens": completed_tokens,
        "output_tokens_per_wall_second": round(completed_tokens / wall, 2),
        "cost_usd": round(sum(r["cost_usd"] for r in results), 8),
        "resources": resources(samples), "cases": results,
    }


def levels(value):
    try:
        result = tuple(int(item) for item in value.split(","))
    except ValueError:
        result = ()
    if not 1 <= len(result) <= 4 or min(result) < 1 or max(result) > 4 or len(set(result)) != len(result):
        raise argparse.ArgumentTypeError("Choose distinct parallel levels between 1 and 4")
    return result


async def benchmark(gateway, mode, parallel, repeat, timeout, gpu=False):
    measurements = [await workload(gateway, mode, level, repeat, timeout, gpu) for level in parallel]
    cfg = gateway.describe()
    if cfg["provider"] == "mock":
        source = "mock"
    elif gateway.uses_injected_transport:
        source = "transport_fixture"
    elif gateway.settings.require_local_response_model and cfg["provider"] == "local":
        source = "response_name_checked_local"
    else:
        source = "unconfirmed"
    return {
        "evidence_class": source, "schema": 3, "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(), "provider": cfg["provider"],
        "model": cfg["models"][cfg["provider"]], "mode": mode, "simulated": cfg["provider"] == "mock",
        "repeat": repeat, "gpu_polling": gpu, "levels": measurements,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("mock", "local"), default="mock")
    parser.add_argument("--mode", choices=("model", "tasks"), default="model")
    parser.add_argument("--model", default=os.environ.get("MODEL_LOCAL_NAME", "qwen2.5:7b"))
    parser.add_argument("--url", default=os.environ.get("MODEL_LOCAL_URL", "http://127.0.0.1:11434/v1"))
    parser.add_argument("--parallel", type=levels, default=(1, 2))
    parser.add_argument("--repeat", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--timeout", type=int, choices=range(1, 301), default=90, metavar="SECONDS")
    parser.add_argument("--gpu", action="store_true", help="Sample visible NVIDIA devices or Apple Silicon GPU")
    parser.add_argument("--require-exact", action="store_true",
                        help="Fail the run if any local-model fixture answer is not an exact match")
    args = parser.parse_args()
    if args.require_exact and args.provider != "local":
        parser.error("--require-exact requires --provider local")
    try:
        gateway = make_gateway(args.provider, args.model, args.url, args.timeout)
    except ValueError as exc:
        parser.error(str(exc))
    report = asyncio.run(benchmark(gateway, args.mode, args.parallel, args.repeat, args.timeout, args.gpu))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(any(row["completed"] != row["submitted"]
                   or (args.require_exact and row["quality_exact"] != row["submitted"])
                   for row in report["levels"]))


if __name__ == "__main__":
    raise SystemExit(main())
