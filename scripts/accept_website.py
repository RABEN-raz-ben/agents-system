"""Grade a website delivered from a natural-language engineering conversation, using only private Cloud services."""
import argparse
import asyncio
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import secrets
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import ZipFile

import httpx

from execution.browser import BrowserCheck, check_browser
from execution.protocol import MAX_FILE_BYTES, digest, fingerprint
from execution.sandbox import ContainerSandbox, SandboxError
from scripts.acceptance_profile import AcceptanceProfile
from scripts.accept_development import services
from scripts.validation_evidence import MODEL, revision, write_receipt

GOAL = """Build a responsive offline website called Field Journal. Deliver exactly three source files:
index.html, styles.css and app.js. Use no packages, build script or external assets.
Show an h1 Field Journal, a labelled text input #note, an Add button #add, a list #entries and a live
count #count starting at zero. Add each submitted note to the list, preserve earlier notes and update
the count. Make it work on both a phone and a desktop. Check the interaction in your browser plan:
fill #note with "Sample log", click #add, and expect "Sample log" in #entries."""
URL = "http://127.0.0.1:11434/v1"
FILES = {"index.html", "styles.css", "app.js"}
CHECKS = ("expect_text", "fill", "click", "fill", "click", "expect_text", "expect_text", "expect_text")
PIN = re.compile(r"sha256:[0-9a-f]{64}")


class Failed(ValueError):
    pass


def need(ok, code):
    if not ok:
        raise Failed(code)


def challenge():
    a, b = ("journal-" + secrets.token_hex(9) for _ in range(2))
    return BrowserCheck.model_validate({
        "server": "static",
        "entry": ".",
        "viewports": [390, 1280],
        "actions": [
            {"type": "expect_text", "selector": "h1", "text": "Field Journal"},
            {"type": "fill", "selector": "#note", "text": a},
            {"type": "click", "selector": "#add"},
            {"type": "fill", "selector": "#note", "text": b},
            {"type": "click", "selector": "#add"},
            {"type": "expect_text", "selector": "#entries > :first-child", "text": a},
            {"type": "expect_text", "selector": "#entries > :nth-child(2):last-child", "text": b},
            {"type": "expect_text", "selector": "#count", "text": "2"},
        ],
    })


def grade_views(report):
    need(report.get("passed") is True and report.get("error") is None, "independent_browser_failed")
    views = report.get("viewports", [])
    need(len(views) == 2 and sorted(v.get("width", 0) for v in views) == [390, 1280], "viewport_inventory")
    for view in views:
        checks = view["checks"]
        need(view["status"] == 200 and type(view.get("document_width")) is int
             and 0 < view["document_width"] <= view["width"], "responsive_width")
        need([c["type"] for c in checks] == ["http_status", *CHECKS, "responsive"]
             and all(c["passed"] is True for c in checks), "interaction_inventory")


def model_proof(run, events, expected_model):
    usage, result = run["usage"], run["result"]
    calls = [e["detail"] for e in events if e["kind"] == "model.call"]
    need(run["status"] == "completed" and result["simulated"] is False
         and type(usage["cost_usd"]) in (int, float) and usage["cost_usd"] == 0
         and type(usage["calls"]) is int and usage["calls"] == len(calls) and len(calls) >= 2
         and type(usage["uncertain_calls"]) is int and usage["uncertain_calls"] == 0
         and all(type(usage.get(k)) is int and usage[k] > 0 for k in ("input_tokens", "output_tokens"))
         and all(c["provider"] == "local" and c.get("transport") == "local" and c["model"] == expected_model
                 and c["simulated"] is False and type(c["cost_usd"]) in (int, float) and c["cost_usd"] == 0
                 and all(type(c.get(k)) is int and c[k] > 0 for k in ("input_tokens", "output_tokens"))
                 for c in calls)
         and all(sum(c[k] for c in calls) == usage[k] for k in ("input_tokens", "output_tokens")),
         "generation_provenance")
    need({"design", "implementation"} <= {c["node_id"] for c in calls}, "plan_and_source_authorship")
    return {"model_calls": len(calls), "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
            "cost_usd": 0}


def delivered_files(raw, delivery):
    need(digest(raw) == delivery["sha256"] and len(raw) == delivery["bytes"], "archive_digest")
    with ZipFile(BytesIO(raw)) as archive:
        members = archive.infolist()
        need(len(members) == len(FILES) and {i.filename for i in members} == FILES
             and all(0 < i.file_size <= MAX_FILE_BYTES for i in members), "standalone_source_inventory")
        files = {item.filename: archive.read(item) for item in members}
    need(fingerprint(files) == delivery["source_sha256"], "project_fingerprint")
    return files


