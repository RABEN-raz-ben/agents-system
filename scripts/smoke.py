"""Exercise a deployed mock workbench over loopback using a separate synthetic project."""

import argparse
import json
import os
import re
import time
from uuid import uuid4
import httpx

from scripts.config import load_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument(
        "--verify-task",
        help="Check the persisted ID printed by a prior run after restarting",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid local port")
    load_env()
    with httpx.Client(
        base_url=f"http://127.0.0.1:{args.port}",
        trust_env=False,
        follow_redirects=False,
        timeout=5,
    ) as client:

        def call(method, url, role="OPERATOR", **options):
            response = client.request(
                method,
                url,
                headers={"Authorization": "Bearer " + os.environ[role + "_TOKEN"]},
                **options,
            )
            response.raise_for_status()
            return response.json()

        if args.verify_task:
            if not re.fullmatch(r"[0-9a-f]{32}", args.verify_task):
                parser.error("Invalid task ID")
            saved = call("GET", "/api/tasks/" + args.verify_task)
            if saved["status"] != "completed" or not saved["result"]:
                raise SystemExit("Persisted result missing")
            print(json.dumps({"persisted": saved["id"], "status": saved["status"]}))
            return
        session = call("GET", "/api/session")
        models = session["models"]
        if (
            models["provider"] != "mock"
            or any(v != "mock" for v in models["routes"].values())
            or models["fallback"]
        ):
            raise SystemExit(
                "This smoke test requires Mock, no alternate routes and no fallback."
            )
        project = "smoke-" + uuid4().hex[:12]
        payload = {
            "project": project,
            "prompt": "Review this synthetic project plan.",
            "workers": ["research", "software_engineer"],
        }
        denied = client.post(
            "/api/tasks",
            json=payload,
            headers={"Authorization": "Bearer " + os.environ["VIEWER_TOKEN"]},
        )
        if denied.status_code != 403:
            raise SystemExit("Read-only role check failed")
        key = call("POST", "/api/tasks", json=payload)["id"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = call("GET", "/api/tasks/" + key)
            if job["status"] not in {"queued", "running"}:
                break
            time.sleep(0.1)
        else:
            raise SystemExit("Task wait exceeded 30 seconds")
        events = call("GET", f"/api/tasks/{key}/events")
        completed = [e["detail"] for e in events if e["kind"] == "node.completed"]
        if (
            job["status"] != "completed"
            or not job["result"]
            or len(completed) < 4
            or max(n["depth"] for n in completed) < 2
        ):
            raise SystemExit("Delegation or consolidation check failed")
        print(
            json.dumps(
                {
                    "project": project,
                    "task": key,
                    "status": job["status"],
                    "completed_nodes": len(completed),
                    "cost_usd": job["usage"]["cost_usd"],
                }
            )
        )


if __name__ == "__main__":
    main()
