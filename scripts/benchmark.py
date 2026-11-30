"""Measure the local gateway or entire task graph using only built-in public fixtures."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from agents import AgentRegistry
from memory.store import Store
from models import Gateway, ModelError, RunBudget
from monitoring.host import nvidia, snapshot
from orchestration import Engine, EngineLimits
from tools.registry import ToolRegistry


# Expected values stay in the scorer process and never accompany the model request.
CASES = (
    ("arithmetic", "There are 13 shelves with 7 boxes each. How many boxes?", "91"),
    ("hebrew", "במחסן היו 18 מחברות, התקבלו 7 ונמסרו 4. כמה נותרו? ענה בספרות.", "21"),
    ("extraction", "Inventory records: amber 4, blue 9, silver 8. Which color has the most?", "blue"),
    ("order", "Sort 18, 3, 10, 7 in increasing order. Give the third number.", "10"),
)


def make_gateway(provider, model, url, timeout, env=None):
    if provider not in {"local", "mock"}:
        raise ValueError("Benchmark supports mock and local providers")
    env = os.environ if env is None else env
    # A deployment's routing/fallback settings and credentials do not enter a benchmark.
    return Gateway.from_env({
        "MODEL_PROVIDER": provider, "MODEL_LOCAL_NAME": model,
        "MODEL_LOCAL_URL": url, "MODEL_LOCAL_SERVICE": env.get("MODEL_LOCAL_SERVICE", ""),
        "MODEL_TIMEOUT_SECONDS": str(timeout),
    })


def cpu_counters():
    try:
        fields = Path("/proc/stat").read_text().splitlines()[0].split()
        values = list(map(int, fields[1:9]))
        return sum(values), values[3] + values[4]
    except (OSError, ValueError, IndexError):
        return None


def linux_memory():
    try:
        info = {}
        for row in Path("/proc/meminfo").read_text().splitlines():
            field, value = row.split(":", 1)
            if field in {"MemAvailable", "MemTotal"}:
                info[field] = int(value.split()[0]) / 1024
        return round(info["MemTotal"] - info["MemAvailable"], 1)
    except (OSError, KeyError, ValueError, IndexError):
        return None


def host_reading(gpu):
    reading = snapshot()
    devices = []
    if gpu:
        for line in nvidia():
            try:
                index, line = line.split(",", 1)
                name, utilization, used, total = line.rsplit(",", 3)
                devices.append({"index": int(index), "name": name.strip(), "utilization_pct": float(utilization),
                                "used_mib": float(used), "total_mib": float(total)})
            except ValueError:
                continue
    return {"client": reading, "system_used_ram_mib": linux_memory(),
            "cpu": cpu_counters(), "gpus": devices}


async def sample_host(done, samples, gpu):
    while not done.is_set():
        samples.append(await asyncio.to_thread(host_reading, gpu))
        try:
            await asyncio.wait_for(done.wait(), timeout=.5)
        except TimeoutError:
            continue


def resources(samples):
    first, last = samples[0], samples[-1]
    cpu_pct = None
    if first["cpu"] and last["cpu"]:
        ticks = last["cpu"][0] - first["cpu"][0]
        if ticks > 0:
            cpu_pct = round((1 - (last["cpu"][1] - first["cpu"][1]) / ticks) * 100, 1)
    devices = {}
    for sample in samples:
        for gpu in sample["gpus"]:
            entry = devices.setdefault(gpu["index"], gpu.copy())
            for field in ("utilization_pct", "used_mib"):
                entry[field] = max(entry[field], gpu[field])
    return {
        "samples": len(samples),
        "client_cpu_seconds": round(last["client"]["cpu_seconds"] - first["client"]["cpu_seconds"], 3),
        "client_process_lifetime_peak_rss_mib": last["client"]["process_peak_rss_mib"],
        "system_load_1m_end": last["client"]["load_1m"],
        "system_cpu_busy_pct": cpu_pct,
        "system_peak_used_ram_mib": max((s["system_used_ram_mib"] for s in samples
                                         if s["system_used_ram_mib"] is not None), default=None),
        "nvidia_observed_peaks": [devices[index] for index in sorted(devices)],
    }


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
            key = await engine.submit(question + " Make the summary field exactly the answer alone.",
                                      workers=["research", "software_engineer"])
            while (job := engine.store.task(key))["status"] in {"queued", "running"}:
                await asyncio.sleep(.01)
            usage = job["usage"]
            if job["status"] == "completed":
                observed = job["result"].splitlines()[0]
            else:
                error = job["error"] or job["status"]
            events = engine.store.events(key)
            estimated = any(e["detail"].get("estimated", False) for e in events if e["kind"] == "model.call")
    except ModelError as exc:
        error = str(exc)
    if engine is None:
        usage = budget.snapshot()
    return {
        "case": label, "wall_seconds": round(time.monotonic() - started, 4),
        "status": "failed" if error else "completed", "error": error,
        "correct": None if simulated else (not error and observed.strip().casefold() == expected),
        "observed_answer": observed[:140], "expected": expected,
        "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
        "uncertain_calls": usage.get("uncertain_calls", 0), "estimated": estimated,
        "calls": usage.get("calls", 0), "cost_usd": usage.get("cost_usd", 0),
    }


async def workload(gateway, mode, level, repeat, timeout, gpu):
    with TemporaryDirectory(prefix="relay-benchmark-") as tmp:
        engine = None
        store = None
        if mode == "tasks":
            store = Store(Path(tmp) / "bench.db")
            engine = Engine(store, gateway, ToolRegistry(store, Path(tmp) / "files"),
                            EngineLimits(max_active=level, timeout_seconds=timeout),
                            registry=AgentRegistry.load())
            await engine.start()
        slots = asyncio.Semaphore(level)
        async def limited(case):
            async with slots:
                return await one_case(case, gateway, engine, timeout)

        done = asyncio.Event()
        samples = [await asyncio.to_thread(host_reading, gpu)]
        sampler = asyncio.create_task(sample_host(done, samples, gpu))
        started = time.monotonic()
        try:
            results = await asyncio.gather(*(limited(case) for case in CASES * repeat))
            wall = time.monotonic() - started
        finally:
            done.set()
            await sampler
            if engine is not None:
                await engine.close()
                store.close()
        samples.append(await asyncio.to_thread(host_reading, gpu))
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
    return {
        "schema": 1, "timestamp_utc": datetime.now(timezone.utc).isoformat(),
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
    parser.add_argument("--gpu", action="store_true", help="Sample NVIDIA devices visible to nvidia-smi")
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