async def fetch_delivery(delivery, observed_url):
    url = delivery["download_url"]
    parsed = urlsplit(url)
    need(url == observed_url and parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port
         and parsed.username is None and parsed.password is None and not parsed.query and not parsed.fragment,
         "issued_local_delivery")
    origin = f"http://127.0.0.1:{parsed.port}"
    token = re.fullmatch(r"/d/([A-Za-z0-9_-]{43})/project\.zip", parsed.path)
    need(token and delivery["preview_url"] == origin + "/p/" + token[1] + "/", "preview_origin")
    preview_url = delivery["preview_url"]
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=6) as public:
        wrapper, archive = await asyncio.gather(public.get(preview_url), public.get(url))
        need(wrapper.status_code == 200 and 'sandbox="allow-scripts"' in wrapper.text
             and "frame-src" in wrapper.headers.get("content-security-policy", ""), "preview_isolation")
        need(archive.status_code == 200, "archive_http_status")
        files = delivered_files(archive.content, delivery)
        headers = {}
        for name, contents in files.items():
            response = await public.get(preview_url + "content/" + name, headers={"Sec-Fetch-Dest": "iframe"})
            need(response.status_code == 200 and response.content == contents, "preview_archive_divergence")
            isolated = "http://127.0.0.1:4173"
            relevant = {
                "content-type", "content-security-policy", "access-control-allow-origin", "cross-origin-resource-policy",
            }
            headers[name] = {
                key: value.replace(preview_url + "content/", isolated + "/").replace(origin, isolated)
                for key, value in response.headers.items() if key in relevant
            }
    need("sandbox allow-scripts;" in headers["index.html"].get("content-security-policy", "")
         and "form-action 'none'" in headers["index.html"]["content-security-policy"], "delivered_document_policy")
    return files, headers


# This grader-owned backend serves only the three exact downloaded assets and the observed delivery
# headers, rebased to the isolated origin. It executes separately from the grading Chromium.
POLICY_SERVER = b'''from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json

headers = json.loads(Path("policy.json").read_bytes())


class Serve(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path[1:] or "index.html"
        if name not in {"index.html", "styles.css", "app.js"}:
            self.send_error(404)
            return
        data = Path(name).read_bytes()
        self.send_response(200)
        for key, value in headers[name].items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


HTTPServer(("127.0.0.1", 4173), Serve).serve_forever()
'''


def grade_export(sandbox, files, exam, headers):
    bare, _ = check_browser(sandbox, files, exam)
    grade_views(bare)
    protected = {**files, "site_grade.py": POLICY_SERVER, "policy.json": json.dumps(headers).encode()}
    preview, _ = check_browser(sandbox, protected, exam.model_copy(update={"server": "python", "entry": "site_grade.py"}))
    need(preview.get("isolated_backend") is True, "isolated_delivery_policy_check")
    grade_views(preview)


async def attempt(root, sandbox, *, model=MODEL, endpoint=URL, broker_factory=None, grade=None, observation=None):
    settings = {
        "MODEL_PROVIDER": "local",
        "MODEL_LOCAL_URL": endpoint,
        "MODEL_LOCAL_NAME": model,
        "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1",
        "MODEL_FALLBACK": "",
        "MODEL_ROUTES": "{}",
        "MODEL_TIMEOUT_SECONDS": "90",
        "TASK_TIMEOUT_SECONDS": "280",
        "TASK_TOKENS": "56000",
    }
    kwargs = {"broker_factory": broker_factory} if broker_factory else {}
    async with services(root, sandbox, model_settings=settings, client_role="OPERATOR", **kwargs) as (relay, delivery):
        (await relay.post("/api/projects", json={"id": "field-journal", "title": "Field Journal"})).raise_for_status()
        base = "/api/projects/field-journal/conversations"
        response = await relay.post(base, json={"title": "Standalone website"})
        chat = base + "/" + response.raise_for_status().json()["id"]
        started = (await relay.post(chat + "/messages", json={"prompt": GOAL})).raise_for_status().json()
        if observation is not None:
            observation["submitted"] = True
        need(started["strategy"] == "engineering", "goal_not_routed_to_engineering")
        route = chat + "/runs/" + started["id"]
        async with asyncio.timeout(300):
            while True:
                run = (await relay.get(route)).raise_for_status().json()
                if run["status"] not in ("running", "queued"):
                    break
                await asyncio.sleep(.25)
        events = []
        while len(events) < 500:
            after = events[-1]["id"] if events else 0
            more = (await relay.get(route + "/events", params={"after": after, "limit": 100})).raise_for_status().json()
            events.extend(more)
            if len(more) < 100:
                break
        if observation is not None:
            counters = ("calls", "uncertain_calls", "input_tokens", "output_tokens", "cost_usd")
            observation["accounting"] = {key: run["usage"].get(key) for key in counters}
        need(run["status"] == "completed", "run_not_completed")
        proof = model_proof(run, events, model)
        artifact = run["result"]["delivery"]
        files, headers = await fetch_delivery(artifact, delivery.last_url)
        exam = challenge()
        for action in exam.actions:
            if action.type == "fill":
                need(all(action.text.encode() not in data for data in files.values()), "evaluation_input_exposed")
        if grade is None:
            await asyncio.to_thread(grade_export, sandbox, files, exam, headers)
        else:
            receipt, _ = await asyncio.to_thread(grade, files, exam, artifact["preview_url"])
            grade_views(receipt)
        return {
            **proof,
            "source_sha256": artifact["source_sha256"],
            "zip_sha256": artifact["sha256"],
            "source_files": len(files),
            "route": "auto_to_engineering",
            "actor": "operator",
            "views": [390, 1280],
            "checks_per_width": len(CHECKS) + 2,
            "preview_matches_export": True,
            "browser_target": "delivered_iframe" if grade else "export_and_delivered_document_policy",
        }


