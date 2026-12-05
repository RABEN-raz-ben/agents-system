"""Poll for browser control and supervise a dedicated, local-model Worker."""

import argparse
import asyncio
import json
import os
import signal
import sys
from pathlib import Path

from .client import CoordinatorClient, CoordinatorDenied, CoordinatorUnavailable

CONTROL_PATH = "/api/cluster/worker/personal-learning-control"
POLL_SECONDS = 60
MODEL = "qwen2.5:7b"


def worker_environment(config):
    env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "USER", "LOGNAME") if key in os.environ}
    env.update(
        PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        RELAY_COORDINATOR_URL=config["origin"],
        RELAY_WORKER_ID=config["worker_id"],
        RELAY_WORKER_TOKEN=config["token"],
        RELAY_WORKER_MODELS=MODEL,
        RELAY_WORKER_MODEL_URL="http://127.0.0.1:11434/v1",
        RELAY_WORKER_LEARNING_PROFILE="balanced",
        RELAY_WORKER_CONTEXT_TOKENS="8192",
        RELAY_WORKER_MAX_TOKENS="12000",
        RELAY_WORKER_CASE_SECONDS="60",
        RELAY_WORKER_WORKFLOW="1",
    )
    return env


async def control(client, running):
    reply = await client.call("POST", CONTROL_PATH, {"running": running})
    if not isinstance(reply, dict) or type(reply.get("enabled")) is not bool:
        raise CoordinatorUnavailable("Invalid personal learning control receipt")
    return reply["enabled"]


async def _drain(process, client):
    if process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        await control(client, True)
    except (CoordinatorDenied, CoordinatorUnavailable):
        pass
    try:
        await asyncio.wait_for(process.wait(), timeout=90)
    except TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


async def supervise(client, start_worker, stop, interval=POLL_SECONDS):
    process = None
    try:
        if stop.is_set() or not await control(client, False):
            return
        process = await start_worker()
        while not stop.is_set() and process.returncode is None:
            if not await control(client, True):
                break
            try:
                await asyncio.wait_for(stop.wait(), interval)
            except TimeoutError:
                continue
    finally:
        if process is not None:
            await _drain(process, client)
            try:
                await control(client, False)
            except (CoordinatorDenied, CoordinatorUnavailable):
                pass


async def _run(config):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    loop.add_signal_handler(signal.SIGINT, stop.set)
    env = worker_environment(config)

    async def start_worker():
        return await asyncio.create_subprocess_exec(
            sys.executable, "-m", "relay_cluster.worker", env=env, cwd=config.get("worker_checkout"))

    async with CoordinatorClient(config["origin"], config["worker_id"], config["token"],
                                 timeout=10) as client:
        try:
            await supervise(client, start_worker, stop)
        except (CoordinatorDenied, CoordinatorUnavailable) as error:
            print(str(error), file=sys.stderr)
            return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    if args.config.stat().st_mode & 0o077:
        parser.error("The Worker config must be private")
    return asyncio.run(_run(json.loads(args.config.read_text())))


if __name__ == "__main__":
    raise SystemExit(main())
