"""Replay Codex-authored design and source through a disposable Relay; grade actual loopback delivery in Chromium."""
import argparse
import asyncio
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import platform
import re
from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace

from execution.broker import Broker
from execution.delivery import DeliveryService
from execution.protocol import digest
from scripts.accept_website import Failed, attempt, finish_receipt, need
from scripts.check_application_preview import chromium_check
from scripts.validation_evidence import revision, write_receipt

MODEL = "fixture-website"
SOURCE = {
    "index.html": """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Field Journal</title>
  <link rel="stylesheet" href="styles.css">
  <script defer src="app.js"></script>
</head>
<body>
  <main>
    <h1>Field Journal</h1>
    <form>
      <label for="note">Observation</label>
      <input id="note" required>
      <button id="add" type="button">Add</button>
    </form>
    <p aria-live="polite">Notes: <span id="count">0</span></p>
    <ul id="entries"></ul>
  </main>
</body>
</html>""",
    "styles.css": """body { font: 18px system-ui; margin: 1.5rem; }
main { max-width: 48rem; margin: auto; }
input, button, label { display: block; margin: .6em 0; }""",
    "app.js": """const input = document.querySelector("#note");
const entries = document.querySelector("#entries");
document.querySelector("#add").addEventListener("click", () => {
  if (!input.value.trim()) return;
  const item = document.createElement("li");
  item.textContent = input.value;
  entries.append(item);
  document.querySelector("#count").textContent = entries.children.length;
  input.value = "";
});""",
}
DESIGN = {
    "summary": "A journal for field notes",
    "design": "A local, responsive form with an updating count.",
    "steps": ["Create three static files", "Verify the form interaction"],
    "browser": {"server": "static", "entry": ".", "actions": [
        {"type": "expect_text", "selector": "h1", "text": "Field Journal"},
    ]},
    "source_files": list(SOURCE),
}
JS = Path(__file__).parent / "browser" / "website_fixture.cjs"


def fixture_bytes(files):
    expected = {key: value.strip().encode() for key, value in SOURCE.items()}
    need(files.keys() == expected.keys() and all(value.strip() == expected[key] for key, value in files.items()),
         "unrecognized_fixture_source")


@contextmanager
def model_fixture():
    class Reply(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            n = int(self.headers.get("content-length", "0"))
            if not 1 <= n <= 100_000:
                self.send_error(400)
                return
            payload = json.loads(self.rfile.read(n))
            request = json.loads(payload["messages"][-1]["content"])
            proposal = ({"edits": [{"path": p, "content": s} for p, s in SOURCE.items()]}
                        if "design" in request else DESIGN)
            output = json.dumps({"model": MODEL, "choices": [{"message": {"content": json.dumps(proposal)}}],
                                 "usage": {"prompt_tokens": 20, "completion_tokens": 20}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(output)))
            self.end_headers()
            self.wfile.write(output)

    with ThreadingHTTPServer(("127.0.0.1", 0), Reply) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}/v1"
        finally:
            http.shutdown()
            thread.join()


class TrustedFixture:
    def __init__(self, cli, chromium):
        self.cli = cli
        self.chromium = chromium
        self.versions = {}

    def run(self, files, argv, **_options):
        fixture_bytes(files)
        if argv != ("node", "--check", "app.js"):
            raise ValueError("Only the reviewed JavaScript syntax check is supported")
        result = subprocess.run([shutil.which("node"), "--check", "-"], input=files["app.js"],
                                capture_output=True, timeout=6, check=False)
        return SimpleNamespace(exit_code=result.returncode, stdout="", stderr="", duration_ms=0, artifacts={})

    def browser(self, _sandbox, files, check, **_options):
        fixture_bytes(files)
        service = DeliveryService()
        try:
            delivery = service.publish("field-journal", files)
            return self.grade(files, check, delivery["preview_url"])
        finally:
            service.close()

    def grade(self, files, check, url):
        fixture_bytes(files)
        data = chromium_check(JS, self.cli, self.chromium, {"url": url, "check": check.model_dump()})
        versions = {k: data[k] for k in ("chromium", "cli", "node")}
        need(all(isinstance(v, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", v) for v in versions.values()),
             "browser_runtime_version")
        need(not self.versions or self.versions == versions, "browser_runtime_changed")
        self.versions = versions
        png = base64.b64decode(data["screenshot"], validate=True)
        passed = all(c["passed"] for v in data["viewports"] for c in v["checks"])
        return {"passed": passed, "viewports": data["viewports"], "error": None, "isolated_backend": False,
                "screenshot_sha256": digest(png)}, png


def measure(cli, chromium):
    sha, dirty = revision()
    receipt = {
        "status": "BLOCKED",
        "suite": "website-fixture",
        "commit_sha": sha,
        "dirty_before": dirty,
        "source_author": "Codex-authored public synthetic fixture",
        "model_provider": "scripted loopback transport",
        "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {
            "system": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
        },
        "inference_calls": 0,
        "execution": "Relay HTTP conversation, real Unix broker, Node syntax check and Cloud Chromium",
        "command": ["python", "-m", "tests.website_fixture", "--cli", "<installed-pinned-cli>", "--output", "<fresh-receipt>"],
    }
    if not cli or not chromium:
        return finish_receipt({**receipt, "reason": "pinned_browser_tools_required"})
    fixture = TrustedFixture(str(Path(cli).resolve()), chromium)
    try:
        with model_fixture() as url, TemporaryDirectory(prefix="relay-fixture-site-", dir="/tmp") as d:
            def broker_factory(root, sandbox, delivery):
                return Broker(root, sandbox, delivery, browser=fixture.browser)

            result = asyncio.run(attempt(Path(d), fixture, model=MODEL, endpoint=url, grade=fixture.grade,
                                         broker_factory=broker_factory))
        result["scripted_calls"] = result.pop("model_calls")
        return finish_receipt({**receipt, "status": "VERIFIED", "browser_runtime": fixture.versions, "result": result})
    except Exception as error:
        reason = str(error) if type(error) is Failed else type(error).__name__
        return finish_receipt({**receipt, "status": "FAILED", "reason": reason})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="playwright-cli")
    parser.add_argument("--chromium", default="chromium")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose an unused receipt path")
    result = measure(shutil.which(args.cli), shutil.which(args.chromium))
    write_receipt(args.output, result)
    print(json.dumps(result))
    raise SystemExit({"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[result["status"]])
