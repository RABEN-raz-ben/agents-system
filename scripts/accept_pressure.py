"""Bounded, disposable tests for HTTP admission, schedule deduplication and OCI limits."""

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Event, Timer

import httpx

from backend.app import create_app
from execution.sandbox import ContainerSandbox, SandboxError


async def exercise_http(root):
    keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    app = create_app({**keys, "DATA_DIR": str(root), "TASK_ACTIVE": "2", "TASK_QUEUED": "4",
                      "TASK_TIMEOUT_SECONDS": "1", "MODEL_MOCK_DELAY_MS": "1500"})
    admin = {"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}
    operator = {"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test",
                                     headers=operator) as client:
            (await client.post("/api/automations/kill-switch", headers=admin, json={"enabled": True})).raise_for_status()
            auto = "/api/projects/default/automations"
            review = await client.post(auto + "/review", json={"title": "Concurrent local receipt",
                "trigger": {"kind": "event", "event": "project.audit"}, "steps": [{"id": "summary", "action": "project.summary"}]})
            review.raise_for_status()
            draft = review.json()
            schedule = await client.post(auto, headers=admin, json={name: draft[name] for name in ("definition", "approval")})
            schedule.raise_for_status()
            route = auto + "/" + schedule.json()["id"] + "/run"
            duplicates = await asyncio.gather(*(client.post(route, json={"idempotency_key": "audit-shared-key"}) for _ in range(32)))
            ids = {entry.raise_for_status().json()["id"] for entry in duplicates}
            if len(ids) != 1:
                raise AssertionError("Concurrent duplicates produced multiple run IDs")
            distinct = await asyncio.gather(*(client.post(route, json={"idempotency_key": "overlap-" + str(i)}) for i in range(12)))
            overlap = Counter(entry.status_code for entry in distinct)
            if set(overlap) - {202, 409} or overlap[202] > 1 or not overlap[409]:
                raise AssertionError(f"Unexpected overlapping run admission: {overlap}")

            submitted = await asyncio.gather(*(client.post("/api/tasks", json={"prompt": "Test queue admission"}) for _ in range(24)))
            responses = Counter(row.status_code for row in submitted)
            if responses != {202: 6, 429: 18}:
                raise AssertionError(f"Unexpected task admission: {responses}")
            task_paths = ["/api/tasks/" + row.json()["id"] for row in submitted if row.status_code == 202]
            ready = (await client.get("/api/readiness")).raise_for_status().json()["scheduler"]
            if (ready["running"], ready["queued"]) != (2, 4):
                raise AssertionError(f"Unexpected task pressure: {ready}")
            cancelled = (await client.post(task_paths[0] + "/cancel")).raise_for_status().json()
            if cancelled["status"] != "cancelled":
                raise AssertionError("Running task could not be cancelled")
            async with asyncio.timeout(7):
                while True:
                    terminal = [(await client.get(path)).raise_for_status().json() for path in task_paths]
                    if all(row["status"] not in {"queued", "running"} for row in terminal):
                        break
                    await asyncio.sleep(.25)
            states = Counter(row["status"] for row in terminal)
            errors = {row["error"] for row in terminal if row["status"] == "failed"}
            if states != {"failed": 5, "cancelled": 1} or not errors <= {"Task deadline reached", "Task model deadline reached"}:
                raise AssertionError(f"Unexpected task timeouts: {states}, {errors}")
            after = (await client.get("/api/readiness")).raise_for_status().json()["scheduler"]
            if after["running"] or after["queued"]:
                raise AssertionError("Task slots did not drain after cancellation and timeout")
            return {"pressure": dict(responses), "state_at_peak": ready, "terminal": dict(states),
                    "deadline_errors": sorted(errors),
                    "duplicate_requests": len(duplicates), "unique_duplicate_run_ids": len(ids),
                    "overlapping_submissions": dict(overlap), "drained": True, "inference": "mock"}


def exercise_oci(args):
    sandbox = ContainerSandbox(image=args.image, engine=args.engine)
    source = {"probe.py": b"from time import sleep\nsleep(8)\n"}
    command = ("python", "probe.py")

    def require_error(code, files, **options):
        try:
            sandbox.run(files, command, **options)
        except SandboxError as error:
            if error.code == code:
                return code
            raise
        raise AssertionError("Sandbox failed to enforce " + code)

    timeout = require_error("sandbox_timeout", source, timeout=2)
    output = require_error("sandbox_output_limit", {"probe.py": b"print('x' * 262144)\n"}, timeout=8)
    stop = Event()
    timer = Timer(1.5, stop.set)
    timer.start()
    try:
        cancelled = require_error("sandbox_cancelled", source, timeout=8, cancel=stop)
    finally:
        timer.cancel()
        timer.join()
    storage = sandbox.run({"probe.py": b"""import errno
import os
with open("quota.bin", "wb") as handle:
    try:
        os.posix_fallocate(handle.fileno(), 0, 25 * 1024 * 1024)
    except OSError as error:
        if error.errno != errno.ENOSPC:
            raise
        print("workspace quota reached")
    else:
        raise RuntimeError("workspace exceeded its quota")
"""}, command, timeout=8)
    if storage.exit_code or storage.stdout.strip() != "workspace quota reached":
        raise AssertionError("Workspace storage quota was not observed")
    clean = sandbox.run({"probe.py": b"print('ready')\n"}, command, timeout=8)
    if clean.exit_code or clean.stdout.strip() != "ready":
        raise AssertionError("A clean isolated job could not run after the resource checks")
    return {"image": args.image, "enforced": [timeout, output, cancelled, "workspace_enospc"],
            "subsequent_job": "passed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="relay-pressure-") as name:
        report = {"http": asyncio.run(exercise_http(Path(name))), "sandbox": exercise_oci(args)}
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
