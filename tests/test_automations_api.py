"""Phase 5 authorization and workflow execution through the real Relay API."""

import asyncio
from contextlib import closing
import secrets
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import httpx

from backend.app import create_app
from integrations.net import HTTPResponse
from memory.store import (CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, KNOWLEDGE_SCHEMA,
                          SCHEMA, SCHEMA_VERSION, Store, check_schema)
from scripts.archive import backup, restore


class FixtureTransport:
    def __init__(self):
        self.calls = []

    async def request(self, method, url, *, headers=None, **options):
        self.calls.append((method, url))
        assert method == "GET"
        assert headers["Authorization"] == "Bearer approved-fixture-integration-secret"
        return HTTPResponse(200, {"content-type": "text/plain"}, b"local fixture response", url)


class AutomationAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.data = TemporaryDirectory()
        self.addCleanup(self.data.cleanup)
        self.keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.transport = FixtureTransport()
        self.app = create_app({**self.keys, "DATA_DIR": self.data.name, "MODEL_MOCK_DELAY_MS": "160"},
                              integration_transport=self.transport)
        lifespan = self.app.router.lifespan_context(self.app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://relay.test")
        self.addAsyncCleanup(self.client.aclose)
        for project in ("one", "two"):
            await self.call("POST", "/api/projects", {"id": project, "title": project}, status=201)
        self.base = "/api/projects/one/automations"

    async def call(self, method, path, body=None, *, role="OPERATOR", status=200):
        response = await self.client.request(method, path, json=body, headers={
            "Authorization": "Bearer " + self.keys[role + "_TOKEN"],
        })
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    @staticmethod
    def spec(title, steps, **options):
        return {"title": title, "steps": steps, "trigger": {"kind": "event", "event": "project.test"}, **options}

    async def define(self, value):
        reviewed = await self.call("POST", self.base + "/review", value)
        return await self.call("POST", self.base, {
            "definition": reviewed["definition"], "approval": reviewed["approval"],
        }, role="ADMIN", status=201)

    async def manual(self, schedule, delivery="manual-attempt"):
        return await self.call("POST", f"{self.base}/{schedule['id']}/run", {"idempotency_key": delivery}, status=202)

    async def terminal(self, run):
        async with asyncio.timeout(4):
            while True:
                row = await self.call("GET", self.base + f"/runs/{run['id']}")
                if row["status"] not in {"queued", "running"}:
                    return row
                await asyncio.sleep(.025)

    async def integration(self):
        base = "/api/projects/one/integrations"
        config = {"origin": "https://example.com", "auth": "bearer", "operations": {
            "health": {"method": "GET", "path": "/health", "effect": "read", "format": "text"},
            "deploy": {"method": "POST", "path": "/deploy", "effect": "production"},
        }}
        await self.call("POST", base, {"id": "server", "kind": "http", "config": config}, role="ADMIN", status=201)
        await self.call("PUT", base + "/server/credential", {"secret": "approved-fixture-integration-secret"}, role="ADMIN")
        await self.call("POST", base + "/server/state", {"enabled": True}, role="ADMIN")
        return base, config

    async def test_review_exact_activation_role_scope_and_duplicate_manual(self):
        draft = await self.call("POST", self.base + "/interpret", {
            "instruction": "כל בוקר בשעה 08:00: סכם את מצב הפרויקט", "timezone": "Asia/Jerusalem",
        })
        self.assertEqual(draft["trigger"]["time"], "08:00")
        self.assertEqual(draft["trigger"]["timezone"], "Asia/Jerusalem")
        self.assertEqual((await self.call("GET", self.base))["items"], [])
        reviewed = await self.call("POST", self.base + "/review", self.spec("Read project", [
            {"id": "report", "action": "project.summary"},
        ]))
        payload = {"definition": reviewed["definition"], "approval": reviewed["approval"]}
        await self.call("POST", self.base, payload, status=403)
        await self.call("POST", self.base, dict(payload, definition=dict(reviewed["definition"], title="Changed")),
                        role="ADMIN", status=403)
        await self.call("POST", "/api/projects/two/automations", payload, role="ADMIN", status=403)
        first = await self.call("POST", self.base, payload, role="ADMIN", status=201)
        replay = await self.call("POST", self.base, payload, role="ADMIN", status=201)
        self.assertEqual(first["id"], replay["id"])
        await self.call("GET", self.base, role="VIEWER", status=403)
        run = await self.manual(first)
        finished = await self.terminal(run)
        self.assertEqual(finished["steps"][0]["result"]["project"], "one")
        self.assertEqual((await self.manual(first))["id"], run["id"])
        await self.call("GET", "/api/projects/two/automations/runs/" + run["id"], status=404)
        notices = (await self.call("GET", self.base))["notifications"]
        acknowledged = await self.call("POST", self.base + "/notifications/" + notices[0]["id"] + "/ack")
        self.assertTrue(acknowledged["read_at"])
        await self.call("POST", self.base + f"/{first['id']}/state", {"enabled": False})
        await self.call("POST", self.base + f"/{first['id']}/state", {"enabled": True}, status=403)
        await self.call("POST", self.base + f"/{first['id']}/state", {"enabled": True}, role="ADMIN")

    async def test_approved_read_never_expands_and_writes_need_separate_approval(self):
        base, config = await self.integration()
        health = {"integration": "server", "capability": "health", "arguments": {}, "confirm_no_cost": True}
        read = {"id": "observe", "action": "integration.read", "arguments": health}
        await self.call("POST", self.base + "/review", self.spec("Read without cost review", [
            dict(read, arguments=dict(health, confirm_no_cost=False)),
        ]), status=403)
        await self.call("POST", self.base + "/review", self.spec("Unattended deploy", [
            dict(read, arguments=dict(health, capability="deploy")),
        ]), status=403)
        await self.call("POST", self.base + "/review", self.spec("Command denied", [
            {"id": "shell", "action": "terminal.run", "arguments": {"argv": ["sh"]}},
        ]), status=403)
        safe = await self.define(self.spec("Approved health", [read]))
        self.assertEqual(self.transport.calls, [])
        result = await self.terminal(await self.manual(safe))
        self.assertEqual(result["steps"][0]["result"]["data"]["text"], "local fixture response")
        self.assertEqual(self.transport.calls, [("GET", "https://example.com/health")])
        await self.call("PUT", base + "/server", {"config": config}, role="ADMIN")
        await self.call("POST", base + "/server/state", {"enabled": True}, role="ADMIN")
        changed = await self.terminal(await self.manual(safe, "after-config-change"))
        self.assertEqual(changed["error"]["code"], "scope_changed")
        self.assertEqual(len(self.transport.calls), 1)
        approval = await self.define(self.spec("Request reviewed deployment", [{
            "id": "owner", "action": "integration.review",
            "arguments": {"integration": "server", "capability": "deploy", "arguments": {}},
        }]))
        pending = await self.terminal(await self.manual(approval))
        self.assertEqual(pending["status"], "completed")
        receipt = pending["steps"][0]["result"]
        self.assertEqual(receipt["status"], "approval_required")
        pending_integration, = (await self.call("GET", base))["approvals"]
        self.assertEqual(pending_integration["id"], receipt["approval_id"])
        self.assertEqual(pending_integration["status"], "pending")
        self.assertIn("approval_required", [notice["kind"] for notice in (await self.call("GET", self.base))["notifications"]])
        self.assertEqual(len(self.transport.calls), 1)

    async def test_oversized_model_request_respects_budget_and_keeps_safe_checkpoint(self):
        report = {"id": "report", "action": "project.summary"}
        inference = {"id": "model", "action": "model.summarize",
                     "arguments": {"instruction": "א" * 900, "include": ["report"]}}
        await self.call("POST", self.base + "/review", self.spec("Invalid budget", [report, inference],
                                                                 budget={"max_tokens": 0}), status=422)
        plan = await self.define(self.spec("Short budget", [report, inference], budget={"max_tokens": 256}))
        run = await self.terminal(await self.manual(plan))
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["steps"][0]["status"], "completed")
        self.assertEqual(run["steps"][1]["attempts"], 1)
        self.assertEqual(run["error"]["code"], "budget_exhausted")
        await self.call("POST", "/api/automations/kill-switch", {"enabled": False}, role="ADMIN")
        await self.call("POST", self.base + f"/{plan['id']}/run", {}, status=409)

    async def test_scheduled_conversation_resume_keeps_exact_plan(self):
        path = "/api/projects/one/conversations"
        chat = await self.call("POST", path, {"title": "Saved project"}, status=201)
        path += "/" + chat["id"]
        initial = await self.call("POST", path + "/messages", {"prompt": "Compute 6 + 7.", "mode": "direct"}, status=202)
        route = path + "/runs/" + initial["id"]
        async with asyncio.timeout(2):
            while not (saved := await self.call("GET", route))["plan"]:
                await asyncio.sleep(.015)
        await self.call("POST", route + "/cancel")
        approved = await self.define(self.spec("Continue saved plan", [{"id": "resume", "action": "conversation.resume",
                                     "arguments": {"conversation": chat["id"], "run_id": initial["id"]}}]))
        row = await self.terminal(await self.manual(approved))
        self.assertEqual(row["status"], "completed", row["error"])
        self.assertEqual(row["steps"][0]["result"]["run_id"], initial["id"])
        after = await self.call("GET", route)
        self.assertEqual(after["plan"], saved["plan"])
        self.assertEqual(after["dispatches"], 2)
        self.assertTrue(after["result"]["simulated"])


