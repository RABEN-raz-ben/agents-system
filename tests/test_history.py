import json
import secrets
import sqlite3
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

    async def test_insights_are_scoped_bounded_and_report_only_recorded_measures(self):
        self.completed("other", "elsewhere")
        for index in range(25):
            self.store.create_task(f"t{index}", "lab", "private transcript")
            self.store.set_task(f"t{index}", "completed", usage={"total_tokens": 4, "elapsed_ms": 10})
        self.store.create_task("old-format", "lab", "private question")
        self.store.set_task("old-format", "failed", usage={"total_tokens": True, "elapsed_ms": "bad"})
        repo = self.store.conversations
        for index in range(25):
            thread = repo.create_conversation("lab", f"private title {index}", actor="operator")
            run = repo.create_run("lab", thread["id"], "private transcript", "direct", 100, actor="operator")
            repo.start(run["id"])
            repo.finish(run["id"], "completed", result={"answer": "private reply"}, usage={"elapsed_ms": 12, "total_tokens": 5, "cost_usd": 0})
        path = "/api/projects/lab/insights"
        self.assertEqual((await self.client.get(path)).status_code, 401)
        self.assertEqual((await self.client.get(path, headers=self.auth("viewer"))).status_code, 403)
        for role in ("operator", "admin"):
            response = await self.client.get(path, headers=self.auth(role))
            summary = response.raise_for_status().json()
            self.assertTrue(summary["more_threads"])
            self.assertEqual(summary["threads_sampled"], 24)
            tasks, runs = summary["tasks"], summary["conversation_runs"]
            self.assertEqual((tasks["sampled"], tasks["failed"], tasks["total_tokens"]), (24, 1, 92))
            self.assertEqual((tasks["elapsed_records"], tasks["median_elapsed_ms"]), (23, 10))
            self.assertIsNone(tasks["cost_usd"])
            self.assertEqual((runs["sampled"], runs["total_tokens"], runs["median_elapsed_ms"]), (24, 120, 12))
            self.assertEqual((runs["cost_records"], runs["cost_usd"]), (24, 0))
            self.assertNotIn("private", response.text)
        self.assertEqual((await self.client.get(path.replace("lab", "missing"), headers=self.auth())).status_code, 404)
        foreign = (await self.client.get(path.replace("lab", "elsewhere"), headers=self.auth())).json()
        self.assertEqual(foreign["tasks"]["sampled"], 1)
        self.assertIsNone(foreign["tasks"]["total_tokens"])
        self.assertEqual(foreign["conversation_runs"]["sampled"], 0)

    async def test_insights_count_recorded_zeroes_and_exclude_inflight_durations(self):
        for task, status, usage in (
            ("live", "running", {"elapsed_ms": 1000, "uncertain_calls": 3, "total_tokens": 2}),
            ("done", "completed", {"elapsed_ms": 0, "cost_usd": 0, "total_tokens": 0}),
            ("stopped", "interrupted", {"elapsed_ms": 20, "uncertain_calls": 0}),
            ("bad", "cancelled", {"cost_usd": -1, "total_tokens": 1.5, "uncertain_calls": True}),
        ):
            self.store.create_task(task, "lab", "test task")
            self.store.set_task(task, status, usage=usage)
        self.store.create_task("waiting", "lab", "test task")
        metrics = (await self.client.get("/api/projects/lab/insights", headers=self.auth())).raise_for_status().json()["tasks"]
        self.assertEqual((metrics["sampled"], metrics["completed"], metrics["active"],
                          metrics["interrupted"], metrics["cancelled"]), (5, 1, 2, 1, 1))
        self.assertEqual((metrics["usage_records"], metrics["total_tokens"]), (2, 2))
        self.assertEqual((metrics["cost_records"], metrics["cost_usd"]), (1, 0))
        self.assertEqual((metrics["uncertain_records"], metrics["uncertain_calls"]), (2, 3))
        self.assertEqual((metrics["elapsed_records"], metrics["median_elapsed_ms"]), (2, 10))

    async def test_stream_reconnect_drains_more_than_a_page_of_recorded_events(self):
        repo = self.store.conversations
        thread = repo.create_conversation("default", "Stream", actor="operator")["id"]
        run = repo.create_run("default", thread, "Stream a greeting", "direct", 100, actor="operator")["id"]
        repo.start(run)
        for index in range(108):
            repo.event(run, "answer_delta", {"text": f"שלום {index}\n"})
        repo.finish(run, "completed", result={"answer": "Complete"})
        url = f"/api/projects/default/conversations/{thread}/runs/{run}"
        first = (await self.client.get(url + "/events?limit=5", headers=self.auth())).raise_for_status().json()
        cursor = first[-1]["id"]
        replay = (await self.client.get(url + "/stream", params={"after": cursor}, headers=self.auth())).raise_for_status()
        events = [json.loads(line.removeprefix("data: ")) for line in replay.text.splitlines() if line.startswith("data: ")]
        all_events = first + events
        self.assertEqual([e["detail"]["text"] for e in all_events if e["kind"] == "answer_delta"],
                         [f"שלום {index}\n" for index in range(108)])
        self.assertEqual([e["id"] for e in all_events], sorted({e["id"] for e in all_events}))
        self.assertEqual((events[-1]["kind"], events[-1]["detail"]), ("run.status", {"status": "completed"}))
        end = await self.client.get(url + "/stream", params={"after": events[-1]["id"]}, headers=self.auth())
        self.assertEqual((end.status_code, end.content), (200, b""))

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

    async def test_failed_delete_rolls_back_timeline_and_can_be_retried(self):
        self.completed("original")
        self.store.add_event("original", "worker", {"index": 1})
        url = self.base + "/original"
        snapshot = (await self.client.get(url + "/export", headers=self.auth())).raise_for_status().json()
        delete = {"headers": self.auth("admin"), "json": {"confirm_id": "original"}}
        with patch.object(self.store, "_audit", side_effect=sqlite3.OperationalError("private diagnostic")):
            failed = await self.client.post(url + "/delete", **delete)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("private diagnostic", failed.text)
        restored = (await self.client.get(url + "/export", headers=self.auth())).raise_for_status().json()
        self.assertEqual(restored, snapshot)
        self.assertEqual((await self.client.post(url + "/delete", **delete)).status_code, 200)
        self.assertEqual((await self.client.get(url + "/export", headers=self.auth())).status_code, 404)
        self.assertEqual([a["actor"] for a in self.store.audits() if a["action"] == "history.delete"], ["admin"])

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