def finish_receipt(receipt):
    end, dirty = revision()
    receipt.update(end_commit_sha=end, dirty_after=dirty)
    if end != receipt["commit_sha"] or (not receipt["dirty_before"] and dirty):
        receipt.update(status="FAILED", reason="checkout_changed_during_gate")
    return receipt


def measure(image=None, enabled=False, attempts=2, profile=AcceptanceProfile()):
    if type(attempts) is not int or not 1 <= attempts <= 2:
        raise ValueError("Select one or two attempts")
    if image is not None and not PIN.fullmatch(image):
        raise ValueError("Select a fully pinned local image")
    sha, dirty = revision()
    receipt = {
        "version": 1,
        "suite": "standalone-website",
        "status": "BLOCKED",
        "commit_sha": sha,
        "dirty_before": dirty,
        "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "image_id": image,
        "environment": {
            "system": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
        },
        "origin": {
            "route": "Conversations / automatic intent to engineering", "actor": "operator",
            "source": "local model via Relay", "grader": "independent OCI Chromium",
        },
        "model": {
            "provider": "local", "name": profile.model, "endpoint": profile.endpoint,
            "expected_digest": profile.expected_digest, "digest": None, "external_fallback": False,
            "max_tokens": 56000, "run_seconds": 280, "max_cost_usd": 0,
        },
        "requested_attempts": attempts,
        "attempts": [],
        "blockers": [],
    }
    pin, state = profile.inventory()
    receipt["model"].update(digest=pin, inventory=state)
    if state != "installed":
        receipt["blockers"].append("digest_mismatch" if state == "digest_mismatch" else "pinned_loopback_model_unavailable")
    if not image:
        receipt["blockers"].append("preinstalled_execution_image_unselected")
    else:
        candidates = [
            Path(f"/run/user/{os.getuid()}/docker.sock"), Path("/var/run/docker.sock"),
            Path("/run/codex-docker/docker.sock"),
        ]
        socket = next((p for p in candidates if p.is_socket()), candidates[0])
        try:
            sandbox = ContainerSandbox(image=image, socket_path=str(socket))
            sandbox.check_available()
        except SandboxError:
            receipt["blockers"].append("enforcing_engine_or_pinned_image_unavailable")
    if not enabled:
        receipt["blockers"].append("inference_not_requested")
    if receipt["blockers"]:
        return finish_receipt(receipt)
    for number in range(1, attempts + 1):
        row = {"number": number, "status": "FAILED", "submitted": False}
        receipt["attempts"].append(row)
        try:
            need(profile.inventory() == (pin, "installed"), "model_revision_changed")
            with TemporaryDirectory(prefix="relay-site-", dir="/tmp") as directory:
                result = asyncio.run(attempt(Path(directory), sandbox, model=profile.model,
                                            endpoint=profile.endpoint, observation=row))
            need(profile.inventory() == (pin, "installed"), "model_revision_changed")
            row.update(**result, status="VERIFIED")
        except Exception as error:
            row["reason"] = str(error) if type(error) is Failed else type(error).__name__
    receipt["status"] = "VERIFIED" if all(x["status"] == "VERIFIED" for x in receipt["attempts"]) else "FAILED"
    return finish_receipt(receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image")
    parser.add_argument("--run-local-model", action="store_true")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--endpoint", default=URL)
    parser.add_argument("--expected-digest")
    parser.add_argument("--attempts", type=int, choices=(1, 2), default=2)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose an unused receipt path")
    try:
        profile = AcceptanceProfile(args.model, args.endpoint, args.expected_digest)
    except ValueError as exc:
        parser.error(str(exc))
    result = measure(args.image, args.run_local_model, args.attempts, profile)
    result["command"] = ["python", "-m", "scripts.accept_website", "--attempts", str(args.attempts),
                         "--model", profile.model, "--endpoint", profile.endpoint]
    if profile.expected_digest:
        result["command"].extend(["--expected-digest", profile.expected_digest])
    if args.image:
        result["command"].extend(["--image", args.image])
    if args.run_local_model:
        result["command"].append("--run-local-model")
    result["command"].extend(["--output", "<fresh-receipt>"])
    write_receipt(args.output, result)
    print(json.dumps({k: result[k] for k in ("status", "blockers", "requested_attempts")}))
    raise SystemExit({"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[result["status"]])


if __name__ == "__main__":
    main()
