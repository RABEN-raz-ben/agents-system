"""Real-model Phase 2 acceptance through Relay HTTP, the Unix broker and sandboxed Chromium."""

from contextlib import closing
from io import BytesIO
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

import httpx

from execution.browser import BrowserCheck, check_browser
from execution.protocol import digest, fingerprint
from execution.sandbox import ContainerSandbox

STATIC = """Build a polished, small responsive offline web app named Field Notes. Use index.html,
styles.css and app.js with no dependencies. Add package.json with an npm build command using
node build.js. The build script should create the dist directory and copy exactly index.html,
styles.css and app.js into it. Declare all three dist outputs and test that build.
Show the Field Notes
heading, a labeled note input with ID note, a button with ID add, and a visible note list with ID
entries. When I enter Moss log and click Add, it should appear in the note list. Add an empty state
and a live note count. Your browser plan must confirm this behavior by filling #note with Moss log,
clicking #add, and expecting Moss log to be visible in #entries. Check a mobile and a desktop viewport.
Deliver the whole working static project locally."""
SQLITE = """Build Field Notes as a complete small web app in a single app.py. Use a single-file design. No dependencies.
Start Python's HTTPServer with serve_forever at 127.0.0.1:4173. Put do_GET and do_POST
on a BaseHTTPRequestHandler subclass. Before serving, create the notes table
in SQLite. Use parameterized SQL and store the database in the current working directory.
GET / must render an HTML page with a viewport meta tag, h1 Field Notes, a standard form with
method POST and action /, input id and name note, submit button id add, and a list id entries
with stored notes escaped via html.escape. JavaScript is unnecessary. POST / must parse the
form-encoded note, insert it and respond with a 303 redirect to /.
In the browser, fill #note with "Moss log", click #add, and expect "Moss log" in #entries.
Then navigate to / and expect "Moss log" in #entries. Verify at mobile and desktop widths."""


