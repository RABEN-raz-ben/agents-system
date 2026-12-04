"""Run one diagnostic pair on a disposable Coordinator and an installed loopback model."""

import argparse
import asyncio
import json
import os

from models import ModelError
from models.hardware import NativeHardwareProbe
from relay_cluster.db import ClusterError, Database
from relay_cluster.learning import Learning
from relay_cluster.learning_protocol import SECONDS, TOKENS
from relay_cluster.learning_worker import PROFILES, learning_status
from relay_cluster.queue import Queue
from relay_cluster.routing import LEASE_SECONDS, model_context
from relay_cluster.worker import Settings, _checkout_revision
from relay_cluster.worker_tasks import TaskRefused, execute_task, hardware_summary, local_inventory, runtime_device_digest
from scripts.cluster_test_database import temporary_database


async def _renew(queue, worker, job):
    while True:
        await asyncio.sleep(LEASE_SECONDS / 3)
        await asyncio.to_thread(queue.renew, worker, job["id"], job["lease_token"])


async def smoke(model, endpoint):
    revision = _checkout_revision()
    if revision["dirty"]:
        raise ValueError("Run the smoke from a clean checkout")
    if os.getenv("RELAY_LEARNING_ARTIFACT_IMAGE"):
        raise ValueError("Unset RELAY_LEARNING_ARTIFACT_IMAGE for the structured-only smoke")
    settings = Settings.from_env({"RELAY_WORKER_MODELS": model, "RELAY_WORKER_MODEL_URL": endpoint,
                                  "RELAY_WORKER_LEARNING_PROFILE": "balanced"})
    if settings.models != (model,):
        raise ValueError("Choose exactly one installed model")
    probe = NativeHardwareProbe()
    installed = await local_inventory(endpoint, settings.models, learning_max_weight_mib=PROFILES["balanced"].weight_mib)
    observed = probe()
    hardware = hardware_summary(observed)
    hardware["learning"] = learning_status(settings, revision, observed, hardware, installed)
    if device := runtime_device_digest(observed):
        hardware["device_digest"] = device
    if not any(model_context(pin, learning=True) >= 8192 for pin in installed):
        return {"status": "blocked", "reason": "suitable_loopback_model_unavailable"}
    if not hardware["learning"]["ready"]:
        return {"status": "blocked", "reason": hardware["learning"]["reason"]}

    with temporary_database() as (url, _):
        db = Database(url, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        try:
            db.migrate()
            queue = Queue(db)
            learning = Learning(db)
            worker = "smoke"
            queue.register_project("smoke", daily_tokens=100_000)
            queue.enroll(worker, ["smoke"], ["learning"], max_tokens=TOKENS)
            learning.configure("smoke", 0, True, False, adaptive_enabled=True)
            for _ in range(2):
                queue.heartbeat(worker, hardware, installed, revision["sha"])
                job = queue.claim(worker) or queue.claim(worker)
                if job is None or job["attempt"] != 1:
                    return {"status": "blocked", "reason": "lease_unavailable"}
                renewal = asyncio.create_task(_renew(queue, worker, job))
                try:
                    result = await execute_task(job, settings=settings, revision=revision, timeout=SECONDS,
                                                max_tokens=TOKENS, probe=probe)
                    if _checkout_revision() != revision:
                        return {"status": "blocked", "reason": "checkout_changed"}
                    queue.finish(worker, job["id"], job["lease_token"], True, result)
                    if result["cases"][0]["status"] != "answered":
                        return {"status": "incomplete", "reason": result["cases"][0]["status"]}
                finally:
                    renewal.cancel()
                    await asyncio.gather(renewal, return_exceptions=True)
            snapshot = learning.view("smoke")["experiments"][0]
            return {"status": "one_diagnostic_pair", "scope": snapshot["research"]["scope"],
                    "observations": snapshot["observations"], "capacity": {"tokens": 2 * TOKENS, "seconds": 2 * SECONDS}}
        finally:
            db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--endpoint", default=Settings.model_url)
    args = parser.parse_args()
    try:
        result = asyncio.run(asyncio.wait_for(smoke(args.model, args.endpoint), timeout=150))
    except (ClusterError, ModelError, TaskRefused, TimeoutError, OSError, RuntimeError, ValueError):
        result = {"status": "blocked", "reason": "local_prerequisite_or_execution_failed"}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "one_diagnostic_pair" else 1


if __name__ == "__main__":
    raise SystemExit(main())
