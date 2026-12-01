"""Submit a Hebrew application request to Relay and independently grade the real model's two releases."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from zipfile import ZipFile

import httpx

from execution.broker import Broker
from scripts.acceptance_profile import AcceptanceProfile
from scripts.accept_development import services
from scripts.accept_repository_model import wait_finished
from scripts.check_server import managed_acceptance_host
from scripts.validation_evidence import revision, write_receipt

DEFAULT_PROFILE = AcceptanceProfile()
MODEL = DEFAULT_PROFILE.model
TURN_TOKENS = 32_000
MODEL_TIMEOUT = 75
TURN_TIMEOUT = 180
OBSERVATION_TIMEOUT = 200
COHORT = "hebrew-inquiries-v1"


GOAL = (
    "בנה מערכת CRM רספונסיבית בעברית, מימין לשמאל, לניהול פניות לקוחות. "
    "לכל פנייה דרושים שם לקוח customer, דואר אלקטרוני תקין email, פרטי הפנייה details "
    "וסטטוס status עם האפשרויות חדשה, בטיפול, נסגרה. הצג לוח בקרה עם ספירה לפי סטטוס. "
    "אפשר חיפוש בשם לקוח וסינון לפי סטטוס, יצירה, עריכה ומחיקה. "
    "קוראים יוכלו לצפות ועורכים יוכלו לשנות. שמור נתונים ב-SQLite וחשוף API מאומת. "
    "כלול בדיקות אוטומטיות. שמור את נושא העדיפות לשלב עתידי."
)
FOLLOW_UP = (
    "הרחב את אותה מערכת CRM בלי לאבד את הרשומות, המזהים או היכולות הקיימות. "
    "הוסף שדה חובה עדיפות priority עם האפשרויות רגילה וגבוהה, וברירת מחדל רגילה גם לפניות הקיימות. "
    "אפשר לערוך את העדיפות ולסנן את הרשימה לפיה. הוסף בדיקה לשינוי."
)

# Only the two goals above are submitted to the model. All values below are independent supervisor inputs.
CUSTOMER_A = {"customer": "רותם דרור", "email": "rotem@example.invalid", "details": "בירור משלוח", "status": "חדשה"}
CUSTOMER_B = {"customer": "שקד ברק", "email": "shaked@example.invalid", "details": "בקשת שירות", "status": "בטיפול"}
UI_RECORD = {"customer": "דקל אביב", "email": "dekel@example.invalid", "details": "בירור חשבונית", "status": "חדשה"}
BROWSER_FLOW = Path(__file__).resolve().parents[1] / "tests/browser/managed_crm_acceptance.cjs"
RELEASE_MEMBERS = {"app.json", "app_schema.py", "app_server.py", "app_ui.py", "run.py", "README.md",
                   "test_application.py", "release.json"}
SHA = re.compile(r"[a-f0-9]{64}")


class Failed(Exception):
    """Only evaluator-owned codes enter the sanitized receipt."""


class Blocked(Failed):
    pass


def check(ok, code):
    if not ok:
        raise Failed(code)


def confirm_inventory(pin, profile, observation=None):
    current = profile.inventory()
    if current != pin:
        if observation is not None:
            observation["inventory_at_failure"] = {"state": current[1], "digest": current[0]}
        if current[1] in {"installed", "digest_mismatch"}:
            raise Failed("local_model_identity_changed")
        raise Blocked(current[1])
    if current[1] != "installed" or not current[0]:
        raise Blocked("identity_unverified")


def _count(value):
    return type(value) is int and 0 <= value < 2**63


def _zero_cost(value):
    return type(value) in (int, float) and value == 0


def model_proof(row, model=MODEL):
    result, usage = row.get("result"), row.get("usage")
    check(row.get("status") == "completed" and type(result) is dict and result.get("simulated") is False
          and type(usage) is dict and _count(usage.get("calls"))
          and 1 <= usage["calls"] <= 2 and _zero_cost(usage.get("cost_usd"))
          and _count(usage.get("uncertain_calls")) and usage["uncertain_calls"] == 0, "real_run_accounting")
    app = result.get("application")
    check(type(app) is dict, "real_design_provenance")
    calls = app.get("provenance")
    check(type(calls) is list and len(calls) == usage["calls"] and all(type(call) is dict
          and call.get("provider") == "local" and call.get("model") == model
          and call.get("role") == "software_engineer" and call.get("simulated") is False
          for call in calls), "real_design_provenance")
    check(type(app.get("candidate_revision")) is str and SHA.fullmatch(app["candidate_revision"]), "candidate_revision")
    tests = app.get("tests")
    check(type(tests) is dict and all(_count(tests.get(k)) for k in ("total", "passed", "failed")) and
          2 <= tests["total"] <= 24 and tests["failed"] == 0 and
          tests["passed"] == tests["total"], "generated_tests_failed")
    return app


async def action(relay, scope, operation, args=None, *, approve=False):
    body = {"operation": "application." + operation, "arguments": args or {}}
    route = scope + "/engineering"
    if approve:
        review = (await relay.post(route + "/approval", json=body)).raise_for_status().json()
        check(review["arguments"] == body["arguments"] and review["operation"] == body["operation"], "approval_mismatch")
        body["approval"] = review["approval"]
    return (await relay.post(route + "/actions", json=body)).raise_for_status().json()


def origin_for(url):
    parts = urlsplit(url)
    check(parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.port
          and not parts.username and not parts.password and not parts.query and not parts.fragment, "non_loopback_artifact")
    return f"http://127.0.0.1:{parts.port}"


@asynccontextmanager
async def login(access, role):
    url = access["url"]
    origin = origin_for(url)
    check(url.endswith("/"), "missing_application_base")
    async with httpx.AsyncClient(base_url=url, trust_env=False, follow_redirects=False, timeout=5,
                                 headers={"Origin": origin}) as client:
        check((await client.get("api/records")).status_code == 401, "anonymous_records_visible")
        payload = {"role": role, "password": access["credentials"][role]}
        session = (await client.post("api/login", json=payload)).raise_for_status().json()
        check(session["role"] == role and session["csrf"], "role_login_failed")
        client.headers["X-CSRF-Token"] = session["csrf"]
        yield client


def matches(record, expected):
    return type(record.get("id")) is int and record["id"] > 0 and all(record.get(k) == v for k, v in expected.items())


async def initial_data(access):
    async with login(access, "reader") as reader, login(access, "editor") as editor:
        check((await reader.post("api/records", json=CUSTOMER_A)).status_code == 403, "reader_created_record")
        for bad in (dict(CUSTOMER_A, email="invalid"), dict(CUSTOMER_A, status="unknown"),
                    {k: v for k, v in CUSTOMER_A.items() if k != "customer"}):
            check((await editor.post("api/records", json=bad)).status_code in (400, 422), "invalid_record_accepted")
        rows = []
        for expected in (CUSTOMER_A, CUSTOMER_B):
            response = await editor.post("api/records", json=expected)
            check(response.status_code == 201 and matches(response.json(), expected), "create_failed")
            rows.append(response.json())
        check(rows[0]["id"] != rows[1]["id"], "duplicate_record_ids")
        path = "api/records/" + str(rows[0]["id"])
        check((await reader.patch(path, json={"status": "נסגרה"})).status_code == 403, "reader_updated_record")
        check((await reader.delete(path)).status_code == 403, "reader_deleted_record")
        updated = (await editor.patch(path, json={"details": "בירור משלוח מעודכן"})).raise_for_status().json()
        check(matches(updated, dict(CUSTOMER_A, details="בירור משלוח מעודכן")) and updated["id"] == rows[0]["id"],
              "update_failed")
        rows[0] = updated
        return rows


async def verify_data(access, rows, *, priority):
    async with login(access, "editor") as editor, login(access, "reader") as reader:
        resource = f"api/records/{rows[0]['id']}"
        check((await reader.post("api/records", json=UI_RECORD)).status_code == 403 and
              (await reader.patch(resource, json={"status": "נסגרה"})).status_code == 403 and
              (await reader.delete(resource)).status_code == 403, "reader_mutation_allowed")
        check((await editor.patch(resource, json={"email": "invalid"})).status_code in (400, 422) and
              (await editor.patch(resource, json={"status": "unknown"})).status_code in (400, 422),
              "invalid_update_accepted")
        for expected in rows:
            record = (await reader.get(f"api/records/{expected['id']}")).raise_for_status().json()
            check(matches(record, expected) and (not priority or record.get("priority") == "רגילה"), "saved_data_changed")
        if priority:
            check((await editor.patch(resource, json={"priority": "לא חוקית"})).status_code in (400, 422),
                  "invalid_priority_accepted")
            record = (await editor.patch(resource, json={"priority": "גבוהה"})).raise_for_status().json()
            check(matches(record, dict(rows[0], priority="גבוהה")), "priority_edit_failed")
            filtered = (await reader.get("api/records", params={"filter.priority": "גבוהה"})).raise_for_status().json()
            check(filtered["total"] == 1 and filtered["items"][0]["id"] == rows[0]["id"], "priority_filter_failed")
        for query in ({"search": CUSTOMER_A["customer"]}, {"filter.status": CUSTOMER_A["status"]}):
            selected = (await reader.get("api/records", params=query)).raise_for_status().json()
            check(selected["total"] == 1 and [r["id"] for r in selected["items"]] == [rows[0]["id"]], "query_failed")
        dash = (await reader.get("api/dashboard")).raise_for_status().json()
        counts = {r["value"]: r["count"] for r in dash["groups"] if r["count"]}
        check(dash["total"] == 2 and counts == {"חדשה": 1, "בטיפול": 1}, "dashboard_counts")
        # A fresh row proves the write API still works after every startup and migration.
        response = await editor.post("api/records", json=UI_RECORD)
        check(response.status_code == 201, "crud_after_restart")
        created = response.json()
        check(matches(created, UI_RECORD) and (not priority or created.get("priority") == "רגילה"), "created_default")
        path = f"api/records/{created['id']}"
        check((await editor.delete(path)).status_code == 200 and (await reader.get(path)).status_code == 404, "delete_failed")


def verify_spec(new, old):
    check(new["locale"] == "he" and new["dashboard_group"] == "status" and "customer" in new["search"]
          and "status" in new["filters"] and re.search(r"[א-ת]", new["title"]), "hebrew_application_contract")
    fields = {field["key"]: field for field in new["fields"]}
    check(all(k in fields for k in CUSTOMER_A) and fields["email"]["type"] == "email" and fields["customer"]["required"]
          and fields["status"]["type"] == "choice"
          and {"חדשה", "בטיפול", "נסגרה"} <= set(fields["status"]["options"])
          and all(re.search(r"[א-ת]", fields[k]["label"]) for k in CUSTOMER_A), "crm_public_contract")
    if old is None:
        check("priority" not in fields, "feature_present_before_followup")
    else:
        check(old["resource"] == new["resource"] and all(fields.get(f["key"]) == f for f in old["fields"]),
              "incompatible_followup")
        field = fields.get("priority", {})
        check(field.get("type") == "choice" and field.get("required") is True and field.get("default") == "רגילה"
              and {"רגילה", "גבוהה"} <= set(field.get("options", [])) and "priority" in new["filters"], "missing_new_feature")
        check(all(test in new["tests"] for test in old["tests"]) and len(new["tests"]) > len(old["tests"]) and
              any("priority" in t["record"] for t in new["tests"] if t not in old["tests"]),
              "missing_followup_test")


def browser_grade(access, rows, priority, destination, cli):
    installed = shutil.which(cli)
    chrome = next((path for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
                   if (path := shutil.which(name))), None)
    if not installed or not chrome or not shutil.which("node"):
        raise Blocked("chromium_or_pinned_playwright_unavailable")
    screenshots = {str(w): str(destination / f"viewport-{w}.png") for w in (1280, 390)}
    data = {"cli": str(Path(installed).resolve()), "chromium": chrome, "url": access["url"],
            "password": access["credentials"]["editor"], "id": rows[0]["id"], "customer": CUSTOMER_A["customer"],
            "status": "חדשה", "priority": "גבוהה" if priority else None, "newRecord": UI_RECORD, "screenshots": screenshots}
    origin_for(access["url"])
    with TemporaryDirectory(prefix="relay-crm-browser-") as tmp:
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ}
        env.update(TMPDIR=tmp, XDG_CACHE_HOME=tmp + "/cache", XDG_CONFIG_HOME=tmp + "/config")
        result = subprocess.run(["node", str(BROWSER_FLOW)], input=json.dumps(data), text=True, cwd=tmp, env=env,
                                capture_output=True, umask=0o077, timeout=120)
    if result.returncode == 2:
        raise Blocked("chromium_or_pinned_playwright_unavailable")
    check(result.returncode == 0, "browser_acceptance_failed")
    outcome = json.loads(result.stdout)
    check(outcome["passed"] is True and outcome["widths"] == [1280, 390]
          and re.fullmatch(r"[0-9.]{3,32}", outcome["browser"]), "browser_observations_missing")
    hashes = {}
    for width, path in screenshots.items():
        file = Path(path)
        image = file.read_bytes()
        check(image.startswith(b"\x89PNG\r\n\x1a\n") and int.from_bytes(image[16:20], "big") == int(width)
              and not (file.stat().st_mode & 0o077), "private_screenshot_missing")
        hashes[width] = sha256(image).hexdigest()
    return {"browser_version": outcome["browser"], "screenshots": hashes}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def archive_grade(data, expected, candidate_revision, release_id, secrets_to_exclude):
    from execution.app_package import package_files

    check(0 < len(data) <= 1024 * 1024, "release_size")
    with ZipFile(BytesIO(data)) as archive:
        check(sorted(archive.namelist()) == sorted(RELEASE_MEMBERS) and
              sum(f.file_size for f in archive.infolist()) <= 2 * 1024 * 1024, "release_members")
        members = {p: archive.read(p) for p in RELEASE_MEMBERS}
    manifest = json.loads(members["release.json"])
    check(json.loads(members["app.json"]) == expected and manifest["schema_revision"] == candidate_revision and
          sha256(canonical(expected)).hexdigest() == candidate_revision,
          "release_revision_mismatch")
    check(manifest["files"] == {p: sha256(content).hexdigest() for p, content in members.items() if p != "release.json"},
          "release_member_digests")
    core = {name: manifest[name] for name in ("version", "schema_revision", "files")}
    check(manifest == {**core, "release_id": release_id} and core["version"] == 1 and
          sha256(canonical(core) + b"\n").hexdigest() == release_id, "release_identity_mismatch")
    trusted = package_files(expected)
    check(all(members[p] == trusted[p] for p in RELEASE_MEMBERS if p.endswith(".py")), "untrusted_release_executable")
    for secret in secrets_to_exclude:
        check(all(secret.encode() not in content for content in members.values()), "release_contains_private_data")
    return members


async def portable_grade(members, root, proof, release_id, prior_id, *, sample, migrated_defaults):
    release = root / proof["candidate_revision"]
    release.mkdir(mode=0o700)
    for name, data in members.items():
        (release / name).write_bytes(data)
    state = root / "portable-state"
    python = [sys.executable, "-I", "-S", "-B"]
    options = {"env": {"LANG": "C.UTF-8"}, "cwd": root, "stdin": subprocess.DEVNULL}
    def run(script, *args):
        result = subprocess.run([*python, release / script, *args], **options, capture_output=True, timeout=12)
        check(result.returncode == 0, "portable_command_failed")
        return result.stdout
    verified = json.loads(await asyncio.to_thread(run, "run.py", "verify"))
    check(verified["release_id"] == release_id and verified["schema_revision"] == proof["candidate_revision"]
          and verified["tests_passed"] >= 2, "portable_verification_mismatch")
    await asyncio.to_thread(run, "test_application.py")
    if prior_id is None:
        await asyncio.to_thread(run, "run.py", "install", "--state", state)
    else:
        await asyncio.to_thread(run, "run.py", "migrate", "--state", state, "--from-revision",
                                proof["base_revision"], "--backup", root / "portable-backup")
    address = state / "open-url.txt"
    old = address.read_text() if address.exists() else ""
    worker = await asyncio.create_subprocess_exec(*python, release / "run.py", "serve", "--state", state,
                    "--ttl-seconds", "30", **options, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        async with asyncio.timeout(8), httpx.AsyncClient(trust_env=False, timeout=1) as client:
            while True:
                check(worker.returncode is None, "portable_worker_unavailable")
                if address.exists() and (url := address.read_text()) != old:
                    url = url.strip()
                    origin_for(url)
                    try:
                        response = await client.get(url + "health")
                        if response.status_code == 200 and response.json() == {"status": "ready"}:
                            break
                    except httpx.TransportError:
                        pass
                await asyncio.sleep(0.05)
        access = {"url": url, "credentials": {r: (state / (r + ".pass")).read_text().strip() for r in ("editor", "reader")}}
        async with login(access, "editor") as editor, login(access, "reader") as reader:
            check((await reader.post("api/records", json=sample)).status_code == 403, "portable_reader_mutation")
            if prior_id is None:
                submitted = await editor.post("api/records", json=sample)
                check(submitted.status_code == 201 and matches(submitted.json(), sample), "portable_create_failed")
                record_id = submitted.json()["id"]
            else:
                record_id = prior_id
            saved = (await reader.get(f"api/records/{record_id}")).raise_for_status().json()
            check(matches(saved, {**sample, "id": record_id, **(migrated_defaults if prior_id is not None else {})}),
                  "portable_persistence_failed")
            return record_id
    finally:
        if worker.returncode is None:
            worker.terminate()
        try:
            await asyncio.wait_for(worker.wait(), timeout=3)
        except TimeoutError:
            worker.kill()
            await worker.wait()


async def export_grade(relay, scope, destination, spec, proof, access, delivery, root, prior_id):
    exported = await action(relay, scope, "export", {"revision": proof["candidate_revision"]})
    check(exported["revision"] == proof["candidate_revision"], "export_revision_mismatch")
    artifact = exported.get("delivery", exported)
    link = artifact["download_url"]
    check(link == delivery.last_url, "unissued_release_url")
    origin_for(link)
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=8) as public:
        async with public.stream("GET", link) as response:
            response.raise_for_status()
            data = bytearray()
            async for part in response.aiter_bytes():
                check(len(data) + len(part) <= 1024*1024, "release_size")
                data.extend(part)
    check(sha256(data).hexdigest() == artifact["sha256"] and len(data) == artifact["bytes"], "release_download_digest")
    members = archive_grade(data, spec, proof["candidate_revision"], exported["release_id"],
                            [*access["credentials"].values(), CUSTOMER_A["email"], CUSTOMER_B["email"]])
    record_id = await portable_grade(members, root, proof, exported["release_id"], prior_id,
                                     sample=CUSTOMER_B, migrated_defaults={"priority": "רגילה"})
    fd = os.open(destination / "project.zip", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as archive:
        archive.write(data)
    return {"bytes": len(data), "sha256": artifact["sha256"], "release_id": exported["release_id"],
            "members": len(RELEASE_MEMBERS), "portable_install": "passed", "portable_migration": prior_id is not None}, record_id


def _observe_usage(usage, observation):
    if type(usage) is not dict or not all(_count(usage.get(k)) for k in
            ("calls", "uncertain_calls", "input_tokens", "output_tokens", "total_tokens")):
        return
    cost = usage.get("cost_usd")
    if (type(cost) not in (int, float) or not 0 <= cost <= 1_000_000
            or usage["input_tokens"] + usage["output_tokens"] != usage["total_tokens"]
            or usage["uncertain_calls"] > usage["calls"]):
        return
    observation.update(accounting="recorded", accounted_calls=usage["calls"], uncertain_calls=usage["uncertain_calls"],
                       accounted_tokens=usage["total_tokens"], cost_usd=cost)


def _observed_calls(events, status):
    check(type(events) is list and 1 <= len(events) <= 100, "incomplete_design_events")
    previous_id = 0
    calls = []
    for event in events:
        check(type(event) is dict and _count(event.get("id")) and event["id"] > previous_id
              and type(event.get("kind")) is str and type(event.get("detail")) is dict, "incomplete_design_events")
        previous_id = event["id"]
        if event["kind"] == "model.call":
            calls.append(event["detail"])
    check(events[-1]["kind"] == "run.status" and events[-1]["detail"].get("status") == status,
          "incomplete_design_events")
    return calls


def _check_design_accounting(usage, calls, provenance):
    check(len(calls) == len(provenance), "durable_model_provenance_mismatch")
    for event, source in zip(calls, provenance):
        check(event.get("node_id") == "application" and event.get("agent") == "software_engineer"
              and event.get("simulated") is False and all(event.get(k) == source[k] for k in ("provider", "role", "model")),
              "durable_model_provenance_mismatch")
        check(_count(event.get("input_tokens")) and _count(event.get("output_tokens"))
              and 1 <= event["output_tokens"] <= 4096 and _zero_cost(event.get("cost_usd")), "model_call_accounting")
    check(usage["total_tokens"] <= TURN_TOKENS and all(sum(event[k] for event in calls) == usage[k]
          for k in ("input_tokens", "output_tokens")), "token_accounting_mismatch")
    check(all(_count(usage.get(k)) and usage[k] == 0 for k in
          ("pending_calls", "reserved_tokens", "reserved_input_tokens", "reserved_output_tokens"))
          and _zero_cost(usage.get("reserved_cost_usd")), "unsettled_design_accounting")


async def submit_turn(relay, chat, goal, observation, pin, profile):
    observation["stage"] = "design_preflight"
    confirm_inventory(pin, profile, observation)
    check(pin[1] == "installed" and type(pin[0]) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", pin[0]),
          "unpinned_model_response")
    # A missing POST acknowledgement leaves submission and consumption indeterminate.
    observation.update(stage="design_submission", submitted=None, accounting="unknown")
    try:
        response = await relay.post(chat + "/messages", json={"prompt": goal, "mode": "application"})
        check(response.status_code == 202, "turn_submission_unconfirmed")
        job = response.json()
        check(type(job) is dict and type(job.get("id")) is str and re.fullmatch(r"[0-9a-f]{32}", job["id"]),
              "turn_submission_unconfirmed")
        run_id = job["id"]
        run = chat + "/runs/" + run_id
        observation.update(stage="design_observation", submitted=True, run_id=run_id)
        row = await wait_finished(relay, run, timeout=OBSERVATION_TIMEOUT)
        check(type(row) is dict and row.get("id") == run_id and row.get("strategy") == "application"
              and chat == f"/api/projects/{row.get('project')}/conversations/{row.get('conversation')}",
              "unexpected_design_run")
        status = row.get("status")
        check(status in ("completed", "failed", "interrupted", "cancelled"), "unexpected_design_status")
        observation["run_status"] = status
        _observe_usage(row.get("usage"), observation)
        if status != "completed":
            detail = row.get("error")
            error = detail.get("code") if type(detail) is dict else None
            allowed = ("model_unavailable", "model_identity_unconfirmed", "verification_failed", "model_error",
                       "budget_exhausted", "deadline",
                       "broker_unavailable", "capability_denied", "denied", "interrupted")
            observation["run_error"] = error if error in allowed else "other_run_failure"
        response = await relay.get(run + "/events", params={"limit": 100})
        calls = _observed_calls(response.raise_for_status().json(), status)
        observation["model_replies"] = len(calls)
        flags_known = all(type(call.get(flag)) is bool for call in calls for flag in ("usage_estimated", "truncated"))
        observation["estimated_replies"] = sum(call["usage_estimated"] for call in calls) if flags_known else None
        observation["truncated_replies"] = sum(call["truncated"] for call in calls) if flags_known else None
    except (TimeoutError, httpx.TimeoutException):
        raise Failed("turn_observation_timeout") from None
    except httpx.HTTPError:
        raise Failed("turn_transport_unavailable") from None
    if status != "completed":
        if observation["run_error"] == "model_unavailable" and not calls:
            confirm_inventory(pin, profile, observation)
        raise Failed("relay_design_run_failed")
    observation["stage"] = "design_proof"
    confirm_inventory(pin, profile, observation)
    check(observation["accounting"] == "recorded", "invalid_design_accounting")
    app = model_proof(row, profile.model)
    _check_design_accounting(row["usage"], calls, app["provenance"])
    check("base_revision" in app and (app["base_revision"] is None or
          type(app["base_revision"]) is str and SHA.fullmatch(app["base_revision"])), "base_revision")
    observation.update(candidate_revision=app["candidate_revision"], generated_tests=app["tests"]["total"],
                       confirmed_response_model=profile.model, pinned_model_digest=pin[0])
    return {k: app[k] for k in ("base_revision", "candidate_revision")}


def artifact_destination(artifacts, attempt_number, label):
    artifacts.parent.mkdir(parents=True, exist_ok=True)
    parent = artifacts / f"attempt-{attempt_number}"
    for path in (artifacts, parent):
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        check(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
              "private_artifact_directory_required")
    destination = parent / label
    destination.mkdir(mode=0o700)
    return destination


async def attempt(root, attempt_record, pin, cli, artifacts, profile):
    settings = {**profile.settings(), "TASK_TIMEOUT_SECONDS": str(TURN_TIMEOUT),
                "MODEL_TIMEOUT_SECONDS": str(MODEL_TIMEOUT), "TASK_TOKENS": str(TURN_TOKENS), "TASK_ACTIVE": "1"}
    project = f"crm-accept-{secrets.token_hex(6)}"
    scope = "/api/projects/" + project
    running = False
    async with services(root, None, model_settings=settings,
                        broker_factory=partial(Broker, managed_apps_only=True)) as (relay, delivery):
        (await relay.post("/api/projects", json={"id": project, "title": "בדיקת CRM"})).raise_for_status()
        conversation = (await relay.post(scope + "/conversations", json={"title": "ניהול פניות"})).raise_for_status().json()
        check(type(conversation.get("id")) is str and re.fullmatch(r"[0-9a-f]{32}", conversation["id"]),
              "invalid_conversation_id")
        chat = scope + "/conversations/" + conversation["id"]
        attempt_record.update(project=project, conversation_id=conversation["id"])
        old_spec = old_revision = portable_id = None
        try:
            for observation, goal in zip(attempt_record["turns"], (GOAL, FOLLOW_UP), strict=True):
                label = observation["goal"]
                observation["stage"] = "design"
                proof = await submit_turn(relay, chat, goal, observation, pin, profile)
                observation["stage"] = "review"
                check(proof["base_revision"] == old_revision and proof["candidate_revision"] != old_revision,
                      "wrong_followup_base")
                reviewed = await action(relay, scope, "review", proof)
                staged = await action(relay, scope, "inspect")
                check(staged["revision"] == old_revision and proof in staged["candidates"] and
                      all(reviewed[k] == v for k, v in proof.items()), "unbound_review")
                spec = reviewed["spec"]
                verify_spec(spec, old_spec)
                if running:
                    await verify_data(access, rows, priority=False)
                    await action(relay, scope, "stop", approve=True)
                    running = False
                adopted = await action(relay, scope, "adopt", proof, approve=True)
                rev = proof["candidate_revision"]
                check(adopted["status"] == "adopted" and adopted["revision"] == rev, "adoption_failed")
                observation["stage"] = "managed_runtime"
                started = await action(relay, scope, "start", {"revision": rev}, approve=True)
                running = True
                check(started["status"] == "running" and started["revision"] == rev, "start_failed")
                access = await action(relay, scope, "access", approve=True)
                if label == "initial":
                    rows = await initial_data(access)
                    await verify_data(access, rows, priority=False)
                    restarted = await action(relay, scope, "restart", {"revision": rev}, approve=True)
                    check(restarted["status"] == "running" and restarted["url"] != access["url"], "restart_not_observed")
                    access = await action(relay, scope, "access", approve=True)
                feature = label == "follow_up"
                current = await action(relay, scope, "status")
                check(current["revision"] == rev and current["status"] == "running" and current["health"] == "ready"
                      and current["instance_id"] == access["instance_id"], "active_health_failed")
                events = (await action(relay, scope, "logs"))["events"]
                names = {event["event"] for event in events if event["revision"] == rev}
                check({"proposed", "adopted", "started"} <= names and (feature or "restarted" in names) and
                      all(set(e) == {"event", "revision", "at"} for e in events), "lifecycle_history_failed")
                await verify_data(access, rows, priority=feature)
                observation.update(persisted_ids=2, api_checks="passed", feature_migration=feature)
                target = artifact_destination(artifacts, attempt_record["attempt"], label)
                observation["stage"] = "export"
                observation["release"], portable_id = await export_grade(relay, scope, target, spec, proof, access,
                                                                         delivery, root, portable_id)
                observation["stage"] = "browser"
                observation["browser"] = await asyncio.to_thread(browser_grade, access, rows, feature, target, cli)
                check(set(observation["browser"]["screenshots"]) == {"1280", "390"}, "missing_screenshots")
                async with login(access, "reader") as reader:
                    saved = (await reader.get("api/records")).raise_for_status().json()
                    check(saved["total"] == 2 and {r["id"] for r in saved["items"]} == {r["id"] for r in rows},
                          "browser_crud_left_unexpected_records")
                old_spec, old_revision = spec, rev
                observation.update(status="VERIFIED", stage="complete")
        finally:
            if running:
                await action(relay, scope, "stop", approve=True)


def measure(*, enabled, attempts, cli, artifacts, output=Path("output/validation/managed-crm.json"),
            profile=DEFAULT_PROFILE, preflight=False):
    if type(attempts) is not int or attempts not in (1, 2) or type(enabled) is not bool or (enabled and preflight):
        raise ValueError("Select one or two attempts and one execution mode")
    start, dirty = revision()
    t0 = time.monotonic()
    digest, state = profile.inventory()
    host = managed_acceptance_host(cli)
    blockers = list(host["blockers"])
    if state != "installed":
        blockers.insert(0, state)
    command = ["python", "-m", "scripts.accept_managed_crm", "--attempts", str(attempts),
               "--model", profile.model, "--endpoint", profile.endpoint]
    replay_digest = profile.expected_digest or digest
    if replay_digest:
        command.extend(["--expected-digest", replay_digest])
    if preflight:
        command.append("--preflight")
    if enabled:
        command.append("--run-local-model")
    # The local CLI location and operator-chosen output path can contain private data.
    command.extend(["--output", "output/validation/managed-crm-replay.json"])
    receipt = {"schema_version": 2, "suite": "managed-crm", "cohort": COHORT,
               "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "commit_sha": start,
               "dirty_before": dirty, "environment": {"system": platform.system(), "arch": platform.machine(),
               "python": platform.python_version()}, "model": {"provider": "local", "runtime": "ollama",
               "name": profile.model, "endpoint": profile.endpoint, "digest": digest, "expected_digest": profile.expected_digest,
               "inventory": state, "fallback": None, "max_tokens_per_turn": TURN_TOKENS},
               "profile_version": 1, "identity_evidence": "operator_trusted_local_ollama_tags",
               "limits": {"turns_per_attempt": 2, "parallel_turns": 1, "max_design_calls_per_turn": 2,
                          "max_output_tokens_per_call": 4096, "model_timeout_seconds": MODEL_TIMEOUT,
                          "turn_timeout_seconds": TURN_TIMEOUT, "observation_timeout_seconds": OBSERVATION_TIMEOUT,
                          "max_cost_usd": 0},
               "inference_authorized": enabled, "readiness": {"ready_for_approved_attempt": not blockers,
               "blockers": blockers, "host": host}, "evidence_class": "preflight_only",
               "command": command, "attempt_limit": attempts, "attempts": [], "status": "BLOCKED"}
    if blockers:
        receipt["reason"] = blockers[0]
    elif preflight:
        receipt["status"] = "READY"
    elif not enabled:
        receipt["reason"] = "local_run_requires_opt_in"
    else:
        pin = (digest, state)
        for number in range(1, attempts + 1):
            run = {"attempt": number, "turns": [{"goal": label, "submitted": False} for label in ("initial", "follow_up")]}
            receipt["attempts"].append(run)
            retry = False
            try:
                confirm_inventory(pin, profile, run)
                receipt["evidence_class"] = "relay_execution_attempt"
                with TemporaryDirectory(prefix="relay-crm-", dir="/tmp") as tmp:
                    asyncio.run(attempt(Path(tmp), run, pin, cli, artifacts, profile))
                check(all(turn.get("status") == "VERIFIED" and turn.get("submitted") is True
                      and turn.get("confirmed_response_model") == profile.model and turn.get("pinned_model_digest") == digest
                      for turn in run["turns"]), "incomplete_two_turn_acceptance")
                confirm_inventory(pin, profile, run)
                run["status"] = "VERIFIED"
                receipt["evidence_class"] = "local_model_and_independently_graded_releases"
                break
            except Blocked as error:
                run.update(status="BLOCKED", reason=str(error))
            except Failed as error:
                run.update(status="FAILED", reason=str(error))
                # Only known, completed design failures justify a fresh, explicitly budgeted attempt.
                retry = str(error) in {"hebrew_application_contract", "crm_public_contract", "feature_present_before_followup"}
            except (KeyboardInterrupt, asyncio.CancelledError):
                run.update(status="FAILED", reason="operator_interrupted")
            except (TimeoutError, subprocess.TimeoutExpired, httpx.TimeoutException):
                run.update(status="FAILED", reason="attempt_timeout")
            except Exception as error:
                run.update(status="FAILED", reason=type(error).__name__)
            for turn in run["turns"]:
                if "status" not in turn:
                    if turn["goal"] == "follow_up" and run["turns"][0]["status"] != "VERIFIED":
                        turn.update(status="BLOCKED", reason="initial_acceptance_incomplete")
                    else:
                        turn.update(status=run["status"], reason=run["reason"])
            if not retry:
                break
        statuses = {r["status"] for r in receipt["attempts"]}
        receipt["status"] = "VERIFIED" if "VERIFIED" in statuses else "FAILED" if "FAILED" in statuses else "BLOCKED"
    end, receipt["dirty_after"] = revision()
    receipt["end_commit_sha"] = end
    if end != start or not dirty and receipt["dirty_after"]:
        receipt.update(status="FAILED", reason="checkout_changed")
    receipt["duration_seconds"] = round(time.monotonic() - t0, 3)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="Fresh sanitized receipt; sibling .artifacts holds independent deliverables")
    parser.add_argument("--attempts", type=int, choices=(1, 2), default=2)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="Check readiness only; READY exits 0 without inference")
    mode.add_argument("--run-local-model", action="store_true", help="Authorize this bounded local inference run")
    parser.add_argument("--model", default=DEFAULT_PROFILE.model, help="Exact installed Ollama model name")
    parser.add_argument("--endpoint", default=DEFAULT_PROFILE.endpoint, help="Explicit literal loopback Ollama /v1 URL")
    parser.add_argument("--expected-digest", help="Require this canonical sha256 digest before any submission")
    parser.add_argument("--cli", default="playwright-cli", help="Path to pinned @playwright/cli and its Playwright dependency")
    args = parser.parse_args()
    try:
        profile = AcceptanceProfile(model=args.model, endpoint=args.endpoint, expected_digest=args.expected_digest)
    except ValueError as error:
        parser.error(str(error))
    target = args.output.resolve().with_suffix(".artifacts")
    if os.path.lexists(args.output) or os.path.lexists(target):
        parser.error("Use a fresh receipt and sibling artifact directory")
    receipt = measure(enabled=args.run_local_model, attempts=args.attempts, cli=args.cli, artifacts=target, output=args.output,
                      profile=profile, preflight=args.preflight)
    write_receipt(args.output, receipt)
    print("managed-crm", receipt["status"], receipt.get("reason", ""), "attempts", len(receipt["attempts"]))
    return {"VERIFIED": 0, "READY": 0, "FAILED": 1, "BLOCKED": 2}[receipt["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
