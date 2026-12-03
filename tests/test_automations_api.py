"""Phase 5 authorization and workflow execution through the real Relay API."""

import asyncio
from contextlib import closing
from hashlib import sha256
import json
from unittest.mock import AsyncMock
import secrets
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import httpx
from fastapi.testclient import TestClient

from automation.state import AutomationStore, utc_now
from backend.app import create_app
from backend.runtime import AUTOMATION_RESTORE_HOLD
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
        await self.call("POST", "/api/automations/kill-switch", {"enabled": True}, role="ADMIN")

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

    async def test_review_rejects_invalid_step_graphs_before_activation(self):
        summary = {"id": "report", "action": "project.summary"}
        later = {"id": "followup", "action": "project.summary"}
        for name, steps in (
            ("duplicate IDs", [summary, summary]),
            ("forward reference", [dict(summary, when={"step": "followup", "field": "project", "equals": "one"}), later]),
            ("self reference", [dict(summary, when={"step": "report", "field": "project", "equals": "one"})]),
        ):
            with self.subTest(graph=name):
                denied = await self.call("POST", self.base + "/review", self.spec(name, steps), status=422)
                self.assertEqual(denied["code"], "invalid_plan")
        overview = await self.call("GET", self.base)
        self.assertEqual((overview["items"], overview["runs"]), ([], []))
        schedule = await self.define(self.spec("Conditional summary", [
            summary, dict(later, when={"step": "report", "field": "project", "equals": "two"}),
        ]))
        completed = await self.terminal(await self.manual(schedule))
        self.assertEqual(completed["status"], "completed")
        self.assertEqual([(step["status"], step["attempts"]) for step in completed["steps"]],
                         [("completed", 1), ("skipped", 0)])

    async def test_cancelled_delivery_and_notice_remain_scoped_after_worker_restart(self):
        # Hold the worker so cancellation races neither polling nor a partially dispatched action.
        await self.app.state.automations.close()
        schedule = await self.define(self.spec("Summary", [{"id": "report", "action": "project.summary"}]))
        queued = await self.manual(schedule)
        path = f"/runs/{queued['id']}/cancel"
        other = "/api/projects/two/automations"
        await self.call("POST", other + path, status=404)
        await self.call("POST", self.base + path, role="VIEWER", status=403)
        cancelled = await self.call("POST", self.base + path)
        self.assertEqual((cancelled["status"], cancelled["steps"][0]["attempts"]), ("cancelled", 0))
        await self.call("POST", self.base + path, status=409)
        await self.app.state.automations.start()
        replay = await self.manual(schedule)
        self.assertEqual((replay["id"], replay["status"]), (queued["id"], "cancelled"))
        notice, = (await self.call("GET", self.base))["notifications"]
        self.assertEqual((notice["kind"], notice["run_id"]), ("cancelled", queued["id"]))
        ack = f"/notifications/{notice['id']}/ack"
        await self.call("POST", other + ack, status=404)
        self.assertIsNone((await self.call("GET", self.base))["notifications"][0]["read_at"])
        first_ack = await self.call("POST", self.base + ack)
        self.assertTrue(first_ack["read_at"])
        self.assertEqual((await self.call("POST", self.base + ack))["read_at"], first_ack["read_at"])
        fresh = await self.terminal(await self.manual(schedule, "fresh-request"))
        self.assertNotEqual(fresh["id"], queued["id"])
        self.assertEqual((fresh["status"], fresh["steps"][0]["attempts"]), ("completed", 1))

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



    async def test_project_change_schedule_compares_managed_manifest_and_rejects_retarget(self):
        from execution.broker import Broker

        broker = Broker(Path(self.data.name) / "source", None, None)
        class LocalBroker:
            socket = "/fixture/relay.sock"
            async def call(self, project, operation):
                self_test.assertEqual(operation, "files.list")
                return broker.dispatch(project, operation, {})
        self_test = self
        target = LocalBroker()
        self.app.state.automation_actions.broker = target
        broker.dispatch("one", "files.import", {"files": {"sample.py": "name = 'one'\n"}})
        broker.dispatch("two", "files.import", {"files": {"private.py": "other project"}})
        draft = await self.call("POST", self.base + "/interpret", {
            "instruction": "Every morning, review project changes", "timezone": "Asia/Jerusalem"})
        self.assertEqual((draft["template"], draft["trigger"]["time"]), ("project-changes", "08:00"))
        schedule = await self.define({key: draft[key] for key in ("title", "steps", "trigger")})
        first = await self.terminal(await self.manual(schedule))
        original = first["steps"][0]["result"]
        self.assertTrue(original["baseline"])
        self.assertEqual(list(original["manifest"]), ["sample.py"])
        broker.dispatch("one", "files.write", {"path": "sample.py", "content": "updated",
                                                "expected_sha256": original["manifest"]["sample.py"]})
        broker.dispatch("one", "files.write", {"path": "added.py", "content": "new", "expected_sha256": None})
        second = await self.terminal(await self.manual(schedule, "next-morning"))
        report = second["steps"][0]["result"]
        self.assertFalse(report["baseline"])
        self.assertEqual(report["changes"], {"added": ["added.py"], "removed": [], "modified": ["sample.py"]})
        target.socket = "/new/relay.sock"
        stopped = await self.terminal(await self.manual(schedule, "changed-broker"))
        self.assertEqual(stopped["error"]["code"], "scope_changed")

    async def install_public_integration(self, name, kind, config):
        root = "/api/projects/one/integrations"
        await self.call("POST", root, {"id": name, "kind": kind, "config": config}, role="ADMIN", status=201)
        await self.call("POST", f"{root}/{name}/state", {"enabled": True}, role="ADMIN")
        return f"{root}/{name}"

    async def test_new_issues_check_exact_repo_dedup_and_disable_before_dispatch(self):
        target = await self.install_public_integration("issues", "github", {"repository": "fixture/samples"})
        observed = [8, 6]
        calls = []
        async def get(method, url, *, headers=None, **options):
            self.assertEqual((method, url), ("GET", "https://api.github.com/repos/fixture/samples/issues?state=open&per_page=10"))
            self.assertNotIn("Authorization", headers)
            calls.append(url)
            body = [{"number": n, "title": "Issue " + str(n), "body": "untrusted issue contents", "state": "open"}
                    for n in observed]
            return HTTPResponse(200, {"content-type": "application/json"}, json.dumps(body).encode(), url)
        self.transport.request = get
        wrong = await self.call("POST", self.base + "/interpret", {"instruction": "Daily check new issues in other/repository"})
        self.assertEqual(wrong["steps"][0]["arguments"]["integration"], "")
        draft = await self.call("POST", self.base + "/interpret", {"instruction": "Daily check new issues from the approved repository"})
        self.assertEqual(draft["template"], "new-issues")
        args = draft["steps"][0]["arguments"]
        self.assertEqual(args, {"integration": "issues", "confirm_no_cost": False})
        value = {k: draft[k] for k in ("title", "trigger", "steps")}
        await self.call("POST", self.base + "/review", value, status=403)
        args["confirm_no_cost"] = True
        schedule = await self.define(value)
        first = await self.terminal(await self.manual(schedule))
        self.assertTrue(first["steps"][0]["result"]["baseline"])
        self.assertEqual(first["steps"][0]["result"]["new_issues"], [])
        observed[:] = [10, 8, 5]
        second = await self.terminal(await self.manual(schedule, "second-scan"))
        receipt = second["steps"][0]["result"]
        self.assertEqual(receipt["repository"], "fixture/samples")
        self.assertEqual([r["number"] for r in receipt["new_issues"]], [10])
        self.assertNotIn("untrusted issue contents", json.dumps(receipt))
        self.assertEqual((await self.manual(schedule, "second-scan"))["id"], second["id"])
        await self.call("POST", target + "/state", {"enabled": False}, role="ADMIN")
        denied = await self.terminal(await self.manual(schedule, "permission-revoked"))
        self.assertEqual(denied["error"]["code"], "disabled")
        self.assertEqual(len(calls), 2)

    async def test_weekly_research_extracts_cited_evidence_from_one_approved_source_only(self):
        profile = await self.install_public_integration("docs", "web", {"allowed_hosts": ["docs.example.com"],
                                                                       "search_provider": "wikimedia"})
        url = "https://docs.example.com/indexing"
        text = b"Database indexing improves the lookup of database records."
        async def get(method, requested, *, headers=None, **options):
            self.assertEqual((method, requested), ("GET", url))
            self.assertNotIn("Authorization", headers)
            return HTTPResponse(200, {"content-type": "text/plain"}, text, url)
        self.transport.request = AsyncMock(side_effect=get)
        draft = await self.call("POST", self.base + "/interpret", {
            "instruction": "Weekly research database indexing using " + url})
        self.assertEqual((draft["template"], draft["trigger"]["weekdays"]), ("weekly-research", [0]))
        step, = draft["steps"]
        args = step["arguments"]
        self.assertEqual(args, {"topic": "database indexing", "url": url, "integration": "docs", "confirm_no_cost": False})
        args["confirm_no_cost"] = True
        for forbidden in ("http://docs.example.com/a", "https://another.example.com/b", url + "?token=private"):
            with self.subTest(url=forbidden):
                response = await self.client.post(self.base + "/review", json=self.spec("weekly", [
                    dict(step, arguments=dict(args, url=forbidden))]), headers={"Authorization": "Bearer " + self.keys["ADMIN_TOKEN"]})
                self.assertEqual(response.status_code, 403, response.text)
        schedule = await self.define({k: draft[k] for k in ("title", "steps", "trigger")})
        outcome = await self.terminal(await self.manual(schedule))
        report = outcome["steps"][0]["result"]
        self.assertTrue(report["matched"])
        self.assertIn("indexing", report["excerpt"])
        self.assertEqual(report["source"]["sha256"], sha256(text).hexdigest())
        self.assertEqual(report["source"]["url"], url)
        await self.call("POST", profile + "/state", {"enabled": False}, role="ADMIN")
        denied = await self.terminal(await self.manual(schedule, "research-revoked"))
        self.assertEqual(denied["error"]["code"], "disabled")
        self.transport.request.assert_awaited_once()
        unsupported = await self.call("POST", self.base + "/interpret", {
            "instruction": "Every morning, water the tree"}, status=422)
        self.assertEqual(unsupported["code"], "unsupported_intent")
        await self.call("POST", self.base + "/interpret", {"instruction": "Weekly delete old GitHub issues"}, status=422)

    async def test_failed_checks_generate_revision_bound_proposals_and_new_passing_check_clears_failure(self):
        chats = self.app.state.store.conversations
        src = "a" * 64
        def saved_failure(project, filename):
            chat = chats.create_conversation(project, "Review", actor="admin")
            run = chats.create_run(project, chat["id"], "Repair this module", "workflow", 2000,
                                  plan={"strategy": "repository", "nodes": ["repository"]}, actor="admin")
            chats.start(run["id"])
            checks = {"ok": False, "source_sha256": src, "failure_details": [
                {"test": "test_price", "exception": "KeyError", "frames": [{"path": filename, "line": 8}]}]}
            chats.save_engineering_progress(run["id"], "repository", {"verification": checks}, {})
            receipt = {"tool": "repository.verify", "outcome": "returned", "check_status": "failed", "source_sha256": src,
                       "diagnostic": "tests_failed", "tests": {"run": 2, "failures": 1, "errors": 0, "skipped": 0}}
            chats.event(run["id"], "repository.receipt", receipt)
            return run["id"], receipt
        run_id, receipt = saved_failure("one", "pricing.py")
        other, _ = saved_failure("two", "foreign.py")
        draft = await self.call("POST", self.base + "/interpret", {
            "instruction": "Every Monday inspect test failures and propose fixes"})
        self.assertEqual(draft["template"], "test-failures")
        schedule = await self.define({k: draft[k] for k in ("title", "steps", "trigger")})
        result = (await self.terminal(await self.manual(schedule)))["steps"][0]["result"]
        self.assertNotIn(other, json.dumps(result))
        self.assertFalse(result["applied"])
        self.assertEqual(result["failure_count"], 1)
        proposal, = result["proposals"]
        self.assertEqual(proposal["run_id"], run_id)
        hint, = proposal["locations"]
        self.assertEqual((hint["test"], hint["path"], hint["line"], hint["exception"]), ("test_price", "pricing.py", 8, "KeyError"))
        self.assertIn("lookup", hint["suggestion"])
        self.assertEqual(proposal["tests"]["failures"], 1)
        self.assertEqual(proposal["source_sha256"], src)
        chats.event(run_id, "repository.receipt", dict(receipt, check_status="passed", diagnostic="passed"))
        second = await self.terminal(await self.manual(schedule, "fixed-checks"))
        self.assertEqual(second["steps"][0]["result"]["proposals"], [])


    async def test_scheduled_request_reuses_prior_reviewed_effect_without_a_second_dispatch(self):
        address = "https://fixture.example.com/annotation"
        await self.install_public_integration("fixture", "http", {"origin": "https://fixture.example.com", "auth": "none",
            "operations": {"annotate": {"method": "POST", "path": "/annotation", "effect": "reversible_write", "format": "text"}}})
        self.transport.request = AsyncMock(return_value=HTTPResponse(200, {"content-type": "text/plain"}, b"recorded", address))
        schedule = await self.define(self.spec("Prepare annotation for human approval", [{
            "id": "ask", "action": "integration.review", "arguments": {"integration": "fixture", "capability": "annotate", "arguments": {}}}]))
        first = await self.terminal(await self.manual(schedule))
        pending = first["steps"][0]["result"]
        self.assertEqual(pending["status"], "approval_required")
        self.transport.request.assert_not_awaited()
        path = "/api/projects/one/integrations/approvals/" + pending["approval_id"] + "/decision"
        decision = await self.call("POST", path, {"approve": True}, role="ADMIN")
        self.assertEqual(decision["status"], "completed")
        second = await self.terminal(await self.manual(schedule, "later-occurrence"))
        receipt = second["steps"][0]["result"]
        self.assertEqual((receipt["status"], receipt["approval_id"]), ("completed", pending["approval_id"]))
        self.assertEqual((await self.manual(schedule, "later-occurrence"))["id"], second["id"])
        self.transport.request.assert_awaited_once()
        self.assertEqual(self.transport.request.await_args.args, ("POST", address))

    async def test_interrupted_research_preserves_remote_dispatch_and_duplicate_identity_after_reopen(self):
        from automation.state import AutomationStore, utc_now
        await self.install_public_integration("docs", "web", {"allowed_hosts": ["docs.example.com"],
                                                              "search_provider": "wikimedia"})
        sent = asyncio.Event()
        async def unfinished(method, url, **kwargs):
            sent.set()
            await asyncio.Future()
        self.transport.request = AsyncMock(side_effect=unfinished)
        schedule = await self.define(self.spec("Read one approved topic", [
            {"id": "weekly", "action": "research.topic", "arguments": {"integration": "docs", "topic": "Indexing",
             "url": "https://docs.example.com/index", "confirm_no_cost": True}}]))
        started = await self.manual(schedule, "unique-research-event")
        await asyncio.wait_for(sent.wait(), 3)
        await self.app.state.automations.close()
        with closing(Store(Path(self.data.name) / "workbench.sqlite3")) as reopened:
            saved = AutomationStore(reopened)
            saved.recover(utc_now())
            row = saved.run("one", started["id"])
            self.assertEqual((row["status"], row["steps"][0]["attempts"]), ("uncertain", 1))
            self.assertEqual(saved.get("one", schedule["id"])["status"], "paused")
            replay = saved.manual("one", schedule["id"], utc_now(), idempotency_key="unique-research-event")
            self.assertEqual(replay["id"], started["id"])
            self.assertIsNone(saved.claim(utc_now(), max_active=2))
        self.transport.request.assert_awaited_once()

    async def test_scheduled_skill_pins_exact_version_inputs_and_rejects_reenabled_generation(self):
        url = "/api/projects/one/skills/project/brief"
        definition = {"schema_version": 1, "title": "Project brief", "description": "Describe this project",
                      "instructions": "Summarize local project metadata.", "triggers": ["project brief"], "inputs": {},
                      "steps": [{"action": "project.summary", "arguments": {}}],
                      "tests": [{"inputs": {}, "expect": [{"step": 0, "field": "project", "equals": "skill-fixture"}]}]}
        state = await self.call("POST", url + "/draft", {"expected_generation": 0, "definition": definition},
                                status=201, role="ADMIN")
        for op in ("validate", "test", "enable"):
            state = await self.call("POST", url + "/" + op, {"version": 1, "expected_generation": state["generation"]}, role="ADMIN")
        interpreted = await self.call("POST", self.base + "/interpret", {"instruction": "Daily run project skill brief v1"})
        self.assertEqual(interpreted["template"], "run-skill")
        value = {k: interpreted[k] for k in ("title", "trigger", "steps")}
        schedule = await self.define(value)
        self.assertEqual(schedule["spec"]["grants"][0]["skill"]["generation"], state["generation"])
        result = (await self.terminal(await self.manual(schedule)))["steps"][0]["result"]
        self.assertEqual(result["actions"], ["project.summary"])
        self.assertEqual(result["slug"], "brief")
        self.assertNotIn("recent_tasks", json.dumps(result))
        self.assertIn(result["receipt_id"], [r["receipt_id"] for r in (await self.call("GET", "/api/projects/one/skills/receipts"))["items"]])
        for op in ("disable", "enable"):
            state = await self.call("POST", url + "/" + op, {"version": 1, "expected_generation": state["generation"]}, role="ADMIN")
        denied = await self.terminal(await self.manual(schedule, "after-skill-reenabled"))
        self.assertEqual(denied["error"]["code"], "scope_changed")
        self.assertEqual(len((await self.call("GET", "/api/projects/one/skills/receipts"))["items"]), 1)


