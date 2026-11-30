import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from backend.app import create_app
from backend.runtime import InstanceLock
from memory.store import Store


class APITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.keys = {
            role: secrets.token_urlsafe(32) for role in ("admin", "operator", "viewer")
        }
        self.env = {k.upper() + "_TOKEN": v for k, v in self.keys.items()}
        self.env.update(DATA_DIR=self.directory.name, MODEL_MOCK_DELAY_MS="8")

    @asynccontextmanager
    async def server(self):
        app = create_app(self.env)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                yield client

    def auth(self, role="operator"):
        return {"Authorization": "Bearer " + self.keys[role]}

    async def finish(self, client, key):
        async with asyncio.timeout(4):
            while True:
                row = (
                    await client.get("/api/tasks/" + key, headers=self.auth())
                ).json()
                if row["status"] not in {"running", "queued"}:
                    return row
                await asyncio.sleep(0.01)

    async def test_preloaded_openapi_includes_the_runtime_bearer_requirement(self):
        app = create_app(self.env)
        app.openapi()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            self.assertEqual((await c.get("/api/schema")).status_code, 401)
            spec = (await c.get("/api/schema", headers=self.auth())).json()
            self.assertEqual(spec["security"], [{"roleKey": []}])
            self.assertEqual(
                spec["components"]["securitySchemes"]["roleKey"]["scheme"], "bearer"
            )
            self.assertEqual(spec["paths"]["/healthz"]["get"]["security"], [])

    async def test_private_task_tree_followup_and_restart(self):
        async with self.server() as c:
            self.assertEqual((await c.get("/api/tasks")).status_code, 401)
            self.assertEqual((await c.get("/healthz")).json(), {"status": "ok"})
            self.assertEqual(
                (await c.get("/api/schema", headers=self.auth())).status_code, 200
            )
            data = {"project": "lab", "prompt": "השווה שתי אפשרויות לתוכנה מקומית"}
            r = await c.post("/api/tasks", json=data, headers=self.auth())
            self.assertEqual(r.status_code, 202, r.text)
            key = r.json()["id"]
            job = await self.finish(c, key)
            self.assertEqual(job["status"], "completed", job)
            self.assertEqual(job["usage"]["calls"], 4)
            events = (
                await c.get(
                    "/api/tasks/" + key + "/events", headers=self.auth("viewer")
                )
            ).json()
            self.assertIn(2, [e["detail"].get("depth") for e in events])
            follow = await c.post(
                f"/api/tasks/{key}/followup",
                headers=self.auth(),
                json={"prompt": "סכם במשפט"},
            )
            self.assertEqual(follow.status_code, 202)
            next_job = await self.finish(c, follow.json()["id"])
            self.assertEqual(
                (next_job["project"], next_job["prompt"]), ("lab", "סכם במשפט")
            )
            events = (
                await c.get(
                    "/api/tasks/" + next_job["id"] + "/events", headers=self.auth()
                )
            ).json()
            self.assertEqual(
                [
                    e["detail"]["previous_task"]
                    for e in events
                    if e["kind"] == "followup"
                ],
                [key],
            )
        async with self.server() as c:
            response = await c.get("/api/tasks/" + key, headers=self.auth())
            self.assertEqual(response.json()["result"], job["result"])
            self.assertEqual(
                (
                    await c.get("/api/tasks?project=unrelated", headers=self.auth())
                ).json(),
                [],
            )

    async def test_installed_readiness_and_no_waiting_capacity(self):
        self.env.update(TASK_ACTIVE="1", TASK_QUEUED="0", MODEL_MOCK_DELAY_MS="1500")
        async with self.server() as c:
            self.assertEqual((await c.get("/api/readiness")).status_code, 401)
            route = "/api/readiness"
            idle = (await c.get(route, headers=self.auth("viewer"))).json()
            self.assertEqual(idle["database"], "readable")
            self.assertEqual(idle["scheduler"]["queue_limit"], 0)
            receipt = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Capacity check"})
            key = receipt.json()["id"]
            busy = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Second submission"})
            self.assertEqual(busy.status_code, 429)
            current = (await c.get(route, headers=self.auth("viewer"))).json()["scheduler"]
            self.assertEqual(current["running"] + current["queued"], 1)
            await c.post("/api/tasks/" + key + "/cancel", headers=self.auth())
            self.assertEqual((await c.get(route, headers=self.auth())).json()["scheduler"], idle["scheduler"])

    async def test_terminal_write_failure_closes_admission_until_restart(self):
        write = Store.set_task

        def fail_terminal(store, task_id, status, *args, **kwargs):
            if status in {"completed", "failed"}:
                raise sqlite3.OperationalError("synthetic private storage detail")
            return write(store, task_id, status, *args, **kwargs)

        async with self.server() as c:
            with patch.object(Store, "set_task", fail_terminal), self.assertLogs(
                "orchestration.engine", level="ERROR"
            ) as logged:
                receipt = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Isolated test"})
                self.assertEqual(receipt.status_code, 202)
                task_url = f"/api/tasks/{receipt.json()['id']}"
                async with asyncio.timeout(2):
                    while (await c.get("/api/readiness", headers=self.auth())).status_code != 503:
                        await asyncio.sleep(.02)
            self.assertNotIn("private storage detail", " ".join(logged.output))
            self.assertEqual((await c.get(task_url, headers=self.auth())).json()["status"], "running")
            cancel = await c.post(task_url + "/cancel", headers=self.auth())
            self.assertEqual(cancel.status_code, 503)
            refused = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Refused"})
            self.assertEqual(refused.status_code, 503)
            self.assertEqual(refused.json(), {"detail": "Scheduler unavailable"})
        async with self.server() as c:
            self.assertEqual((await c.get("/api/readiness", headers=self.auth())).status_code, 200)
            recovered = (await c.get(task_url, headers=self.auth())).json()
            self.assertEqual(recovered["status"], "interrupted")

    async def test_database_errors_return_redacted_service_unavailable(self):
        async with self.server() as c:
            with patch.object(Store, "create_task", side_effect=sqlite3.OperationalError("private database detail")):
                refused = await c.post("/api/tasks", headers=self.auth(), json={"prompt": "Refused"})
            self.assertEqual(refused.status_code, 503)
            self.assertEqual(refused.json(), {"detail": "State database unavailable"})
            self.assertEqual((await c.get("/api/tasks", headers=self.auth())).json(), [])

    async def test_cancel_and_roles(self):
        self.env["MODEL_MOCK_DELAY_MS"] = "900"
        async with self.server() as c:
            data = {"prompt": "Cancel this run"}
            self.assertEqual(
                (
                    await c.post("/api/tasks", json=data, headers=self.auth("viewer"))
                ).status_code,
                403,
            )
            key = (await c.post("/api/tasks", json=data, headers=self.auth())).json()[
                "id"
            ]
            self.assertEqual(
                (
                    await c.post(f"/api/tasks/{key}/cancel", headers=self.auth())
                ).status_code,
                200,
            )
            self.assertEqual((await self.finish(c, key))["status"], "cancelled")
            self.assertEqual(
                (
                    await c.post(f"/api/tasks/{key}/cancel", headers=self.auth())
                ).status_code,
                409,
            )
            self.assertEqual(
                (await c.get("/api/audit", headers=self.auth())).status_code, 403
            )
            self.assertEqual(
                (
                    await c.get(
                        "/api/projects/lab/knowledge", headers=self.auth("viewer")
                    )
                ).status_code,
                403,
            )

    async def test_files_approval_bound_decision_and_audit(self):
        async with self.server() as c:
            base = "/api/projects/lab/files"
            file = {"path": "one.txt", "content": "  הזחה\n"}
            self.assertEqual(
                (await c.post(base, json=file, headers=self.auth())).status_code, 201
            )
            read = await c.post(
                base + "/read", json={"path": file["path"]}, headers=self.auth()
            )
            self.assertEqual(read.json()["content"], file["content"])
            bad = await c.post(
                base + "/read", json={"path": "../sibling"}, headers=self.auth()
            )
            self.assertIn(bad.status_code, {403, 422})
            req = await c.post(
                base + "/deletion-requests",
                json={"path": "one.txt"},
                headers=self.auth(),
            )
            self.assertEqual(req.status_code, 201, req.text)
            route = "/api/approvals/" + req.json()["id"]
            self.assertEqual(
                (
                    await c.post(route, json={"approve": True}, headers=self.auth())
                ).status_code,
                403,
            )
            for ambiguous in ("yes", "false", 1, 0, None):
                invalid = await c.post(
                    route, json={"approve": ambiguous}, headers=self.auth("admin")
                )
                self.assertEqual(invalid.status_code, 422)
            pending = (
                await c.get("/api/approvals?project=lab", headers=self.auth())
            ).json()
            self.assertEqual(pending[0]["status"], "pending")
            ok = await c.post(route, json={"approve": True}, headers=self.auth("admin"))
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertGreaterEqual(
                (
                    await c.post(
                        route, json={"approve": True}, headers=self.auth("admin")
                    )
                ).status_code,
                400,
            )
            self.assertEqual(
                (
                    await c.post(
                        base + "/read", json={"path": "one.txt"}, headers=self.auth()
                    )
                ).status_code,
                404,
            )
            self.assertTrue(
                (await c.get("/api/audit", headers=self.auth("admin"))).json()
            )

    async def test_every_knowledge_item_can_be_browsed_within_its_project(self):
        async with self.server() as c:
            base = "/api/projects/lab/knowledge"
            auth = self.auth()
            ids = set()
            for index in range(101):
                response = await c.post(
                    base,
                    headers=auth,
                    json={
                        "title": f"Note {index}",
                        "content": "reference",
                        "scope": "shared",
                    },
                )
                self.assertEqual(response.status_code, 201)
                ids.add(response.json()["id"])
            first = (await c.get(base, headers=auth)).json()
            last = (
                await c.get(base, params={"limit": 10, "offset": 100}, headers=auth)
            ).json()
            self.assertEqual((len(first), len(last)), (100, 1))
            self.assertEqual({row["id"] for row in first + last}, ids)
            for params in (
                {"offset": -1},
                {"offset": 257},
                {"limit": 101},
                {"q": "reference", "offset": 10},
            ):
                self.assertEqual(
                    (await c.get(base, params=params, headers=auth)).status_code, 422
                )
            other = await c.get(
                "/api/projects/other/knowledge?offset=100", headers=auth
            )
            self.assertEqual(other.json(), [])

    async def test_knowledge_lifecycle_and_scoped_export(self):
        async with self.server() as c:
            url = "/api/projects/lab/knowledge"
            item = {
                "title": "מסמך",
                "content": "  שורה\n",
                "scope": "shared",
                "kind": "document",
            }
            key = (await c.post(url, headers=self.auth(), json=item)).json()["id"]
            self.assertEqual(
                (await c.get(url + "?q=שורה", headers=self.auth())).json()[0]["id"], key
            )
            update = {"title": "עדכון", "content": "תוכן חלופי"}
            self.assertEqual(
                (await c.put(url + "/" + key, headers=self.auth(), json=update)).json()[
                    "content"
                ],
                update["content"],
            )
            self.assertEqual(
                (await c.get("/api/projects/lab/export", headers=self.auth())).json()[
                    "documents"
                ][0]["id"],
                key,
            )
            self.assertEqual(
                (
                    await c.post(
                        url + "/" + key + "/delete",
                        headers=self.auth("admin"),
                        json={"confirm_id": "other"},
                    )
                ).status_code,
                409,
            )
            self.assertEqual(
                (
                    await c.post(
                        url + "/" + key + "/delete",
                        headers=self.auth("admin"),
                        json={"confirm_id": key},
                    )
                ).status_code,
                200,
            )

    async def test_application_uses_its_supplied_profile_configuration(self):
        profile = Path(self.directory.name) / "extra.json"
        profile.write_text(
            json.dumps(
                [{"id": "editor", "label": "Editor", "role": "Edit supplied prose"}]
            )
        )
        self.env["WORKBENCH_AGENT_PROFILES"] = str(profile)
        async with self.server() as client:
            agents = (await client.get("/api/agents", headers=self.auth())).json()
            self.assertIn("editor", [agent["id"] for agent in agents])

    async def test_ingress_fails_closed(self):
        async with self.server() as c:
            self.assertEqual(
                (
                    await c.post(
                        "/api/tasks",
                        headers=self.auth(),
                        json={"prompt": "hello", "allow_external": True},
                    )
                ).status_code,
                422,
            )
            self.assertEqual(
                (
                    await c.post(
                        "/api/tasks",
                        headers={**self.auth(), "origin": "https://other.test"},
                        json={"prompt": "hello"},
                    )
                ).status_code,
                403,
            )
            self.assertEqual(
                (
                    await c.post(
                        "/api/tasks", headers=self.auth(), content=b"x" * (400 * 1024)
                    )
                ).status_code,
                413,
            )
            for _ in range(20):
                self.assertEqual((await c.get("/api/session")).status_code, 401)
            self.assertEqual((await c.get("/api/session")).status_code, 429)
            self.assertEqual(
                (await c.get("/api/session", headers=self.auth())).status_code, 200
            )
            with self.assertRaises(RuntimeError), InstanceLock(
                Path(self.directory.name)
            ):
                pass
        with self.assertRaises(ValueError):
            create_app({**self.env, "ADMIN_TOKEN": self.keys["viewer"]})
