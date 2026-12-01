"""Exercise revision and instance-bound lifecycle approvals through the private HTTP API."""

from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest

from execution.client import BrokerClient
from scripts.accept_repository_model import repository_api
from tests.browser.application_fixture import SPEC


API = "/api/projects/default/engineering"


class ApplicationApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        keys = {k: secrets.token_urlsafe(32) for k in ("ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN")}
        self.auth = {name: {"Authorization": "Bearer " + keys[name + "_TOKEN"]} for name in ("VIEWER", "OPERATOR")}
        config = {**keys, "MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"}
        self.api = await self.enterAsyncContext(repository_api(root, None, config))
        # Proposals come from the trusted broker client. Every approval and lifecycle operation uses HTTP.
        broker = BrokerClient(root / "broker.sock")
        proof = await broker.call("default", "application.propose", {"base_revision": None, "spec": SPEC})
        pair = {key: proof[key] for key in ("base_revision", "candidate_revision")}
        self.revision = proof["candidate_revision"]
        installed = await self.claim(await self.approve("adopt", pair))
        self.assertEqual(installed.status_code, 200)

    async def post(self, endpoint, body, headers=None):
        response = await self.api.post(API + endpoint, json=body, headers=headers)
        self.assertEqual(response.headers.get_list("cache-control"), ["no-store"])
        self.assertEqual(response.headers.get("referrer-policy"), "no-referrer")
        return response

    async def approve(self, operation, args=None):
        body = {"operation": "application." + operation, "arguments": args or {}}
        response = await self.post("/approval", body)
        self.assertEqual(response.status_code, 200)
        receipt = response.json()
        self.assertEqual((receipt["operation"], receipt["project"], receipt["arguments"]),
                         (body["operation"], "default", body["arguments"]))
        self.assertNotIn("credentials", receipt["review"])
        self.assertNotIn("url", receipt["review"])
        return {**body, "approval": receipt["approval"]}

    async def claim(self, body, headers=None):
        return await self.post("/actions", body, headers)

    async def start(self):
        started = await self.claim(await self.approve("start", {"revision": self.revision}))
        self.assertEqual(started.status_code, 200)
        self.assertNotIn("credentials", started.json())
        return started.json()["instance_id"]

    async def test_access_is_admin_only_one_use_and_uncached(self):
        action = {"operation": "application.access", "arguments": {}}
        for role in ("VIEWER", "OPERATOR"):
            self.assertEqual((await self.post("/approval", action, self.auth[role])).status_code, 403)
        blocked = await self.post("/approval", action)
        self.assertEqual((blocked.status_code, blocked.json()["code"]), (409, "app_stopped"))
        await self.start()
        ticket = await self.approve("access")
        for role in ("VIEWER", "OPERATOR"):
            refused = await self.claim(ticket, self.auth[role])
            self.assertEqual(refused.status_code, 403)
            self.assertNotIn("credentials", refused.json())
        allowed = await self.claim(ticket)
        self.assertEqual(allowed.status_code, 200)
        access = allowed.json()
        self.assertTrue(set(access["credentials"]) == {"editor", "reader"})
        self.assertTrue(access["credentials"]["reader"] != access["credentials"]["editor"])
        repeat = await self.claim(ticket)
        self.assertEqual((repeat.status_code, repeat.json()["code"]), (403, "approval_required"))
        audit = (await self.api.get("/api/audit")).raise_for_status()
        logs = await self.claim({"operation": "application.logs", "arguments": {}})
        events = logs.raise_for_status().json()["events"]
        self.assertTrue(all(set(e) == {"event", "revision", "at"} for e in events))
        private_values = [*access["credentials"].values(), access["url"], ticket["approval"]]
        self.assertTrue(all(value not in response.text for response in (logs, audit) for value in private_values))

    async def test_restart_invalidates_old_access_and_stop_approvals(self):
        old_id = await self.start()
        tickets = [await self.approve(op) for op in ("access", "stop")]
        restarted = await self.claim(await self.approve("restart", {"revision": self.revision}))
        self.assertEqual(restarted.status_code, 200)
        new_id = restarted.json()["instance_id"]
        self.assertNotEqual(new_id, old_id)
        for ticket in tickets:
            stale = await self.claim(ticket)
            self.assertEqual((stale.status_code, stale.json()["code"]), (409, "conflict"))
            self.assertNotIn("credentials", stale.json())
            self.assertEqual((await self.claim(ticket)).status_code, 403)
        current = await self.claim({"operation": "application.status", "arguments": {}})
        self.assertEqual(current.json()["instance_id"], new_id)
        self.assertEqual((current.json()["status"], current.json()["health"]), ("running", "ready"))
        self.assertEqual((await self.claim(await self.approve("stop"))).json()["status"], "stopped")
