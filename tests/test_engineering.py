"""Phase 2 offline infrastructure checks. Real inference is exercised by scripts.accept_engineering."""

from contextlib import asynccontextmanager, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import sqlite3
import unittest

import httpx

from agents import AgentRegistry
from backend.app import create_app
from execution.broker import Broker
from execution.dependencies import ApprovedDependencies
from execution.protocol import ExecutionError, digest, fingerprint
from memory.store import CONVERSATION_SCHEMA, SCHEMA, SCHEMA_VERSION, Store
from models import RunBudget
from orchestration.engineering import EngineeringRun


BROWSER = {"server": "static", "entry": ".", "actions": [
    {"type": "expect_text", "selector": "h1", "text": "Verified"},
]}
HTML = {"path": "index.html", "content": "<h1>Verified</h1>", "expected_sha256": None}


class BrokerTests(unittest.TestCase):
    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.browser_passes = True
        self.calls = []
        self.delivery = SimpleNamespace(publish=self.publish)
        sandbox = SimpleNamespace(run=self.command)
        self.broker = Broker(self.root, sandbox, self.delivery, browser=self.browser)

    def command(self, snapshot, argv, **kwargs):
        self.calls.append(argv)
        return SimpleNamespace(exit_code=0, stdout="", stderr="", duration_ms=1,
                               artifacts={name: snapshot[name.removeprefix("dist/")] for name in kwargs["artifacts"]})

    def browser(self, sandbox, snapshot, browser, **kwargs):
        self.calls.append(tuple(snapshot))
        return {"passed": self.browser_passes, "viewports": [], "error": None}, None

    def publish(self, project, files, *, entry="index.html", screenshot=None):
        return {"artifact_id": "synthetic", "files": len(files)}

    def test_verified_ticket_is_bound_to_project_and_candidate_never_edits_source(self):
        base = self.broker.dispatch("one", "engineering.inspect", {})["base"]
        args = {"base": base, "edits": [HTML], "browser": BROWSER}
        self.browser_passes = False
        failed = self.broker.dispatch("one", "engineering.verify", args)
        self.assertFalse(failed["ok"])
        self.assertNotIn("ticket", failed)
        self.browser_passes = True
        verified = self.broker.dispatch("one", "engineering.verify", args)
        with self.assertRaises(ExecutionError) as context:
            self.broker.dispatch("two", "engineering.deliver", {"ticket": verified["ticket"]})
        self.assertEqual(context.exception.code, "review_expired")
        delivered = self.broker.dispatch("one", "engineering.deliver", {"ticket": verified["ticket"]})
        self.assertEqual(delivered["source_sha256"], fingerprint({"index.html": HTML["content"].encode()}))
        self.assertEqual(self.broker.dispatch("one", "engineering.inspect", {})["files"], [])
        self.broker.dispatch("one", "files.write", dict(HTML, content="User change"))
        with self.assertRaisesRegex(ExecutionError, "changed"):
            self.broker.dispatch("one", "engineering.verify", args)

    def test_nominal_build_returns_exact_dist_bytes_and_denies_overwrite(self):
        base = self.broker.dispatch("one", "engineering.inspect", {})["base"]
        files = [HTML, {"path": "package.json", "expected_sha256": None, "content": '{"scripts":{"build":"fixture"}}'}]
        args = {"base": base, "browser": dict(BROWSER, entry="dist"), "edits": files,
                "build_outputs": ["dist/index.html"]}
        result = self.broker.dispatch("one", "engineering.verify", args)
        self.assertEqual(result["commands"][0]["argv"], ["npm", "run", "build"])
        self.assertEqual(result["commands"][0]["outputs"]["dist/index.html"], digest(HTML["content"].encode()))
        self.assertIn("dist/index.html", self.calls[-1])
        with self.assertRaises(ExecutionError) as context:
            self.broker.dispatch("one", "engineering.verify", dict(args, build_outputs=["index.html"]))
        self.assertEqual(context.exception.code, "invalid_artifacts")
        for action, values in (("terminal.run", {"argv": ["browser", "{}"]}), ("network.proxy", {})):
            with self.assertRaises(ExecutionError) as context:
                self.broker.dispatch("one", action, values)
            self.assertEqual(context.exception.code, "capability_denied")

    def test_approved_download_denies_egress_before_dispatch_and_checks_digest(self):
        body = b"synthetic transport fixture"
        url = "https://files.pythonhosted.org/packages/aa/bb/cc/sample-1.0-py3-none-any.whl"
        seen = []

        def transport(request):
            seen.append(str(request.url))
            return httpx.Response(200, stream=httpx.ByteStream(body))

        cache = ApprovedDependencies(self.root / "cache", transport=httpx.MockTransport(transport))
        expected = digest(body)
        token = lambda path, sha: digest((path + "\n" + sha).encode())
        with self.assertRaises(ExecutionError):
            cache.fetch(url, expected, "unapproved")
        with self.assertRaises(ExecutionError):
            cache.fetch("https://localhost/cache/sample.whl", expected,
                        token("https://localhost/cache/sample.whl", expected))
        self.assertEqual(seen, [])
        with self.assertRaisesRegex(ExecutionError, "differ"):
            cache.fetch(url, "0" * 64, token(url, "0" * 64))
        self.assertFalse(cache.wheels())
        first = cache.fetch(url, expected, token(url, expected))
        repeat = cache.fetch(url, expected, token(url, expected))
        self.assertFalse(first["cached"])
        self.assertTrue(repeat["cached"])
        self.assertEqual(seen, [url, url])


