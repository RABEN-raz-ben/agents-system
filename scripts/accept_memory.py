"""Real local continuation of a disposable software project across a Relay restart."""

import argparse
import asyncio
from io import BytesIO
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx

from backend.app import create_app
from scripts.accept_engineering import stop, wait_ready

KEY = "relay-field-notes-v1"
GOAL = """Continue the existing Field Notes software project. Make a small update to its
offline static index.html. Keep the heading Field Notes and add a paragraph with id
project-status saying 'Project continued'. Preserve the file at the project root, leave
build_outputs empty and use no dependencies. Verify that exact text in the browser
at 390 and 1280 pixels. Use earlier decisions where relevant."""


async def exercise(root, args):
    tokens = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    config = {**tokens, "DATA_DIR": str(root / "data"), "MODEL_PROVIDER": "local",
              "MODEL_LOCAL_NAME": args.model, "MODEL_LOCAL_URL": args.model_url,
              "MODEL_TIMEOUT_SECONDS": "75", "TASK_TIMEOUT_SECONDS": "185", "TASK_TOKENS": "58000",
              "RELAY_EXECUTION_SOCKET": str(root / "relay.sock")}
    if args.embed_url:
        config.update(MEMORY_EMBED_URL=args.embed_url, MEMORY_EMBED_MODEL=args.model)
    admin = {"Authorization": "Bearer " + tokens["ADMIN_TOKEN"]}
    operator = {"Authorization": "Bearer " + tokens["OPERATOR_TOKEN"]}
    project = "/api/projects/field-notes-memory"
    other = "/api/projects/other-project"
    memory = project + "/memory"
    report = {"model": args.model, "retrieval": None, "interrupted": None, "resumed": None}

    def save():
        (args.output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    async def send(client, method, path, body=None, *, status=200, headers=operator):
        response = await client.request(method, path, json=body, headers=headers)
        if response.status_code != status:
            raise RuntimeError(f"{method} {path} got {response.status_code}: {response.text[:500]}")
        return response.json()

    async def until(client, path, check):
        async with asyncio.timeout(198):
            while True:
                row = await send(client, "GET", path)
                if check(row) or row["status"] in {"failed", "completed", "interrupted", "cancelled"}:
                    return row
                await asyncio.sleep(.35)

    app = create_app(config)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test") as client:
            for project_id in ("field-notes-memory", "other-project"):
                await send(client, "POST", "/api/projects", {"id": project_id, "title": project_id}, status=201)
            body = {"title": "Field Notes client storage key", "category": "decision", "model_context": True}
            decision = await send(client, "POST", memory, dict(body, content=f"Use the exact client storage key {KEY}."), status=201)
            await send(client, "POST", other + "/memory", dict(body, content="Use other-project-only-key."), status=201)
            source = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><h1>Field Notes</h1>"
            await send(client, "POST", project + "/engineering/actions", {
                "operation": "files.write",
                "arguments": {"path": "index.html", "content": source, "expected_sha256": None},
            }, headers=admin)
            indexed = await send(client, "POST", memory + "/repository/refresh", {"model_context": True})
            assert indexed["added"] == 1, indexed
            first_chat = await send(client, "POST", project + "/conversations", {"title": "Field Notes continuity"}, status=201)
            chat = project + f"/conversations/{first_chat['id']}"
            answer = await send(client, "POST", chat + "/messages", {
                "mode": "direct", "prompt": "Which client storage key did we choose for Field Notes? Quote it exactly.",
            }, status=202)
            first_run = await until(client, chat + f"/runs/{answer['id']}", lambda row: False)
            report["retrieval"] = {"status": first_run["status"], "result": first_run["result"], "error": first_run["error"]}
            save()
            result = first_run["result"] or {}
            assert first_run["status"] == "completed" and result.get("simulated") is False, first_run["error"]
            assert KEY in result["answer"] and "other-project-only-key" not in json.dumps(result)
            assert any(source["id"] == decision["id"] and source["revision"] == 1 for source in result["memory"]["items"])
            if args.embed_url:
                assert result["memory"]["method"] == "hybrid", result["memory"]
            dispatched = await send(client, "POST", chat + "/messages", {"mode": "engineering", "prompt": GOAL}, status=202)
            run_path = chat + f"/runs/{dispatched['id']}"
            designed = await until(client, run_path, lambda row: row["steps"].get("design", {}).get("checkpoint"))
            design = designed["steps"].get("design", {})
            report["before_restart"] = {"status": designed["status"], "design": design, "error": designed["error"]}
            save()
            assert designed["status"] == "running" and design.get("checkpoint"), designed["error"]
            interrupted = await send(client, "POST", run_path + "/cancel")
            report["interrupted"] = {"status": interrupted["status"], "id": interrupted["id"],
                                     "design_attempts": design["attempts"], "checkpoint": design["checkpoint"]}
            save()
            assert interrupted["status"] == "cancelled" and interrupted["resumable"]

    restarted = create_app(config)
    async with restarted.router.lifespan_context(restarted):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url="http://relay.test") as client:
            previous = await send(client, "GET", run_path)
            assert previous["steps"]["design"] == design
            queued = await send(client, "POST", run_path + "/resume", status=202)
            assert queued["id"] == dispatched["id"]
            final = await until(client, run_path, lambda row: False)
            report["resumed"] = {"status": final["status"], "id": final["id"], "error": final["error"],
                                 "result": final["result"], "design_attempts": final["steps"]["design"]["attempts"]}
            save()
            assert final["status"] == "completed", final["error"]
            assert final["steps"]["design"] == design
            result = final["result"]
            assert result["verification"]["status"] == "passed" and result["engineering"]["browser"]["passed"]
            assert result["simulated"] is False
            async with httpx.AsyncClient(trust_env=False, timeout=5) as preview:
                archive = await preview.get(result["delivery"]["download_url"])
                archive.raise_for_status()
            with ZipFile(BytesIO(archive.content)) as delivered:
                html = delivered.read("index.html").decode()
                assert "Field Notes" in html and "Project continued" in html
            report["download_verified"] = True
            learned = await send(client, "GET", memory + "?trust=observed")
            labels = {item["category"] for item in learned["items"] if item["source"]["locator"] == final["id"]}
            assert labels == {"workflow", "solution"}, labels
            report["learned"] = sorted(labels)
            save()
    print(args.output / "acceptance.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Immutable ID of the already provisioned execution image")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--embed-url", help="Optional already provisioned loopback Ollama /api/embed endpoint")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="relay-memory-", dir="/tmp") as directory:
        root = Path(directory)
        process = subprocess.Popen([
            sys.executable, "-m", "execution.broker", "--socket", str(root / "relay.sock"),
            "--root", str(root / "broker"), "--image", args.image,
        ])
        try:
            wait_ready(process, (root / "relay.sock").is_socket)
            asyncio.run(exercise(root, args))
        finally:
            stop(process)


if __name__ == "__main__":
    main()
