"""Replay the public four-case benchmark with scripted replies over private loopback HTTP.

Use PYTHONPATH to select the checkout to test. Pass --expected-multiline 4 for
018239a or --expected-multiline 3 for 811e4f3. This probe never queries model
inventory, submits inference, or writes a real-model receipt.
"""

import argparse
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import platform
import subprocess
import threading

from scripts import benchmark, validation_evidence


ANSWERS = (("13 shelves", "91"), ("מחברות", "21"), ("Inventory records", "blue"), ("in increasing order", "10"))


class ScriptedReply(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        self.connection.settimeout(3)
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 64 * 1024:
            self.send_error(400)
            return
        request = json.loads(self.rfile.read(length))
        inputs = json.loads(request["messages"][-1]["content"])
        summary = "Fixture worker report."
        if "worker_reports" in inputs:
            task = inputs["task"]
            summary = next(answer for cue, answer in ANSWERS if cue in task)
            if "13 shelves" in task:
                summary += self.server.arithmetic_suffix
        content = json.dumps({"summary": summary, "findings": [], "limitations": []})
        body = json.dumps({
            "model": validation_evidence.MODEL,
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


async def observe(suffix):
    with ThreadingHTTPServer(("127.0.0.1", 0), ScriptedReply) as server:
        server.arithmetic_suffix = suffix
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            gateway = benchmark.make_gateway("local", validation_evidence.MODEL, url, 4, env={})
            async with asyncio.timeout(22):
                report = await benchmark.benchmark(gateway, "tasks", (1,), 1, 4)
            counts, cohort_passed = validation_evidence.model_counts(json.dumps(report))
            return {"benchmark_schema": report["schema"], "producer_exact": report["levels"][0]["quality_exact"],
                    "fixture_cohort_passed": cohort_passed, "counts": counts}
        finally:
            server.shutdown()
            thread.join(timeout=2)


def matches(row, expected):
    return (row["producer_exact"] == expected and row["fixture_cohort_passed"] is (expected == 4)
            and row["counts"] == {"submitted": 4, "completed": 4, "exact": expected, "calls": 16})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-multiline", type=int, choices=(3, 4), required=True)
    expected = parser.parse_args().expected_multiline
    checkout = Path(benchmark.__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", "-C", str(checkout), *args], text=True, timeout=5).strip()

    revision = git("rev-parse", "HEAD")
    dirty_before = bool(git("status", "--porcelain"))
    positive = asyncio.run(observe(""))
    multiline = asyncio.run(observe("\nAdditional text contradicts this answer."))
    stable_revision = revision == git("rev-parse", "HEAD")
    result = {
        "fixture": "four public cases; scripted HTTP replies on ephemeral loopback; private SQLite",
        "real_model_inference_calls": 0, "expected_multiline_exact": expected,
        "revision": revision, "stable_revision": stable_revision, "dirty_before": dirty_before,
        "dirty_after": bool(git("status", "--porcelain")),
        "probe_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "system": platform.system(), "architecture": platform.machine(),
        "positive": positive, "multiline": multiline,
    }
    print(json.dumps(result, indent=2))
    return 0 if stable_revision and matches(positive, 4) and matches(multiline, expected) else 1


if __name__ == "__main__":
    raise SystemExit(main())
