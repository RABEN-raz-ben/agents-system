import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import httpx

from backend.app import create_app
from backend.build_info import source_checkout
from backend.conversation_runs import DurableBudget
from backend.runtime import InstanceLock
from memory.store import Store
from models import Gateway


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

    async def test_checkout_diagnostics_are_available_only_in_the_authenticated_session(self):
        commit = "f" * 40
        self.assertEqual(source_checkout(Path(self.directory.name)), {})
        async with self.server() as client:
            for checkout in ({}, {"commit": commit, "tracked_changes": True}):
                with patch("backend.app.source_checkout", return_value=checkout) as lookup:
                    denied = await client.get("/api/session")
                    self.assertEqual(denied.status_code, 401)
                    self.assertNotIn("report_build", denied.json())
                    lookup.assert_not_called()
                    session = await client.get("/api/session", headers=self.auth())
                    self.assertEqual(session.status_code, 200)
                    self.assertEqual(session.json()["report_build"], {"version": "0.1.0", **checkout})

    async def new_conversation(self, client, project="lab"):
        response = await client.post("/api/projects", json={"id": project, "title": "מעבדה"}, headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        prefix = f"/api/projects/{project}/conversations"
        response = await client.post(prefix, json={"title": "סיכום שבועי"}, headers=self.auth())
        self.assertEqual(response.status_code, 201, response.text)
        return prefix + "/" + response.json()["id"]

    async def test_static_demo_creation_cannot_fall_back_to_text_without_broker(self):
        prompt = ("בנה דמו מקומי בעברית לחנות מוצרי חשמל. אל תכתוב לי תוכנית בלבד: "
                  "צור קובץ index.html בתיקייה חדשה ומבודדת בשם relay-store-demo. "
                  "בדוק שבקשה למקרר עד 60 ס״מ מחזירה מוצר אחד.")
        async with self.server() as client:
            path = await self.new_conversation(client)
            rejected = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": prompt, "mode": "auto", "strength": "medium"})
            self.assertEqual(rejected.status_code, 503, rejected.text)
            self.assertEqual(rejected.json()["code"], "broker_unavailable")
            original = (await client.get(path, headers=self.auth())).raise_for_status().json()
            self.assertEqual(original["messages"], [])
            self.assertEqual(original["runs"], [])

            advice = await client.post(path + "/messages", headers=self.auth(),
                                       json={"prompt": "הסבר איך ליצור קובץ index.html לחנות בלי ליצור קבצים.",
                                             "mode": "auto", "strength": "medium"})
            self.assertEqual(advice.status_code, 202, advice.text)
            run_path = path + "/runs/" + advice.json()["id"]
            async with asyncio.timeout(5):
                (await client.get(run_path + "/stream", headers=self.auth())).raise_for_status()
            result = (await client.get(run_path, headers=self.auth())).raise_for_status().json()
            self.assertEqual(result["status"], "completed", result["error"])
            self.assertIsNone(result.get("strategy"))

    async def test_conversation_stream_with_project_scope_followup_and_restart(self):
        async with self.server() as client:
            self.assertEqual((await client.get("/api/projects")).status_code, 401)
            self.assertEqual((await client.get("/api/projects", headers=self.auth("viewer"))).status_code, 403)
            advertised = (await client.get("/api/session", headers=self.auth())).json()["features"]
            self.assertTrue(advertised["conversations"])
            self.assertEqual((await client.get("/api/extensions", headers=self.auth())).json()["version"], 1)
            path = await self.new_conversation(client)
            self.assertEqual((await client.get(path.replace("/lab/", "/default/"), headers=self.auth())).status_code, 404)
            for prompt in ("סכם את מטרות הפרויקט", "המשך עם דוגמה"):
                sent = await client.post(path + "/messages", headers=self.auth(), json={"prompt": prompt, "mode": "direct"})
                self.assertEqual(sent.status_code, 202, sent.text)
                run_path = path + "/runs/" + sent.json()["id"]
                self.assertEqual((await client.get(run_path + "/stream")).status_code, 401)
                async with asyncio.timeout(5):
                    response = await client.get(run_path + "/stream", headers=self.auth())
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
                batch = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                self.assertGreater(len(batch), 1)
                self.assertEqual([e["id"] for e in batch], sorted({e["id"] for e in batch}))
                cursor = batch[0]["id"]
                replay = await client.get(run_path + f"/events?after={cursor}", headers=self.auth())
                self.assertEqual(replay.json(), batch[1:])
                run = (await client.get(run_path, headers=self.auth())).json()
                self.assertEqual((run["status"], run["plan"]["mode"]), ("completed", "direct"), run)
                self.assertTrue(run["result"]["simulated"])
            conversation = (await client.get(path, headers=self.auth())).json()
            self.assertEqual([m["role"] for m in conversation["messages"]], ["user", "assistant", "user", "assistant"])
        async with self.server() as client:
            self.assertEqual((await client.get(path, headers=self.auth())).json(), conversation)

    async def test_transcript_cursor_keeps_its_page_when_another_turn_arrives(self):
        async with self.server() as client:
            path = await self.new_conversation(client)

            async def turn(prompt):
                sent = await client.post(path + "/messages", json={"prompt": prompt, "mode": "direct"}, headers=self.auth())
                sent.raise_for_status()
                run_id = sent.json()["id"]
                async with asyncio.timeout(5):
                    (await client.get(path + "/runs/" + run_id + "/stream", headers=self.auth())).raise_for_status()
                return run_id

            first = await turn("First question")
            second = await turn("Second question")
            initial = (await client.get(path, params={"limit": 3}, headers=self.auth())).raise_for_status().json()
            self.assertEqual([m["role"] for m in initial["messages"]], ["assistant", "user", "assistant"])
            self.assertEqual([r["id"] for r in initial["runs"]], [first, second])
            await turn("New arrival")
            previous = (await client.get(path, params={"limit": 3, "before": initial["next_cursor"]},
                                         headers=self.auth())).raise_for_status().json()
            self.assertEqual([(m["role"], m["content"]) for m in previous["messages"]], [("user", "First question")])
            self.assertEqual([r["id"] for r in previous["runs"]], [first])
            self.assertIsNone(previous["next_cursor"])

    async def test_run_reads_and_controls_require_the_owning_project_and_thread(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            foreign_project = await self.new_conversation(client, "other")
            sibling = (await client.post("/api/projects/lab/conversations", json={"title": "Sibling"},
                                         headers=self.auth())).raise_for_status().json()
            sent = (await client.post(path + "/messages", json={"prompt": "Private question", "mode": "direct"},
                                      headers=self.auth())).raise_for_status().json()
            run_suffix = "/runs/" + sent["id"]
            async with asyncio.timeout(5):
                (await client.get(path + run_suffix + "/stream", headers=self.auth())).raise_for_status()
            for base, role, expected in (
                (foreign_project, "operator", 404),
                (path.replace("/lab/", "/other/"), "operator", 404),
                ("/api/projects/lab/conversations/" + sibling["id"], "operator", 404),
                (path, "viewer", 403),
            ):
                for method, suffix in (("GET", ""), ("GET", "/events"), ("GET", "/stream"),
                                       ("POST", "/cancel"), ("POST", "/resume")):
                    with self.subTest(base=base, role=role, suffix=suffix):
                        response = await client.request(method, base + run_suffix + suffix, headers=self.auth(role))
                        self.assertEqual(response.status_code, expected, response.text)
            run = (await client.get(path + run_suffix, headers=self.auth())).raise_for_status().json()
            self.assertEqual((run["status"], run["dispatches"]), ("completed", 1))

    async def test_answer_events_are_visible_while_local_provider_is_still_generating(self):
        release = asyncio.Event()
        first = "שלום "
        last = "לכולם"

        class PausedReply(httpx.AsyncByteStream):
            async def __aiter__(self):
                for text in (first, last):
                    data = {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}
                    yield ("data: " + json.dumps(data) + "\n\n").encode()
                    if text == first:
                        await release.wait()
                yield b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'

        def answer(request):
            self.assertTrue(json.loads(request.content)["stream"])
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=PausedReply())

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                async def get(suffix):
                    response = await client.get(suffix, headers=self.auth())
                    response.raise_for_status()
                    return response.json()

                sent = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "כתוב ברכה קצרה", "mode": "direct"})
                sent.raise_for_status()
                run_path = path + "/runs/" + sent.json()["id"]
                try:
                    async with asyncio.timeout(5):
                        while True:
                            events = await get(run_path + "/events")
                            delta = next((event for event in events if event["kind"] == "answer_delta"), None)
                            if delta:
                                break
                            await asyncio.sleep(0.01)
                    self.assertEqual(delta["detail"]["text"], first)
                    self.assertEqual((await get(run_path))["status"], "running")
                    self.assertEqual([item["role"] for item in (await get(path))["messages"]], ["user"])
                finally:
                    release.set()
                replay = await client.get(run_path + f"/stream?after={delta['id']}", headers=self.auth())
                replay.raise_for_status()
                events = [json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")]
                self.assertEqual("".join(event["detail"]["text"] for event in events if event["kind"] == "answer_delta"), last)
                messages = (await get(path))["messages"]
                self.assertEqual([(m["role"], m["content"]) for m in messages[1:]], [("assistant", first + last)])

    async def test_chat_run_deadline_remains_resumable_when_local_provider_stalls(self):
        self.env.update(MODEL_PROVIDER="local", TASK_TIMEOUT_SECONDS=".2", MODEL_TIMEOUT_SECONDS="2")
        calls = 0
        first_dispatch = True

        class Reply(httpx.AsyncByteStream):
            async def __aiter__(self):
                part = {"choices": [{"index": 0, "delta": {"content": "שלום"}, "finish_reason": None}]}
                yield ("data: " + json.dumps(part) + "\n\n").encode()
                if first_dispatch:
                    await asyncio.Event().wait()
                yield b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'

        def answer(request):
            nonlocal calls
            calls += 1
            self.assertTrue(json.loads(request.content)["stream"])
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Reply())

        def budget_with_setup_delay(*args, **kwargs):
            budget = DurableBudget(*args, **kwargs)
            # A scheduler pause between starting the model budget and entering the run timeout
            # exposes the competing timers without relying on sub-millisecond scheduling.
            time.sleep(.05)
            return budget

        gateway = Gateway.from_env(self.env, transport=httpx.MockTransport(answer))
        with (patch("backend.app.Gateway.from_env", return_value=gateway),
              patch("backend.conversation_runs.DurableBudget", side_effect=budget_with_setup_delay)):
            async with self.server() as client:
                path = await self.new_conversation(client)
                headers = self.auth()
                sent = await client.post(path + "/messages", headers=headers,
                                         json={"prompt": "כתוב ברכה קצרה", "mode": "auto", "strength": "medium"})
                self.assertEqual(sent.status_code, 202, sent.text)
                run_id = sent.json()["id"]
                run_path = path + "/runs/" + run_id
                async with asyncio.timeout(4):
                    stream = (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                self.assertIn('"kind":"answer_delta"', stream.text)
                failed = (await client.get(run_path, headers=headers)).raise_for_status().json()
                self.assertEqual((failed["status"], failed["error"]["code"], failed["resumable"]),
                                 ("failed", "deadline", True))
                self.assertEqual(failed["partial_answer"], "שלום")
                self.assertEqual((calls, failed["dispatches"], failed["usage"]["uncertain_calls"]), (1, 1, 1))
                self.assertEqual(failed["usage"]["reserved_tokens"], 0)

                first_dispatch = False
                resumed = await client.post(run_path + "/resume", headers=headers)
                self.assertEqual(resumed.status_code, 202, resumed.text)
                self.assertEqual(resumed.json()["id"], run_id)
                async with asyncio.timeout(4):
                    (await client.get(run_path + "/stream", headers=headers)).raise_for_status()
                run = (await client.get(run_path, headers=headers)).raise_for_status().json()
                self.assertEqual((run["status"], run["dispatches"], calls), ("completed", 2, 2))
                self.assertEqual((await client.post(run_path + "/resume", headers=headers)).status_code, 409)
                messages = (await client.get(path, headers=headers)).raise_for_status().json()["messages"]
                self.assertEqual([(item["role"], item["content"]) for item in messages],
                                 [("user", "כתוב ברכה קצרה"), ("assistant", "שלום")])

    async def test_strength_persists_through_restart_and_bounds_dispatched_team(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            profile = (await client.get("/api/session", headers=self.auth())).json()["execution_strength"]
            self.assertEqual(profile, {"default": "medium", "caps": {"instant": 1, "weak": 1, "medium": 2, "deep": 3, "strong": 4}})
            goal = "Tasks:\n- Review the code\n- Analyze the dataset\n- Inspect server deployment\n- Audit privacy"
            denied = await client.post(path + "/messages", headers=self.auth(), json={"prompt": goal, "strength": "extreme"})
            self.assertEqual(denied.status_code, 422)
            for strength, count in profile["caps"].items():
                job = await client.post(path + "/messages", headers=self.auth(), json={"prompt": goal, "strength": strength})
                self.assertEqual(job.status_code, 202, job.text)
                run_path = path + "/runs/" + job.json()["id"]
                await client.get(run_path + "/stream", headers=self.auth())
                run = (await client.get(run_path, headers=self.auth())).json()
                self.assertEqual((run["status"], run["strength"]), ("completed", strength), run.get("error"))
                workers = [node for node in run["plan"]["nodes"] if node["agent"] != "manager"]
                self.assertEqual(len(workers), 0 if strength == "instant" else count)
                self.assertTrue(all(run["steps"][node["id"]]["checkpoint"] for node in workers))
        async with self.server() as client:
            history = (await client.get(path, headers=self.auth())).json()
            self.assertEqual([row["strength"] for row in history["runs"]], ["instant", "weak", "medium", "deep", "strong"])

    async def test_excerpt_replies_reach_the_model_in_pairs_and_survive_restart(self):
        quote = "Check the latest weather online.\n".ljust(4000, "א")
        pairs = [{"quote": quote, "comment": "  Explain the phrase.  "},
                 {"quote": "A second line.\nAnother.", "comment": "Give a contrasting example."}]
        submitted = [
            {"prompt": "", "replies": pairs},
            {"prompt": "Compare the excerpts.", "replies": [pairs[0], dict(pairs[1], comment="")]},
        ]
        requests = []

        def answer(request):
            wire = json.loads(request.content)["messages"]
            self.assertIn("Address all comments", wire[0]["content"])
            requests.append(json.loads(wire[-1]["content"]))
            return httpx.Response(200, json={"choices": [{"message": {"content": "A fixture explanation."}}],
                                             "usage": {"prompt_tokens": 10, "completion_tokens": 4}})

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=httpx.MockTransport(answer))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with self.server() as client:
                path = await self.new_conversation(client)
                for body, expected_mode in zip(submitted, ("direct", "specialist"), strict=True):
                    sent = await client.post(path + "/messages", headers=self.auth(), json=body)
                    self.assertEqual(sent.status_code, 202, sent.text)
                    run_path = path + "/runs/" + sent.json()["id"]
                    await client.get(run_path + "/stream", headers=self.auth())
                    run = (await client.get(run_path, headers=self.auth())).json()
                    self.assertEqual((run["status"], run["plan"]["mode"]), ("completed", expected_mode), run)
        self.assertEqual([request["replies"] for request in requests], [body["replies"] for body in submitted])
        self.assertEqual(requests[-1]["task"], submitted[-1]["prompt"])
        async with self.server() as client:
            messages = (await client.get(path, headers=self.auth())).json()["messages"]
            self.assertEqual([{"prompt": user["content"], "replies": user["replies"]} for user in messages[::2]],
                             submitted)
            self.assertTrue(all("replies" not in assistant for assistant in messages[1::2]))

    async def test_excerpt_limits_and_comments_are_validated_before_appending_a_turn(self):
        valid = {"quote": "fragment", "comment": "comment"}
        invalid = [
            ("", []), ("", [dict(valid, comment="  ")]), ("", [valid, dict(valid, comment="")]),
            ("general", [dict(valid, quote=" ")]), ("general", [dict(valid, quote="x" * 4001)]),
            ("general", [dict(valid, comment="א" * 4001)]), ("general", [valid] * 9),
            ("general", [{"quote": "x"*4000, "comment": "y"*4000}] * 2 + [valid]),
        ]
        async with self.server() as client:
            path = await self.new_conversation(client)
            for prompt, replies in invalid:
                response = await client.post(path + "/messages", headers=self.auth(),
                                             json={"prompt": prompt, "replies": replies})
                self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual((await client.get(path, headers=self.auth())).json()["messages"], [])
            boundary = [{"quote": "x"*1000, "comment": "y"*1000}] * 8
            response = await client.post(path + "/messages", headers=self.auth(),
                                         json={"prompt": "  ", "replies": boundary})
            self.assertEqual(response.status_code, 202, response.text)
            user = (await client.get(path, headers=self.auth())).json()["messages"][0]
            self.assertEqual((user["content"], user["replies"]), ("", boundary))

    async def test_legacy_and_conversation_routes_share_admission_and_readiness(self):
        self.env.update(TASK_ACTIVE="1", TASK_QUEUED="0", MODEL_MOCK_DELAY_MS="1500")
        async with self.server() as client:
            path = await self.new_conversation(client)
            legacy = await client.post("/api/tasks", headers=self.auth(), json={"prompt": "Legacy task"})
            self.assertEqual(legacy.status_code, 202)
            message = {"prompt": "A private conversational task", "mode": "direct"}
            rejected = await client.post(path + "/messages", headers=self.auth(), json=message)
            self.assertEqual(rejected.status_code, 429)
            self.assertEqual((await client.get(path, headers=self.auth())).json()["messages"], [])
            self.assertEqual((await client.post(f"/api/tasks/{legacy.json()['id']}/cancel", headers=self.auth())).status_code, 200)
            admitted = await client.post(path + "/messages", headers=self.auth(), json=message)
            self.assertEqual(admitted.status_code, 202, admitted.text)
            blocked = await client.post("/api/tasks", headers=self.auth(), json={"prompt": "Wait for conversation"})
            self.assertEqual(blocked.status_code, 429)
            readiness = (await client.get("/api/readiness", headers=self.auth())).json()["scheduler"]
            self.assertEqual(readiness["running"] + readiness["queued"], 1)
            run_path = path + "/runs/" + admitted.json()["id"]
            cancelled = await client.post(run_path + "/cancel", headers=self.auth())
            self.assertEqual(cancelled.status_code, 200)
            self.assertEqual((await client.get(run_path, headers=self.auth())).json()["status"], "cancelled")

    async def test_chat_default_builds_an_ordered_plan_and_honors_a_direct_override(self):
        async with self.server() as client:
            path = await self.new_conversation(client)
            english = "Review the code,\nthen test the proposed fix."
            hebrew = "סקור את הקוד ואז בדוק את התיקון."
            for message, expected in [({"prompt": english}, "workflow"), ({"prompt": hebrew}, "workflow"),
                                      ({"prompt": hebrew, "mode": "direct"}, "direct")]:
                with self.subTest(message=message):
                    sent = await client.post(path + "/messages", headers=self.auth(), json=message)
                    self.assertEqual(sent.status_code, 202, sent.text)
                    run_path = path + "/runs/" + sent.json()["id"]
                    async with asyncio.timeout(5):
                        stream = await client.get(run_path + "/stream", headers=self.auth())
                    self.assertEqual(stream.status_code, 200)
                    run = (await client.get(run_path, headers=self.auth())).json()
                    self.assertEqual(run["status"], "completed", run)
                    self.assertTrue(run["result"]["simulated"])
                    self.assertEqual(run["plan"]["mode"], expected)
                    nodes = run["plan"]["nodes"]
                    if expected == "workflow":
                        self.assertEqual([node["agent"] for node in nodes[:-1]], ["software_engineer", "quality_assurance"])
                        self.assertEqual(nodes[1]["dependencies"], [nodes[0]["id"]])
                        self.assertEqual(nodes[-1]["dependencies"], [step["id"] for step in nodes[:-1]])
                    else:
                        self.assertEqual([step["agent"] for step in nodes], ["manager"])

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

    async def test_compose_components_are_opt_in_and_authenticated(self):
        self.env["RELAY_COMPOSE"] = "1"
        async with self.server() as client:
            path = "/api/readiness"
            query = path + "?components=true"
            self.assertEqual((await client.get(query)).status_code, 401)
            viewer = self.auth("viewer")
            self.assertNotIn("compose", (await client.get(path, headers=viewer)).json())
            response = await client.get(query, headers=viewer)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["compose"], {
                "model": {"status": "simulated"}, "isolated_execution": "not_started",
                "learning": "not_started", "shared": "not_configured",
            })

    async def test_compose_local_profile_rejects_inherited_mock_fallback(self):
        self.env.update(RELAY_COMPOSE="1", RELAY_COMPOSE_LOCAL_ONLY="1",
                        MODEL_PROVIDER="local", MODEL_FALLBACK="mock")
        with self.assertRaisesRegex(ValueError, "local-only model routing"):
            create_app(self.env)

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