class SchedulerDefaultTests(unittest.TestCase):
    def test_existing_default_requires_persisted_administrator_authority(self):
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        auth = {"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}
        for version in (7, SCHEMA_VERSION):
            for grant in ("none", "operator", "foreign-plan", "admin-plan", "admin-switch"):
                with self.subTest(version=version, grant=grant), TemporaryDirectory() as name:
                    with closing(Store(Path(name) / "workbench.sqlite3")) as store:
                        with store._write():
                            store._db.execute("UPDATE automation_settings SET enabled=1 WHERE id=1")
                        state = AutomationStore(store)
                        if grant == "admin-switch":
                            state.set_global(True, "admin", utc_now())
                        if grant in {"operator", "foreign-plan", "admin-plan"}:
                            definition = {
                                "title": "Previously reviewed schedule", "trigger": {"kind": "event", "event": "test.review"},
                                "steps": [{"id": "summary", "action": "project.summary", "arguments": {}, "replay_safe": True}],
                                "budget": {"max_tokens": 0, "max_steps": 1, "max_attempts": 1, "timeout_seconds": 20,
                                           "max_cost_usd": 0}, "misfire": "skip", "expires_at": None, "grants": []}
                            creator = "admin" if grant == "admin-plan" else "operator"
                            old = state.create("default", definition, creator, utc_now())
                            if grant == "foreign-plan":
                                store.audit("admin", "automation.create", {"project": "other", "schedule": old["id"]})
                        if version == 7:
                            with store._write():
                                store._db.execute("ALTER TABLE conversation_messages DROP COLUMN replies")
                                store._db.execute("ALTER TABLE conversation_runs DROP COLUMN strength")
                                store._db.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                                store._db.execute("DROP TABLE chat_search_policy")
                                store._db.execute("PRAGMA user_version=7")
                        self.assertEqual(check_schema(store._db), version)
                    with TestClient(create_app({**keys, "DATA_DIR": name}), headers=auth) as api:
                        snapshot = api.get("/api/projects/default/automations").raise_for_status().json()
                        self.assertEqual(snapshot["enabled"], grant in {"admin-plan", "admin-switch"})
                        if grant in {"operator", "foreign-plan", "admin-plan"}:
                            self.assertEqual(snapshot["items"][0]["spec"], old["spec"])

    def test_fresh_and_restored_copies_require_an_admin_reenable_before_dispatch(self):
        switch = "/api/automations/kill-switch"
        base = "/api/projects/default/automations"
        with TemporaryDirectory() as name:
            root = Path(name)
            keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            auth = {"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}
            src, target = root / "source", root / "restored"
            def server(data, **overrides):
                return TestClient(create_app({**keys, "DATA_DIR": str(data), **overrides}), headers=auth)

            with server(src) as api:
                overview = api.get(base).raise_for_status().json()
                self.assertFalse(overview["enabled"])
                self.assertEqual(overview["items"], [])
                for role in ("OPERATOR", "VIEWER"):
                    denied = api.post(switch, json={"enabled": True},
                                      headers={"Authorization": "Bearer " + keys[role + "_TOKEN"]})
                    self.assertEqual(denied.status_code, 403)
                spec = {"title": "Review-only project count", "trigger": {"kind": "event", "event": "test.review"},
                        "steps": [{"id": "count", "action": "project.summary"}]}
                review = api.post(base + "/review", json=spec).raise_for_status().json()
                schedule = api.post(base, json={k: review[k] for k in ("definition", "approval")}).raise_for_status().json()
                path = base + "/" + schedule["id"] + "/run"
                self.assertEqual(api.post(path, json={"idempotency_key": "initial-hold"}).json()["code"], "global_disabled")
                api.post(switch, json={"enabled": True}).raise_for_status()
            with server(src) as api:
                self.assertTrue(api.get(base).raise_for_status().json()["enabled"])
            with closing(Store(src / "workbench.sqlite3")) as store:
                queued = AutomationStore(store).manual("default", schedule["id"], utc_now(), idempotency_key="pending-snapshot")
            snap = root / "snapshot"
            manifest = backup(src, snap)
            self.assertEqual(restore(snap, target), manifest)
            self.assertEqual(sha256((target / "workbench.sqlite3").read_bytes()).hexdigest(), manifest["database"]["sha256"])
            self.assertTrue((target / AUTOMATION_RESTORE_HOLD).is_file())
            with server(target) as api:
                current = api.get(base).raise_for_status().json()
                self.assertFalse(current["enabled"])
                self.assertEqual(current["items"][0]["spec"], schedule["spec"])
                self.assertEqual(current["items"][0]["status"], "enabled")
                row = api.get(base + "/runs/" + queued["id"]).raise_for_status().json()
                self.assertEqual(row["status"], "cancelled")
                self.assertTrue(all(step["attempts"] == 0 for step in row["steps"]))
                self.assertFalse((target / AUTOMATION_RESTORE_HOLD).exists())
                api.post(switch, json={"enabled": True}).raise_for_status()
                self.assertEqual(api.post(path, json={"idempotency_key": "new-approved-run"}).status_code, 202)
            with server(target, RELAY_AUTOMATIONS_DISABLED="1") as api:
                self.assertTrue(api.get(base).raise_for_status().json()["environment_disabled"])
                self.assertEqual(api.post(switch, json={"enabled": True}).json()["code"], "disabled")
            with server(target) as api:
                self.assertFalse(api.get(base).raise_for_status().json()["enabled"])
            with self.assertRaisesRegex(ValueError, "must be 0 or 1"):
                server(target, RELAY_AUTOMATIONS_DISABLED="yes")
            (snap / AUTOMATION_RESTORE_HOLD).write_text("pretend enable")
            with self.assertRaisesRegex(ValueError, "unexpected entries"):
                restore(snap, root / "unauthorized")
            self.assertFalse((root / "unauthorized").exists())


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
                self.assertFalse(AutomationStore(current).global_enabled())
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
