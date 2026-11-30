import secrets
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from backend.app import create_app


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.keys = {role: secrets.token_urlsafe(32) for role in ("admin", "operator", "viewer")}
        env = {role.upper() + "_TOKEN": key for role, key in self.keys.items()}
        app = create_app(dict(env, DATA_DIR=directory.name))
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.store = app.state.store
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"))
        self.base = "/api/projects/lab/history"

    def auth(self, role="operator"):
        return {"Authorization": "Bearer " + self.keys[role]}

    def completed(self, task_id, project="lab", parent=None):
        self.store.create_task(task_id, project, "private question", previous_task_id=parent)
        self.store.set_task(task_id, "completed", result="private answer", usage={"calls": 1})

    async def test_page_is_stable_across_insertions_and_equal_timestamps(self):
        with patch("memory.store.now", return_value="2026-01-01T01:02:03.000001+00:00"):
            for key in ("a", "b", "c", "d"):
                self.completed(key)
            self.completed("other-id", "other")
        first = (await self.client.get(self.base, params={"limit": 2}, headers=self.auth("viewer"))).json()
        self.assertEqual([row["id"] for row in first["items"]], ["d", "c"])
        self.assertNotIn("result", first["items"][0])
        cursor = first["next_cursor"]
        self.completed("newer")
        self.store.delete_task("lab", "c", "admin")
        last = (await self.client.get(self.base, params={"limit": 2, "before": cursor},
                                      headers=self.auth("viewer"))).json()
        self.assertEqual([row["id"] for row in last["items"]], ["b", "a"])
        self.assertIsNone(last["next_cursor"])
        self.assertEqual((await self.client.get("/api/projects/other/history", params={"before": cursor},
                                                headers=self.auth())).status_code, 422)
        self.assertEqual((await self.client.get(self.base, params={"before": "invalid"},
                                                headers=self.auth())).status_code, 422)
        self.assertEqual((await self.client.get(self.base)).status_code, 401)

    async def test_complete_export_and_metadata_only_audit(self):
        self.completed("origin")
        # Exports include the whole timeline even when normal polling returns one page.
        for index in range(225):
            self.store.add_event("origin", "worker", {"index": index})
        url = self.base + "/origin/export"
        self.assertEqual((await self.client.get(url, headers=self.auth("viewer"))).status_code, 403)
        snap = (await self.client.get(url, headers=self.auth())).json()
        self.assertEqual(snap["version"], 1)
        self.assertEqual(snap["task"]["result"], "private answer")
        self.assertEqual(len(snap["events"]), 227)
        self.assertEqual(snap["events"][-1]["detail"], {"index": 224})
        self.assertEqual(
            (await self.client.get(url.replace("lab", "other"), headers=self.auth())).status_code, 404)
        self.assertNotIn("private", str(self.store.audits()))
        self.assertEqual(self.store.audits()[0]["actor"], "operator")

    async def test_admin_confirmation_terminal_and_project_isolation(self):
        self.completed("origin")
        self.completed("next", parent="origin")
        for status in ("running", "queued"):
            self.store.create_task(status, "lab", "active")
            if status == "running":
                self.store.set_task(status, "running")
            response = await self.client.post(self.base + "/" + status + "/delete",
                                              json={"confirm_id": status}, headers=self.auth("admin"))
            self.assertEqual(response.status_code, 409)
        url = self.base + "/origin/delete"
        body = {"confirm_id": "origin"}
        self.assertEqual((await self.client.post(url, json=body, headers=self.auth())).status_code, 403)
        self.assertEqual((await self.client.post(url, json={"confirm_id": "next"},
                                                 headers=self.auth("admin"))).status_code, 409)
        self.assertEqual((await self.client.post(url.replace("lab", "other"), json=body,
                                                 headers=self.auth("admin"))).status_code, 404)
        self.assertEqual((await self.client.post(url, json=body, headers=self.auth("admin"))).json(),
                         {"deleted": "origin"})
        self.assertEqual((await self.client.post(url, json=body, headers=self.auth("admin"))).status_code, 404)
        with self.assertRaises(KeyError):
            self.store.task("origin")
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM events WHERE task_id='origin'").fetchone()[0], 0)
        linked = [e["detail"]["previous_task"] for e in self.store.events("next") if e["kind"] == "followup"]
        self.assertEqual(linked, ["origin"])
        self.assertEqual(self.store.audits()[0]["detail"], {"id": "origin", "project": "lab"})