class StrategyTests(unittest.IsolatedAsyncioTestCase):
    async def test_incomplete_manifest_is_corrected_before_any_build(self):
        calls = []
        paths = ("index.html", "styles.css", "app.js", "build.js", "package.json")
        edits = [{"path": path, "content": path} for path in paths]

        async def generate(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text=json.dumps({"edits": edits if len(calls) > 1 else edits[:1]}),
                                   provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a site", [], "engineering", RunBudget(), lambda *_: None)
        design = {"browser": dict(BROWSER, entry="dist"), "single_file": False,
                  "source_files": list(paths[:-1]), "build_outputs": ["dist/index.html"]}
        result = await adapter._implementation(plan.nodes[1], "Build a site", design,
                                               {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
        self.assertEqual([edit["path"] for edit in result], list(paths))
        self.assertEqual(json.loads(calls[0]["prompt"])["required_source_files"], sorted(paths))
        self.assertIn("app.js, build.js, package.json, styles.css", calls[1]["system"])

    async def test_small_new_project_can_generate_declared_files_separately(self):
        requests = []

        async def generate(**kwargs):
            request = json.loads(kwargs["prompt"])
            requests.append(request)
            target = request.get("target_file")
            source = {"index.html": "<h1>Verified</h1>", "styles.css": "body { color: black; }"}
            text = source[target] if target else '{"edits":[]}'
            return SimpleNamespace(text=text, provider="local", model="fixture", simulated=False, input_tokens=1,
                                   output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Build a site", [], "engineering", RunBudget(), lambda *_: None)
        design = {"browser": BROWSER, "single_file": False, "source_files": ["index.html", "styles.css"]}
        result = await adapter._implementation(plan.nodes[1], "Build a site", design,
                                               {"files": [], "wheels": []}, RunBudget(), lambda *_: None)
        self.assertEqual([edit["path"] for edit in result], ["index.html", "styles.css"])
        self.assertEqual([request.get("target_file") for request in requests],
                         [None, None, None, "index.html", "styles.css"])
        self.assertEqual(requests[-1]["siblings"], [{"path": "index.html", "content": "<h1>Verified</h1>\n"}])

    def test_explicit_browser_flow_is_preserved_when_proposal_omits_interactions(self):
        design = {"browser": BROWSER, "single_file": False, "build_outputs": []}
        goal = 'Fill #new with "proof", click #submit, and expect "proof" in #output. Then navigate to / and expect "proof" in #output.'
        plan = EngineeringRun._check_design(design, goal)
        self.assertEqual([item["type"] for item in plan["browser"]["actions"]],
                         ["fill", "click", "expect_text", "navigate", "expect_text"])
        self.assertEqual(plan["browser"]["actions"][0], {"type": "fill", "selector": "#new", "text": "proof"})

    async def test_single_file_sources_are_bound_to_the_declared_entry(self):
        async def generate(**kwargs):
            self.assertFalse(kwargs["json_object"])
            return SimpleNamespace(text="Source follows.\n```python\nprint('source')\n```\nEnd.", provider="local", model="fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        adapter = EngineeringRun(None, SimpleNamespace(generate=generate), AgentRegistry.load())
        plan = await adapter.prepare("Single-file server", [], "workflow", RunBudget(), lambda *_: None)
        code = await adapter._implementation(
            plan.nodes[1], "Single-file server", {"single_file": True, "browser": {"server": "python", "entry": "app.py"}},
            {"files": [{"path": "app.py", "sha256": "a" * 64, "bytes": 5}], "wheels": []},
            RunBudget(), lambda *_: None,
        )
        self.assertEqual(code, [{"path": "app.py", "content": "print('source')\n", "expected_sha256": "a" * 64}])

    async def test_debug_uses_observed_failure_and_keeps_frozen_browser_checks(self):
        messages = []
        calls = []
        material = {"base": "f" * 64, "files": [], "wheels": []}
        design = {"summary": "Fixture", "design": "Local HTML", "steps": ["Build", "Test"], "browser": BROWSER}
        proposal = {"path": "index.html", "content": HTML["content"]}
        broken = dict(proposal, path="./index.html", content="<h1>Wrong</h1>")
        replies = [design, {"edits": [dict(proposal, path="../index.html")]},
                   {"edits": [broken]}, {"edits": [broken]}, {"edits": [proposal]}]

        async def generate(**kwargs):
            self.assertFalse(kwargs["allow_external"])
            if not messages:
                from tools.engineering_skills import skill_pin, skill_instructions
                self.assertIn(skill_instructions(skill_pin("browser-qa")), kwargs["system"])
            messages.append(json.loads(kwargs["prompt"]))
            return SimpleNamespace(text=json.dumps(replies.pop(0)), provider="local", model="transport-fixture",
                                   simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)

        async def send(project, operation, arguments=None):
            args = arguments or {}
            if operation == "engineering.inspect":
                return material
            if operation == "engineering.verify":
                calls.append(args)
                if len(calls) == 1:
                    return {"ok": False, "commands": [], "browser": {"error": "browser_assertion_failed"}}
                return {"ok": True, "commands": [], "browser": {"passed": True}, "ticket": "fixture",
                        "source_sha256": "a" * 64}
            return {"source_sha256": "a" * 64}

        adapter = EngineeringRun(SimpleNamespace(call=send), SimpleNamespace(generate=generate), AgentRegistry.load())
        budget = RunBudget()
        emit = lambda *_: None
        plan = await adapter.prepare("Build a local app", [], "workflow", budget, emit)
        completed = {}
        for step in plan.nodes:
            completed[step.id] = await adapter.execute_step(
                step, plan=plan, goal="Build a local app", context=[], budget=budget, project="one",
                prior={key: completed[key] for key in step.dependencies}, run_id="fixture", emit=emit,
            )
        self.assertIn("browser_assertion_failed", messages[-1]["failure_evidence"])
        self.assertEqual(calls[0]["browser"], calls[1]["browser"])
        self.assertEqual(calls[0]["edits"][0]["path"], "index.html")
        self.assertEqual(completed["delivery"]["verification"]["status"], "passed")


class EngineeringApiTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def start(self, data_dir, broker=False):
        env = {"DATA_DIR": str(data_dir), "OPERATOR_TOKEN": "o" * 40, "ADMIN_TOKEN": "a" * 40,
               "VIEWER_TOKEN": "v" * 40}
        if broker:
            env["RELAY_EXECUTION_SOCKET"] = "/tmp/unused-fixture.sock"
        app = create_app(env)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tests") as client:
                yield app, client

    async def test_chat_website_followup_inherits_verified_edits_and_refuses_changed_base(self):
        from scripts.accept_repository_model import wait_finished

        with TemporaryDirectory() as tmp:
            async with self.start(Path(tmp) / "api", broker=True) as (app, client):
                client.headers.update({"Authorization": "Bearer " + "o" * 40})
                broker = app.state.execution_broker
                runtime = app.state.conversation_runs.engineering
                fixture = SimpleNamespace(_transport=object())
                files = []
                base = "a" * 64
                design = {"summary": "Contact form", "design": "Local form", "steps": ["Test the form"],
                          "browser": BROWSER, "source_files": ["index.html", "style.css"]}
                proposals = [design, {"edits": [{"path": "index.html", "content": "<form></form>"},
                                                {"path": "style.css", "content": "form{display:grid}"}]},
                             design, {"edits": [{"path": "index.html", "content": "<form><input></form>"}]}]
                async def generate(**args):
                    payload = json.loads(args["prompt"])
                    if len(proposals) <= 2:
                        self.assertIn("previous_delivery", payload)
                    return SimpleNamespace(text=json.dumps(proposals.pop(0)), provider="local", model="fixture",
                                           simulated=False, input_tokens=1, output_tokens=1, cost_usd=0, latency_ms=1)
                fixture.generate = generate

                async def invoke(project, operation, args=None):
                    self.assertEqual(project, "default")
                    if operation == "engineering.inspect":
                        return {"base": base, "wheels": [], "files": []}
                    if operation == "engineering.verify":
                        files.append({row["path"]: row["content"] for row in args["edits"]})
                        return {"ok": True, "commands": [], "browser": {"passed": True},
                                "ticket": "fixture", "source_sha256": fingerprint({
                                    p: v.encode() for p, v in files[-1].items()})}
                    self.assertEqual(operation, "engineering.deliver")
                    return {"source_sha256": fingerprint({p: v.encode() for p, v in files[-1].items()})}
                with patch.object(broker, "strategies", return_value=["engineering"]), patch.object(
                        broker, "call", invoke), patch.object(runtime, "gateway", fixture):
                    path = "/api/projects/default/conversations"
                    chat = (await client.post(path, json={"title": "Contact"})).raise_for_status().json()
                    path += "/" + chat["id"]
                    async def message(prompt, mode):
                        job = (await client.post(path + "/messages", json={
                            "mode": mode, "prompt": prompt})).raise_for_status().json()
                        return await wait_finished(client, path + "/runs/" + job["id"], timeout=10)
                    original = await message("Build a contact website", "engineering")
                    self.assertEqual(original["status"], "completed", original["error"])
                    fixture._transport = None  # The prior candidate still has fixture provenance.
                    changed = await message("Add an email field", "auto")
                    self.assertEqual(changed["status"], "completed", changed["error"])
                    self.assertTrue(changed["result"]["simulated"])
                    self.assertEqual(files[1]["style.css"], files[0]["style.css"])
                    self.assertNotEqual(files[1]["index.html"], files[0]["index.html"])
                    self.assertEqual(changed["steps"]["design"]["checkpoint"]["continuation"]["run_id"], original["id"])
                    base = "b" * 64
                    stale = await message("Add another contact field", "auto")
                    self.assertEqual((stale["status"], stale["error"]["code"]), ("failed", "conflict"))
                    self.assertFalse(proposals)

    async def test_chat_prepares_only_operator_selected_git_files(self):
        from execution.workspace import ProjectWorkspace
        from scripts.accept_repository_model import wait_finished

        headers = {"Authorization": "Bearer " + "o" * 40}
        with TemporaryDirectory() as tmp:
            workspace = ProjectWorkspace(Path(tmp) / "project")
            write = lambda path, text: workspace.invoke("files.write", {
                "path": path, "content": text, "expected_sha256": None})
            write("base.txt", "baseline")
            workspace.invoke("git.commit", {"message": "Base"})
            write("result.py", "print(42)")
            write("parallel.txt", "unrelated")
            async with self.start(Path(tmp) / "api", broker=True) as (app, client):
                calls = []
                async def invoke(project, operation, args):
                    self.assertEqual(project, "default")
                    calls.append(operation)
                    return workspace.invoke(operation, args)
                broker = app.state.execution_broker
                with patch.object(broker, "strategies", return_value=("repository",)), patch.object(broker, "call", invoke):
                    base = "/api/projects/default/conversations"
                    chat = (await client.post(base, headers=headers, json={"title": "Delivery"})).json()
                    path = base + "/" + chat["id"]
                    client.headers.update(headers)
                    request = {"mode": "engineering_consult", "engineering_skill": "git-delivery",
                               "prompt": "הכן את השינוי לעיון", "editable_paths": ["result.py"]}
                    run = (await client.post(path + "/messages", json=request)).raise_for_status().json()
                    record = await wait_finished(client, path + "/runs/" + run["id"], timeout=10)
                    self.assertEqual(record["status"], "completed", record["error"])
                    result = record["result"]["git_delivery"]
                    self.assertIn("+print(42)", result["changes"][0]["diff"])
                    self.assertEqual(result["review"]["paths"], ["result.py"])
                    self.assertEqual(calls, ["git.prepare"])
                    self.assertEqual((await client.post(path + "/messages", json=dict(
                        request, engineering_skill="auto"))).status_code, 422)
            self.assertIn("?? parallel.txt", workspace.invoke("git.status", {})["stdout"])

    async def test_optional_runtime_and_admin_exact_approval(self):
        author = {"Authorization": "Bearer " + "o" * 40}
        admin = {"Authorization": "Bearer " + "a" * 40}
        with TemporaryDirectory() as tmp:
            async with self.start(tmp) as (app, client):
                status = await client.post("/api/projects/default/engineering/actions", headers=author,
                                           json={"operation": "checkout.status"})
                self.assertEqual(status.json(), {"available": False, "checkout": None})
                chat = (await client.post("/api/projects/default/conversations", headers=author,
                                          json={"title": "Denied"})).json()
                path = f"/api/projects/default/conversations/{chat['id']}"
                denied = await client.post(path + "/messages", headers=author,
                                           json={"mode": "engineering", "prompt": "Build this"})
                self.assertEqual(denied.status_code, 503)
                self.assertEqual((await client.get(path, headers=author)).json()["messages"], [])
            async with self.start(tmp, broker=True) as (app, client):
                path = "/api/projects/default/engineering"
                action = {"operation": "git.commit", "arguments": {"message": "Reviewed change"}}
                issued = (await client.post(path + "/approval", headers=admin, json=action)).json()
                action["approval"] = issued["approval"]
                with patch.object(app.state.execution_broker, "call", return_value={"commit": "fixture"}) as call:
                    response = await client.post(path + "/actions", headers=author, json=action)
                    self.assertEqual(response.status_code, 403)
                    changed = dict(action, arguments={"message": "Different change"})
                    response = await client.post(path + "/actions", headers=admin, json=changed)
                    self.assertEqual(response.status_code, 403)
                    call.assert_not_called()
                    response = await client.post(path + "/actions", headers=admin, json=action)
                    self.assertEqual(response.status_code, 200)
                    call.assert_awaited_once_with("default", "git.commit", {"message": "Reviewed change"})

    async def test_pinned_checkout_admin_approval_crosses_real_unix_broker(self):
        import asyncio
        import shutil
        import subprocess
        from execution.broker import UnixBroker
        from execution.client import BrokerClient
        from execution.protocol import FRAME_LIMIT

        if not shutil.which("git"):
            self.skipTest("requires local Git")
        admin = {"Authorization": "Bearer " + "a" * 40}
        writer = {"Authorization": "Bearer " + "o" * 40}
        api = "/api/projects/default/engineering"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=fixture", "-c",
                    "user.email=fixture@localhost", *args], cwd=source, stderr=subprocess.DEVNULL).decode().strip()
            git("init", "--quiet")
            (source / "sample.py").write_text("def sample():\n    return 1\n")
            git("add", "sample.py")
            git("commit", "-qm", "fixture")
            commit = git("rev-parse", "HEAD")
            catalog = root / "catalog"
            mirror = catalog / "default/sample.git"
            mirror.parent.mkdir(parents=True)
            git("clone", "--bare", "--no-local", ".", str(mirror))
            endpoint = UnixBroker(Broker(root / "broker", None, None, repository_catalog=catalog))
            socket = root / "b.sock"
            server = await asyncio.start_unix_server(endpoint.handle, socket, limit=FRAME_LIMIT)
            async with server, self.start(root / "data", broker=True) as (app, client):
                app.state.execution_broker = BrokerClient(socket)
                status = {"operation": "checkout.status", "arguments": {}}
                self.assertEqual((await client.post(api + "/actions", headers=writer, json=status)).json(),
                                 {"available": True, "checkout": None})
                self.assertFalse((root / "broker/projects").exists())
                action = {"operation": "checkout.attach", "arguments": {"source": "sample", "commit": commit}}
                issued = await client.post(api + "/approval", headers=admin, json=action)
                self.assertEqual(issued.status_code, 200, issued.text)
                action["approval"] = issued.json()["approval"]
                denied = await client.post(api + "/actions", headers=writer, json=action)
                self.assertEqual(denied.status_code, 403)
                approved = await client.post(api + "/actions", headers=admin, json=action)
                self.assertEqual(approved.json()["commit"], commit)
                replay = await client.post(api + "/actions", headers=admin, json=action)
                self.assertEqual(replay.status_code, 403)
                lookup = {"operation": "checkout.list", "arguments": {"commit": commit}}
                listed = await client.post(api + "/actions", headers=writer, json=lookup)
                self.assertEqual(listed.json()["files"][0]["oid"], git("rev-parse", "HEAD:sample.py"))
                select = {"operation": "checkout.materialize", "arguments": {"commit": commit, "paths": ["sample.py"]}}
                issued = await client.post(api + "/approval", headers=admin, json=select)
                select["approval"] = issued.json()["approval"]
                active = await client.post(api + "/actions", headers=admin, json=select)
                self.assertEqual(active.json()["active_files"], 1)
                attached = (await client.post(api + "/actions", headers=writer, json=status)).json()
                self.assertTrue(attached["available"])
                self.assertEqual(attached["checkout"], {"source": "sample", "commit": commit, "files": 1,
                    "bytes": len("def sample():\n    return 1\n"), "excluded_entries": 0, "materialized": True})
                mirror.rename(mirror.with_name("removed.git"))
                self.assertEqual((await client.post(api + "/actions", headers=writer, json=status)).json(),
                                 {"available": False, "checkout": None})
            await endpoint.shutdown()

    def test_v2_conversation_rows_upgrade_without_reclassifying_legacy_work(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "v2.db"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA.read_text() + CONVERSATION_SCHEMA.read_text())
                db.execute("PRAGMA user_version=2")
                db.execute("INSERT INTO projects VALUES('default','Default','before','before')")
                db.execute("INSERT INTO conversations VALUES('chat','default','Existing','before','before')")
                db.execute("""INSERT INTO conversation_runs(id,conversation,mode,status,usage,max_tokens,
                    dispatches,created_at,updated_at) VALUES('legacy','chat','direct','completed','{}',24000,1,'before','before')""")
                db.execute("INSERT INTO conversation_messages(conversation,run_id,role,content,created_at) "
                           "VALUES('chat','legacy','user','Existing prompt','before')")
            os.chmod(path, 0o600)
            with closing(Store(path)) as store:
                legacy = store.conversations.run("default", "chat", "legacy")
                self.assertNotIn("strategy", legacy)
                self.assertEqual(store.conversations.conversation("default", "chat")["messages"][0]["content"], "Existing prompt")
                engineering = store.conversations.create_run("default", "chat", "Build", "workflow", 24000,
                                                             actor="operator", engineering=True)
                self.assertEqual(engineering["strategy"], "engineering")
                self.assertEqual(store._db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            with closing(Store(path)) as reopened:
                self.assertEqual(reopened.conversations.run("default", "chat", engineering["id"])["strategy"], "engineering")
