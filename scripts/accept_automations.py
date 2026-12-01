"""Exercise actual time, signed events and restart recovery on a disposable Relay server."""

import argparse
from contextlib import closing
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import httpx

from automation.triggers import stamp
from automation.webhooks import signing_message
from scripts.accept_engineering import stop, wait_ready

PROJECT = "automation-lab"
BASE = f"/api/projects/{PROJECT}/automations"


def require(response, code=200):
    if response.status_code != code:
        raise RuntimeError(f"{response.request.method} {response.request.url.path}: "
                           f"{response.status_code} {response.text[:450]}")
    return response.json()


def await_run(client, schedule_id, *, ref=None, seconds=25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        status = require(client.get(BASE))
        rows = [row for row in status["runs"] if row["schedule_id"] == schedule_id and (ref is None or row["id"] == ref)]
        if rows and rows[0]["status"] not in {"queued", "running"}:
            return require(client.get(f"{BASE}/runs/{rows[0]['id']}"))
        time.sleep(.35)
    raise RuntimeError("A scheduled workflow did not reach a terminal state")


def note_workflow(client, definition):
    preview = require(client.post(BASE + "/review", json=definition))
    return require(client.post(BASE, json={"definition": preview["definition"], "approval": preview["approval"]}), 201)


def signup_webhook(client, hook, schedule, *, delivery):
    body = b'{"event":"service.failed","summary":"Synthetic service failure for the local watcher."}'
    timestamp = str(int(time.time()))
    signed = signing_message(PROJECT, schedule, timestamp, delivery, body)
    signature = "sha256=" + hmac.new(hook["key"].encode(), signed, hashlib.sha256).hexdigest()
    with httpx.Client(base_url=str(client.base_url), trust_env=False, timeout=5) as sender:
        return require(sender.post(hook["path"], content=body, headers={
            "Content-Type": "application/json", "X-Relay-Timestamp": timestamp,
            "X-Relay-Delivery": delivery, "X-Relay-Signature": signature,
        }), 202)


def exercise(client, launch, process, output, args):
    require(client.post("/api/projects", json={"id": PROJECT, "title": "Automation lab"}), 201)
    assert require(client.get(BASE))["enabled"] is False
    require(client.post("/api/automations/kill-switch", json={"enabled": True}))
    timer = require(client.post(BASE + "/interpret", json={
        "instruction": "In 8 seconds inspect host health", "timezone": "Asia/Jerusalem",
    }))
    one = note_workflow(client, {"title": "Local host health", "trigger": timer["trigger"], "steps": timer["steps"]})
    interval = note_workflow(client, {"title": "Project digest every 30 seconds", "trigger": {
        "kind": "interval", "seconds": 30, "anchor": stamp(datetime.now(UTC) + timedelta(seconds=6)),
    }, "steps": [
        {"id": "report", "action": "project.summary"},
        {"id": "catalog", "action": "models.catalog", "when": {"step": "report", "field": "project", "equals": PROJECT}},
        {"id": "guard", "action": "host.health", "when": {"step": "report", "field": "project", "equals": "different"}},
    ]})
    event = note_workflow(client, {"title": "Service failure report", "trigger": {"kind": "event", "event": "service.failed"},
                                   "steps": [{"id": "report", "action": "project.summary"}]})
    hook = require(client.post(f"{BASE}/{event['id']}/webhook-key"))
    delivery = "acceptance-delivery-one"
    received = signup_webhook(client, hook, event["id"], delivery=delivery)
    assert received["state"] == "queued"
    event_run = await_run(client, event["id"], ref=received["id"])
    one_run, interval_run = await_run(client, one["id"]), await_run(client, interval["id"])
    assert all(run["status"] == "completed" for run in (event_run, one_run, interval_run))
    assert one_run["source"] == interval_run["source"] == "scheduled"
    assert one_run["steps"][0]["result"]["healthy"] and one_run["steps"][0]["result"]["cpu_count"] > 0
    assert interval_run["steps"][0]["result"]["project"] == PROJECT
    assert interval_run["steps"][1]["status"] == "completed" and interval_run["steps"][2]["status"] == "skipped"
    assert event_run["source"] == "event" and event_run["event"]["name"] == "service.failed"
    row = next(item for item in require(client.get(BASE))["items"] if item["id"] == interval["id"])
    assert row["next_due"] > interval_run["scheduled_for"]

    when = datetime.now(UTC) + timedelta(seconds=4)
    catchup = note_workflow(client, {"title": "Catch up after process restart", "misfire": "latest",
                                    "trigger": {"kind": "once", "at": stamp(when)},
                                    "steps": [{"id": "report", "action": "project.summary"}]})
    process.kill()
    process.wait(timeout=8)
    # This subprocess was genuinely absent through the trigger's due instant.
    time.sleep(max(0, (when - datetime.now(UTC)).total_seconds()) + 1.5)
    restarted = launch()
    try:
        recovered = await_run(client, catchup["id"])
        assert recovered["status"] == "completed" and recovered["scheduled_for"] == stamp(when)
        replayed = signup_webhook(client, hook, event["id"], delivery=delivery)
        assert replayed == {"id": received["id"], "state": "duplicate"}, replayed
        live_model = None
        if args.model_url:
            model = note_workflow(client, {"title": "Local model on a schedule",
                "trigger": {"kind": "once", "at": stamp(datetime.now(UTC) + timedelta(seconds=3))},
                "budget": {"max_tokens": 6000, "timeout_seconds": 60},
                "steps": [{"id": "report", "action": "project.summary"},
                          {"id": "summary", "action": "model.summarize", "arguments": {
                              "instruction": "Quote the exact value of the report's project identifier field.",
                              "include": ["report"],
                          }}],
            })
            live_model = await_run(client, model["id"], seconds=78)
            assert live_model["status"] == "completed", live_model["error"]
            report = live_model["steps"][1]["result"]
            assert report["simulated"] is False and report["usage"]["cost_usd"] == 0
            assert PROJECT in report["text"], report
        controls = require(client.post("/api/automations/kill-switch", json={"enabled": False}))
        assert controls["enabled"] is False
        response = client.post(f"{BASE}/{interval['id']}/run", json={"idempotency_key": "after-global-stop"})
        assert response.status_code == 409 and response.json()["code"] == "global_disabled"
        output.write_text(json.dumps({
            "transport": "native loopback HTTP and SQLite", "model": args.model if args.model_url else None,
            "one_time": one_run, "interval_occurrence": interval_run, "interval_next_due": row["next_due"],
            "signed_synthetic_event": event_run, "replay_after_restart": replayed, "caught_up": recovered,
            "local_inference": live_model, "manual_run_denied_after_kill": True,
        }, indent=2, ensure_ascii=False) + "\n")
    finally:
        stop(restarted)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model-url", help="Optional already installed local Ollama HTTP /v1 endpoint")
    parser.add_argument("--model", default="qwen2.5:7b")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="relay-aut-", dir="/tmp") as directory, closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        root = Path(directory)
        credentials = {name + "_TOKEN": secrets.token_urlsafe(32) for name in ("ADMIN", "OPERATOR", "VIEWER")}
        settings = {**credentials, "DATA_DIR": str(root / "data")}
        if args.model_url:
            settings.update(MODEL_PROVIDER="local", MODEL_LOCAL_URL=args.model_url, MODEL_LOCAL_NAME=args.model)
        (root / "acceptance_app.py").write_text(
            'import json, os\nfrom backend.app import create_app\n'
            'def app():\n    return create_app(json.loads(os.environ["RELAY_AUTOMATION_ACCEPTANCE_SETTINGS"]))\n'
        )

        def launch():
            process = subprocess.Popen([
                sys.executable, "-m", "uvicorn", "--app-dir", directory, "--factory", "acceptance_app:app",
                "--fd", str(listener.fileno()), "--no-access-log", "--log-level", "warning",
            ], env={**os.environ, "RELAY_AUTOMATION_ACCEPTANCE_SETTINGS": json.dumps(settings)},
                pass_fds=(listener.fileno(),))
            try:
                with httpx.Client(trust_env=False, timeout=.5) as probe:
                    wait_ready(process, lambda: probe.get(address + "/healthz").status_code == 200)
            except BaseException:
                stop(process)
                raise
            return process

        process = launch()
        try:
            with httpx.Client(base_url=address, headers={"Authorization": "Bearer " + credentials["ADMIN_TOKEN"]},
                              trust_env=False, timeout=5) as client:
                exercise(client, launch, process, args.output / "acceptance.json", args)
        finally:
            stop(process)
    print(args.output / "acceptance.json")


if __name__ == "__main__":
    main()