class AutomationBackupTests(unittest.TestCase):
    def test_v5_memory_survives_v6_upgrade_and_automation_archive(self):
        from datetime import UTC, datetime, timedelta

        from automation.state import AutomationStore
        from automation.triggers import stamp

        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "v5"
            source.mkdir(mode=0o700)
            (source / "workspace").mkdir()
            position = source / "workbench.sqlite3"
            with closing(sqlite3.connect(position)) as old, old:
                schema = (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, KNOWLEDGE_SCHEMA)
                old.executescript("".join(path.read_text() for path in schema))
                old.execute("PRAGMA user_version=5")
                old.execute("INSERT INTO projects VALUES('previous','Previous project','before','before')")
                self.assertEqual(check_schema(old), 5)
            position.chmod(0o600)
            with closing(Store(position)) as current:
                self.assertEqual(check_schema(current._db), SCHEMA_VERSION)
                job = AutomationStore(current).create("previous", {
                    "title": "Persisted local digest",
                    "trigger": {"kind": "once", "at": stamp(datetime.now(UTC) + timedelta(days=1))},
                    "budget": {"max_steps": 1, "max_attempts": 2, "timeout_seconds": 15,
                               "max_tokens": 0, "max_cost_usd": 0},
                    "steps": [{"id": "report", "action": "project.summary", "arguments": {}, "replay_safe": True}],
                    "misfire": "skip", "expires_at": None, "grants": [],
                }, "admin", datetime.now(UTC))
            self.assertEqual(backup(source, root / "archive")["schema"], SCHEMA_VERSION)
            restore(root / "archive", root / "new")
            with closing(Store(root / "new" / "workbench.sqlite3")) as current:
                self.assertEqual(AutomationStore(current).get("previous", job["id"]), job)
