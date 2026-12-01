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