def wait_ready(process, check, *, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("A disposable acceptance service exited during startup")
        try:
            if check():
                return
        except (OSError, httpx.TransportError):
            pass
        time.sleep(.15)
    raise RuntimeError("A disposable acceptance service did not become ready")


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def value(response):
    response.raise_for_status()
    return response.json()


def run(args):
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="relay-eng-", dir="/tmp") as ephemeral, closing(socket.socket()) as listener:
        runtime = Path(ephemeral)
        broker_socket = runtime / "relay.sock"
        broker = app = None
        receipt = output / "acceptance.json"
        try:
            broker = subprocess.Popen([
                sys.executable, "-m", "execution.broker", "--socket", str(broker_socket),
                "--root", str(runtime / "broker"), "--image", args.image, "--engine", args.engine,
            ])
            wait_ready(broker, broker_socket.is_socket)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            address = f"http://127.0.0.1:{listener.getsockname()[1]}"
            keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            config = {**keys, "DATA_DIR": str(runtime / "state"), "RELAY_EXECUTION_SOCKET": str(broker_socket),
                      "MODEL_PROVIDER": "local", "MODEL_LOCAL_URL": args.model_url, "MODEL_LOCAL_NAME": args.model,
                      "MODEL_TIMEOUT_SECONDS": "90", "TASK_TIMEOUT_SECONDS": "210", "TASK_TOKENS": "56000"}
            (runtime / "fixture.py").write_text(
                'import json, os\nfrom backend.app import create_app\n'
                'def app():\n    return create_app(json.loads(os.environ["RELAY_ACCEPTANCE_SETTINGS"]))\n'
            )
            app = subprocess.Popen([
                sys.executable, "-m", "uvicorn", "--app-dir", str(runtime), "--factory",
                "fixture:app", "--fd", str(listener.fileno()), "--no-access-log", "--log-level", "warning",
            ], env={**os.environ, "RELAY_ACCEPTANCE_SETTINGS": json.dumps(config)}, pass_fds=(listener.fileno(),))
            headers = {"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}
            with httpx.Client(base_url=address, headers=headers, trust_env=False, timeout=3) as client:
                wait_ready(app, lambda: client.get("/api/readiness").status_code == 200)
                value(client.post("/api/projects", json={"id": "field-notes", "title": "Field Notes"}))
                scope = "/api/projects/field-notes/conversations"
                chat = value(client.post(scope, json={"title": "Engineering acceptance"}))
                chat_path = f"{scope}/{chat['id']}"
                goal = STATIC if args.sample == "static" else SQLITE
                job = value(client.post(chat_path + "/messages", json={"prompt": goal, "mode": "engineering"}))
                run_path = f"{chat_path}/runs/{job['id']}"
                deadline = time.monotonic() + 220
                while time.monotonic() < deadline:
                    row = value(client.get(run_path))
                    if row["status"] not in {"queued", "running"}:
                        break
                    time.sleep(.8)
                events = value(client.get(run_path + "/events"))
                summary = {"status": row["status"], "error": row["error"], "model": args.model,
                           "plan": row["plan"], "usage": row["usage"], "events": events,
                           "verification": None}
                receipt.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
                if row["status"] != "completed":
                    summary["proposal_checkpoints"] = row["steps"]
                    receipt.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
                    raise RuntimeError(f"Relay engineering run ended {row['status']}: {row['error']}")
                if row["result"]["simulated"] or row["usage"]["cost_usd"] != 0:
                    raise RuntimeError("Expected real local inference with zero provider cost")
                result = row["result"]
                delivery = result["delivery"]
            # Preview origin receives no Relay Authorization header.
            with httpx.Client(trust_env=False, timeout=5) as preview:
                live_preview = bool(delivery["preview_url"])
                if args.sample == "static":
                    page = preview.get(delivery["preview_url"])
                    page.raise_for_status()
                    if "<iframe" not in page.text or "frame-src" not in page.headers["content-security-policy"]:
                        raise RuntimeError("Preview wrapper isolation is missing")
                    if not any(item["argv"] == ["npm", "run", "build"] and item["exit_code"] == 0
                               and "dist/index.html" in item["outputs"] for item in result["engineering"]["commands"]):
                        raise RuntimeError("The offline npm build did not produce the delivered preview")
                elif live_preview:
                    raise RuntimeError("Dynamic runtime should be available only inside its sandbox")
                archive = preview.get(delivery["download_url"])
                archive.raise_for_status()
                screenshot = preview.get(delivery["screenshot"]["screenshot_url"])
                screenshot.raise_for_status()
                if digest(archive.content) != delivery["sha256"] or digest(screenshot.content) != delivery["screenshot"]["sha256"]:
                    raise RuntimeError("Published artifact digest mismatch")
            with ZipFile(BytesIO(archive.content)) as project:
                files = {name: project.read(name) for name in project.namelist()}
            expected_entry = "dist/index.html" if args.sample == "static" else "app.py"
            if fingerprint(files) != delivery["source_sha256"] or expected_entry not in files:
                raise RuntimeError("The delivered ZIP does not contain the verified project")
            actions = [
                {"type": "expect_text", "selector": "h1", "text": "Field Notes"},
                {"type": "fill", "selector": "#note", "text": "Moss log"},
                {"type": "click", "selector": "#add"},
                {"type": "expect_text", "selector": "#entries", "text": "Moss log"},
            ]
            if args.sample == "sqlite":
                actions.extend([{"type": "navigate", "path": "/"}, actions[-1]])
            independent, _ = check_browser(
                ContainerSandbox(image=args.image, engine=args.engine), files,
                BrowserCheck.model_validate({"server": "static" if args.sample == "static" else "python",
                                             "entry": "dist" if args.sample == "static" else "app.py", "actions": actions}),
            )
            if not independent["passed"]:
                raise RuntimeError(f"Independent browser verification of the delivered project failed: {independent}")
            (output / "field-notes.zip").write_bytes(archive.content)
            (output / "field-notes.png").write_bytes(screenshot.content)
            summary.update(verification=result["engineering"], independent_browser=independent,
                           artifacts={"snapshot_sha256": delivery["source_sha256"], "zip_sha256": delivery["sha256"],
                                      "screenshot_sha256": delivery["screenshot"]["sha256"], "live_preview_http": live_preview})
            receipt.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
            print(json.dumps({"status": "passed", "model": args.model, "tokens": row["usage"]["total_tokens"],
                              "commands": len(result["engineering"]["commands"]),
                              "browser_viewports": [item["width"] for item in independent["viewports"]],
                              "archive": str(output / "field-notes.zip"), "evidence": str(receipt)}))
        finally:
            stop(app)
            stop(broker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--model-url", default="http://127.0.0.1:21583/v1")
    parser.add_argument("--sample", choices=("static", "sqlite"), default="static")
    parser.add_argument("--output", type=Path, default=Path("output/engineering"))
    run(parser.parse_args())


if __name__ == "__main__":
    main()
