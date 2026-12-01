"""One-way reviewed handoff, ledger recovery and production isolation."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest

import httpx

from automation.lab_intents import LabOutbox
from automation.triggers import stamp
from backend.app import create_app
from lab.evaluation import FIXTURE, load_dataset
from lab.state import LabLedger


def envelope():
    return {"version": 1, "id": "ab" * 16, "profile": "improvement", "project": "default",
            "schedule_id": "cd" * 16, "issued_at": stamp(datetime.now(UTC)), "failure_signals": {"checks_failed": 2}}


class LabHandoffTests(unittest.TestCase):
    def test_concurrent_identical_handoffs_publish_one_private_file(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        with TemporaryDirectory() as directory:
            outbox = LabOutbox(directory)
            binding = outbox.binding()
            start = Barrier(6)
            value = envelope()

            def publish(_):
                start.wait(timeout=3)
                outbox.publish(value, binding=binding)

            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(publish, range(6)))
            self.assertEqual(list(outbox.read()), [value])

    def test_pinned_outbox_is_idempotent_and_refuses_a_replaced_directory(self):
        with TemporaryDirectory() as name:
            root = Path(name) / "outbox"
            root.mkdir(mode=0o700)
            outbox = LabOutbox(root)
            binding = outbox.binding()
            value = envelope()
            outbox.publish(value, binding=binding)
            outbox.publish(value, binding=binding)
            self.assertEqual(list(outbox.read()), [value])
            with self.assertRaises(PermissionError):
                outbox.publish(dict(value, profile="model-evaluation"), binding=binding)
            outbox.acknowledge(value)
            self.assertEqual(list(outbox.read()), [])
            root.rename(root.with_name("prior"))
            root.mkdir(mode=0o700)
            with self.assertRaises(PermissionError):
                outbox.publish(value, binding=binding)

    def test_separate_ledger_protects_dataset_and_never_repeats_interrupted_request(self):
        with TemporaryDirectory() as name:
            home = Path(name)
            value = envelope()
            dataset = load_dataset()
            with LabLedger(home) as lab:
                with self.assertRaises(ValueError):
                    lab.register_dataset(dataset.digest, dataset.version, b"changed labels")
                lab.register_dataset(dataset.digest, dataset.version, FIXTURE.read_bytes())
                self.assertTrue(lab.queue(value))
                self.assertFalse(lab.queue(value))
                self.assertEqual(lab.take({"improvement"}), value)
                key = lab.begin("improvement", dataset=dataset.digest, request=value["id"])
                lab.checkpoint(key, "reference", {"evidence": "recorded"})
            with LabLedger(home) as lab:
                self.assertEqual(lab.inspect(key)["status"], "interrupted")
                self.assertEqual(lab.inspect(key)["checkpoints"][0]["step"], "reference")
                self.assertEqual(lab.request_history()[0]["status"], "interrupted")
                self.assertFalse(lab.queue(value))
                self.assertIsNone(lab.take({"improvement"}))

    def test_refuses_production_data_directory(self):
        with TemporaryDirectory() as name:
            path = Path(name)
            (path / "workbench.sqlite3").write_bytes(b"private")
            with self.assertRaises(PermissionError):
                LabLedger(path)
            self.assertEqual((path / "workbench.sqlite3").read_bytes(), b"private")
            self.assertFalse((path / "lab.sqlite3").exists())


class AutomationLabAPITests(unittest.IsolatedAsyncioTestCase):
    async def test_reviewed_sunday_draft_only_enqueues_typed_intent(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            outbox = root / "handoff"
            outbox.mkdir(mode=0o700)
            token = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            app = create_app({**token, "DATA_DIR": str(root / "control"), "RELAY_LAB_OUTBOX": str(outbox)})
            base = "/api/projects/default/automations"
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lab.test") as client:
                    admin, operator = ({"Authorization": "Bearer " + token[role]} for role in ("ADMIN_TOKEN", "OPERATOR_TOKEN"))
                    draft = await client.post(base + "/interpret", headers=operator, json={
                        "instruction": "Every Sunday, examine your recent failures and propose an improvement.",
                        "timezone": "Asia/Jerusalem",
                    })
                    self.assertEqual(draft.status_code, 200, draft.text)
                    self.assertEqual(draft.json()["trigger"]["weekdays"], [6])
                    definition = {"title": "Review improvement", "trigger": draft.json()["trigger"],
                                  "steps": draft.json()["steps"]}
                    denied = dict(definition, steps=[{"id": "lab", "action": "lab.enqueue",
                                                     "arguments": {"profile": "terminal"}}])
                    response = await client.post(base + "/review", headers=operator, json=denied)
                    self.assertEqual(response.status_code, 422)
                    preview = (await client.post(base + "/review", headers=operator, json=definition)).json()
                    self.assertEqual(list(outbox.iterdir()), [])
                    payload = {key: preview[key] for key in ("definition", "approval")}
                    response = await client.post(base, headers=operator, json=payload)
                    self.assertEqual(response.status_code, 403)
                    response = await client.post(base, headers=admin, json=payload)
                    self.assertEqual(response.status_code, 201, response.text)
                    scope = base + "/" + response.json()["id"]
                    held = await client.post(scope + "/run", headers=operator, json={"idempotency_key": "lab-fixture"})
                    self.assertEqual((held.status_code, held.json()["code"]), (409, "global_disabled"))
                    self.assertEqual(list(outbox.iterdir()), [])
                    (await client.post("/api/automations/kill-switch", headers=admin, json={"enabled": True})).raise_for_status()
                    launched = await client.post(scope + "/run", headers=operator, json={"idempotency_key": "lab-fixture"})
                    self.assertEqual(launched.status_code, 202, launched.text)
                    run_id = launched.json()["id"]
                    async with asyncio.timeout(4):
                        while True:
                            run = (await client.get(base + "/runs/" + run_id, headers=operator)).json()
                            if run["status"] not in {"queued", "running"}:
                                break
                            await asyncio.sleep(.02)
                    self.assertEqual(run["status"], "completed", run)
                    intent, = LabOutbox(outbox).read()
                    self.assertEqual(intent["id"], run["steps"][0]["result"]["request_id"])
                    self.assertEqual(intent["profile"], "improvement")
                    self.assertEqual(intent["failure_signals"], {})
                    self.assertTrue(all(value not in str(intent) for value in token.values()))
                    self.assertFalse((root / "control" / "lab.sqlite3").exists())


class ControlledExperimentHandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_sunday_review_limits_typed_snapshot_worker_intersection_and_duplicate_dispatch(self):
        import json
        import subprocess
        import sys

        with TemporaryDirectory() as name:
            root = Path(name)
            outbox = root / "outbox"
            outbox.mkdir(mode=0o700)
            keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            app = create_app({**keys, "DATA_DIR": str(root / "state"), "RELAY_LAB_OUTBOX": str(outbox)})
            base = "/api/projects/default/automations"
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://relay.test",
            ) as client:
                async def send(method, path, role, data=None, status=200):
                    headers = {"Authorization": "Bearer " + keys[role + "_TOKEN"]}
                    response = await client.request(method, path, headers=headers, json=data)
                    self.assertEqual(response.status_code, status, (path, response.status_code))
                    return response.json()

                for role in ("VIEWER", "OPERATOR"):
                    await send("GET", base + "/lab-outcomes", role, status=403)
                # Only the default project's actual run is eligible, and its Mock provenance must survive.
                await send("POST", "/api/projects", "OPERATOR", {"id": "elsewhere", "title": "Other project"}, status=201)
                for project in ("default", "elsewhere"):
                    chat_root = f"/api/projects/{project}/conversations"
                    chat = await send("POST", chat_root, "OPERATOR", {"title": "Synthetic study"}, status=201)
                    path = chat_root + "/" + chat["id"]
                    run = await send("POST", path + "/messages", "OPERATOR",
                                     {"mode": "direct", "prompt": "Repeat OUTCOME-PRIVATE-CANARY"}, status=202)
                    async with asyncio.timeout(5):
                        while True:
                            row = await send("GET", path + "/runs/" + run["id"], "OPERATOR")
                            if row["status"] not in {"running", "queued"}:
                                break
                            await asyncio.sleep(.02)
                    self.assertEqual(row["status"], "completed")
                observed = await send("GET", base + "/lab-outcomes", "ADMIN")
                observation, = observed["rows"]
                self.assertEqual((observation["source"], observation["provenance"]), ("conversation", "simulated"))
                self.assertNotIn("OUTCOME-PRIVATE-CANARY", json.dumps(observed))
                draft = await send("POST", base + "/interpret", "OPERATOR", {
                    "timezone": "Asia/Jerusalem", "instruction": "Every Sunday at 09:15, analyze recent task failures, test candidate improvements and prepare a review."})
                self.assertEqual((draft["template"], draft["trigger"]["weekdays"], draft["trigger"]["time"]),
                                 ("lab-controlled-improvement", [6], "09:15"))
                step, = draft["steps"]
                args = step["arguments"]
                self.assertEqual(args["research_sources"], [])
                self.assertEqual(args["limits"], {"wall_seconds": 60, "cpu_seconds": 20, "max_candidates": 2, "max_cost_usd": 0})
                args["research_sources"] = ["github-ruff-project"]
                definition = {"title": "Controlled Sunday trial", "trigger": draft["trigger"], "steps": [step]}
                for invalid in (dict(args, research_sources=["http://example.invalid"]),
                                dict(args, research_sources=["github-ruff-project"] * 2),
                                dict(args, limits=dict(args["limits"], max_cost_usd=1)),
                                dict(args, limits=dict(args["limits"], max_candidates=True))):
                    rejected = dict(definition, steps=[dict(step, arguments=invalid)])
                    await send("POST", base + "/review", "ADMIN", rejected, status=422)
                preview = await send("POST", base + "/review", "OPERATOR", definition)
                body = {key: preview[key] for key in ("approval", "definition")}
                await send("POST", base, "OPERATOR", body, status=403)
                created = await send("POST", base, "ADMIN", body, status=201)
                path = base + "/" + created["id"] + "/run"
                await send("POST", "/api/automations/kill-switch", "ADMIN", {"enabled": True})
                delivery = {"idempotency_key": "controlled-sunday-a"}
                run = await send("POST", path, "OPERATOR", delivery, status=202)
                again = await send("POST", path, "OPERATOR", delivery, status=202)
                self.assertEqual(again["id"], run["id"])
                async with asyncio.timeout(5):
                    while True:
                        row = await send("GET", base + "/runs/" + run["id"], "OPERATOR")
                        if row["status"] not in {"running", "queued"}:
                            break
                        await asyncio.sleep(.02)
                self.assertEqual(row["status"], "completed", row["error"])
                intent, = LabOutbox(outbox).read()
                self.assertEqual(intent["observations"], observed)
                self.assertEqual((intent["version"], intent["limits"], intent["research_sources"]), (2, args["limits"], args["research_sources"]))
                self.assertEqual(row["steps"][0]["result"]["request_id"], intent["id"])
                self.assertTrue(all(key not in json.dumps(intent) for key in keys.values()))

            # The real worker has a lower CPU/candidate limit and grants zero sources.
            # A successful Mock run provides no justification to manufacture a failing task.
            home = root / "lab"
            command = [sys.executable, "-m", "lab", "--home", str(home), "worker", "--once", "--outbox", str(outbox),
                       "--profile", "controlled-improvement", "--cpu-seconds", "4", "--max-candidates", "1"]
            first = await asyncio.to_thread(subprocess.run, command, text=True, capture_output=True, timeout=20)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIsNone(json.loads(await asyncio.to_thread(subprocess.check_output, command, text=True, timeout=20)))
            self.assertEqual(list(LabOutbox(outbox).read()), [])
            with LabLedger(home) as lab:
                entry, = lab.request_history()
                self.assertEqual((entry["status"], entry["id"]), ("completed", intent["id"]))
                record = lab.inspect(entry["run_id"])
                self.assertEqual(record["inputs"]["limits"]["cpu_seconds"], 4)
                self.assertEqual(record["inputs"]["limits"]["max_candidates"], 1)
                self.assertEqual(record["inputs"]["families"], [])
                observation = next(cp for cp in record["checkpoints"] if cp["step"] == "observe")
                self.assertEqual(observation["evidence"]["research"]["mode"], "offline")

    async def test_metadata_requires_both_source_grants_and_retains_only_reported_fields(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch

        from automation.lab_intents import DEFAULT_LIMITS
        from integrations.net import HTTPResponse
        from lab.__main__ import execute
        from lab.maintenance import MAINTENANCE_SOURCES, run_maintenance

        chosen = "github-ruff-project"
        class Fixture:
            def __init__(self):
                self.calls = []

            async def request(self, method, url, *, allowed_hosts, headers, **options):
                self.calls.append((method, url, allowed_hosts))
                if (method, url) != ("GET", MAINTENANCE_SOURCES[chosen].url) or "Authorization" in headers:
                    raise AssertionError("Metadata request escaped the reviewed intersection")
                body = {"full_name": "astral-sh/ruff", "html_url": "https://github.com/astral-sh/ruff", "private": False,
                        "archived": False, "language": "Rust", "license": {"spdx_id": "MIT"}, "readme": "UNPUBLISHED"}
                return HTTPResponse(200, {"content-type": "application/json"}, json.dumps(body).encode(), url)

        transport = Fixture()
        async def capture(sources):
            return await run_maintenance(sources, transport=transport)
        with TemporaryDirectory() as home, LabLedger(home) as lab:
            request = dict(envelope(), version=2, profile="controlled-improvement", failure_signals={},
                           limits=DEFAULT_LIMITS.copy(), observations={"version": 1, "rows": []},
                           research_sources=[chosen, "hf-baai-embeddings"])
            lab.queue(request)
            lab.take({"controlled-improvement"})
            args = SimpleNamespace(max_candidates=1, cpu_seconds=3, wall_seconds=5, heldout=None,
                                   allow_source=[chosen, "github-ruff-release"])
            with patch("lab.__main__.run_maintenance", side_effect=capture):
                result = await execute(lab, args, "controlled-improvement", request)
            first = lab.inspect(result["run_id"])["checkpoints"][0]["evidence"]
            feed, = first["research"]["feeds"]
            self.assertEqual((feed["id"], feed["records"][0]["license_spdx"]), (chosen, "MIT"))
            self.assertNotIn("UNPUBLISHED", json.dumps(first))
            self.assertEqual(transport.calls, [("GET", MAINTENANCE_SOURCES[chosen].url, ("api.github.com",))])
