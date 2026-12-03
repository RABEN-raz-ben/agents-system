"""Exercise the artifact evaluator without executing model-submitted source."""

from collections import defaultdict, deque
import json
import os
from pathlib import Path
import sqlite3
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import httpx

from execution.sandbox import ContainerSandbox, SandboxError, SandboxResult
from lab.dynamic.adapters import LocalSolver, public_prompt
from lab.dynamic.artifact_cases import FAMILIES
from lab.dynamic.artifacts.db_probe import inspect_database
from lab.dynamic.artifacts.verify import _read_reply, _seed_db, verify_artifact
from lab.dynamic.cohort import canonical
from lab.dynamic.contract import AdapterUnavailable, Case, PublicTask
from lab.dynamic.runner import Limits
from models import RunBudget


def specimen(number, difficulty="easy", language="en", seed=891):
    family = FAMILIES[number - 11]
    draft = family.build(random.Random(seed), difficulty, language)
    public = PublicTask("artifact-fixture", draft.prompt, draft.inputs, language, "artifact")
    return Case(public, family, difficulty, draft.expected, draft.rubric)


class SandboxFixture:
    """Reports observations from generated scenarios without running submitted code."""

    def __init__(self, case, response, builder=None):
        self.observations = defaultdict(deque)
        for trial in case.expected["trials"]:
            for probe in (trial, *(trial["steps"] or [])):
                self.observations[canonical(probe["stimulus"])].append(probe)
        self.response = response
        self.builder = builder
        self.calls = []
        self.database_calls = []
        self.http_calls = []

    def run(self, files, args, *, artifacts, timeout, cancel):
        if args == ("python", "_relay_db_probe.py"):
            self.database_calls.append(set(files))
            with TemporaryDirectory() as directory:
                path = Path(directory) / "state.sqlite"
                path.write_bytes(files["state.sqlite"])
                report = inspect_database(path, json.loads(files["selectors.json"]))
            return SandboxResult(0, canonical(report), "", {}, 1)
        scenario = files["task-input.json"].decode()
        probe = self.observations[scenario].popleft()
        self.calls.append((files, args, timeout))
        returned_artifacts = self.builder(probe) if self.builder else {}
        return SandboxResult(0, self.response(probe), "", returned_artifacts, 1)

    def run_dynamic_http_probe(self, files, fixture, *, timeout, cancel):
        self.http_calls.append((set(files), fixture))
        probe = self.observations[canonical(fixture)].popleft()
        trace = self.builder(probe) if self.builder else b"[]"
        return SandboxResult(0, self.response(probe), "", {"requests.json": trace}, 1)


def submission(*names):
    return json.dumps({"files": {name: "# qualified fixture\n" for name in names}})


def receipt_db(probe):
    schema = {name: {"columns": [[column, "TEXT" if column not in {"id", "quantity"} else
                                  "INTEGER" if type(table["rows"][0][position]) is int else "TEXT"]
                                 for position, column in enumerate(table["columns"])],
                     "rows": table["rows"]}
              for name, table in probe["tables"].items()}
    return {"state.sqlite": _seed_db(schema)}


class ArtifactOutputContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_paths_use_the_local_gateway_json_format(self):
        case = specimen(12)
        path, = case.public.inputs["editable_files"]
        prompts = []

        def request_model(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertNotIn("authorization", request.headers)
            body = json.loads(request.content)
            self.assertEqual(body.get("response_format"), {"type": "json_object"})
            prompts.append(body["messages"][-1]["content"])
            return httpx.Response(200, json={
                "model": "fixture:1b",
                "choices": [{"message": {"content": submission(path)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 20},
            })

        solver = LocalSolver("fixture:1b", "http://127.0.0.1:11434/v1", "model", Limits())
        solver.gateway._transport = httpx.MockTransport(request_model)
        answer = await solver(case.public, RunBudget(max_tokens=6000))
        specification = prompts[0].rsplit("\n\n", 1)[-1]
        self.assertIn(canonical({"files": {path: "<complete source>"}}), specification)
        self.assertNotIn("solution.py", specification)
        self.assertEqual(answer.text, submission(path))

    def test_new_bilingual_app_names_both_required_entry_points(self):
        for language in ("en", "he"):
            with self.subTest(language=language):
                case = specimen(11, language=language)
                self.assertIn(canonical({"files": {"app.py": "<complete source>", "solution.py": "<complete source>"}}),
                              public_prompt(case.public))


class DynamicArtifactTests(unittest.TestCase):
    def test_catalog_bilingual_difficulty_and_determinism(self):
        for family in FAMILIES:
            for difficulty in ("easy", "medium", "hard"):
                with self.subTest(family=family.number, difficulty=difficulty):
                    english = specimen(family.number, difficulty, "en")
                    self.assertEqual(english, specimen(family.number, difficulty, "en"))
                    hebrew = specimen(family.number, difficulty, "he")
                    self.assertNotEqual(english.public.prompt, hebrew.public.prompt)
                    self.assertEqual(english.expected, hebrew.expected)
                    self.assertNotEqual(english.expected, specimen(family.number, difficulty, seed=292).expected)
                    trial = english.expected["trials"][0]
                    self.assertNotIn("trials", english.public.inputs)
                    self.assertNotIn("observed", english.public.inputs)
                    self.assertNotIn(canonical(trial["stimulus"]), canonical(english.public.inputs))

    def test_pinned_starter_and_isolated_stimuli(self):
        case = specimen(12, "medium")
        path, = case.public.inputs["editable_files"]
        fixture = SandboxFixture(case, lambda probe: canonical(probe["observed"]))
        self.assertEqual(verify_artifact(case, submission(path), fixture), {"behavior": True})
        self.assertEqual(len(fixture.calls), 2)
        for staged, command, timeout in fixture.calls:
            self.assertEqual(command, ("python", "solution.py"))
            self.assertLessEqual(timeout, 25)
            self.assertEqual(staged["solution.py"], case.public.inputs["starter_files"]["solution.py"].encode())
            source = staged["task-input.json"].decode()
            self.assertNotIn("observed", source)
            self.assertNotIn("values", source)
        before = len(fixture.calls)
        for answer in (submission("../solution.py"), submission(path, "solution.py"), '{"files":{},"files":{}}'):
            self.assertEqual(verify_artifact(case, answer, fixture), {"behavior": False})
        self.assertEqual(len(fixture.calls), before)

    def test_reject_success_claims_extra_contradiction_and_missing_files(self):
        case = specimen(17, "medium")
        fixture = SandboxFixture(case, lambda probe: canonical({**probe["observed"], "status": "all passed"}))
        self.assertEqual(verify_artifact(case, submission("solution.py"), fixture), {"behavior": False, "artifact": False})
        fixture = SandboxFixture(case, lambda probe: canonical(probe["observed"]),
                                lambda _: {"report.csv": b"label,amount\nwrong,999\n"})
        self.assertEqual(verify_artifact(case, submission("solution.py"), fixture), {"behavior": True, "artifact": False})
        self.assertIsNone(_read_reply('{"count":1e1000}'))
        self.assertIsNone(_read_reply('{"count":1, "count":2}'))

    def test_restart_carries_only_committed_database_into_fresh_job(self):
        case = specimen(19, "hard")
        fixture = SandboxFixture(case, lambda probe: canonical(probe["observed"]), receipt_db)
        checks = verify_artifact(case, submission("solution.py"), fixture, timeout=40)
        self.assertEqual(checks, {"behavior": True, "persistence": True, "restart": True})
        self.assertEqual(len(fixture.calls), 6)
        self.assertNotIn("state.sqlite", fixture.calls[0][0])
        self.assertIn("state.sqlite", fixture.calls[1][0])
        self.assertEqual(fixture.database_calls, [{"_relay_db_probe.py", "state.sqlite", "selectors.json"}] * 6)
        # Later behavior is graded even when the first submission claimed success.
        broken = SandboxFixture(case, lambda probe: '{"new":[]}' if not probe["steps"] else canonical(probe["observed"]),
                                receipt_db)
        self.assertFalse(verify_artifact(case, submission("solution.py"), broken)["restart"])

    def test_api_trace_is_required_and_expected_results_never_enter_fixtures(self):
        case = specimen(16, "hard")
        fixture = SandboxFixture(case, lambda probe: canonical(probe["observed"]["result"]))
        self.assertEqual(verify_artifact(case, submission("client.py"), fixture),
                         {"behavior": True, "transport": False})
        self.assertEqual(len(fixture.http_calls), 2)
        for files, raw in fixture.http_calls:
            self.assertEqual(files, {"client.py"})
            self.assertEqual(set(raw), {"fixture", "token"})
            self.assertTrue(raw["token"].startswith("synthetic-"))

    def test_sqlite_checks_real_columns_and_bounds_observations(self):
        blob = _seed_db({"tickets": {"columns": [["id", "INTEGER"]], "rows": [[1], [2]]}})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite"
            path.write_bytes(blob)
            self.assertEqual(inspect_database(path, {"tickets": {"columns": ["id"], "limit": 1, "foreign_key": False}}),
                             {"tickets": {"rows": [[1]]}})
            with self.assertRaisesRegex(ValueError, "column is missing"):
                inspect_database(path, {"tickets": {"columns": ["wrong"], "limit": 2, "foreign_key": False}})
            path.write_bytes(b"SQLite format 3\0" + b"!" * 128)
            with self.assertRaises(sqlite3.Error):
                inspect_database(path, {"tickets": {"columns": ["id"], "limit": 1, "foreign_key": False}})

    def test_missing_runtime_is_distinct_from_candidate_timeout(self):
        case = specimen(12)
        path, = case.public.inputs["editable_files"]

        class Broken:
            def __init__(self, code):
                self.code = code

            def run(self, *_args, **_kwargs):
                raise SandboxError(self.code, "private diagnostic")

        with self.assertRaisesRegex(AdapterUnavailable, "artifact_sandbox_unavailable"):
            verify_artifact(case, submission(path), Broken("sandbox_unavailable"))
        with self.assertRaises(TimeoutError):
            verify_artifact(case, submission(path), Broken("sandbox_timeout"))

    def test_http_broker_stages_fixture_via_private_stdin(self):
        sandbox = object.__new__(ContainerSandbox)
        sandbox.profile = "web"
        sandbox._run = Mock()
        fixture = {"token": "synthetic-1234", "fixture": {"/start": [{"body": {"secret_value": "fixture-only"}, "status": 200}]}}
        sandbox.run_dynamic_http_probe({"client.py": b"# disposable"}, fixture)
        files, marker, command = sandbox._run.call_args.args
        self.assertEqual(set(files), {"client.py"})
        self.assertEqual(marker, ("dynamic-http",))
        self.assertNotIn("fixture-only", "".join(command))
        self.assertEqual(json.loads(sandbox._run.call_args.kwargs["http_fixture"]), fixture)
        sandbox._cli = Mock(return_value=(0, b"", b""))
        sandbox._launch_http_fixture({}, "disposable", 20, None, b"fixture-only")
        seed, start, ready = sandbox._cli.call_args_list
        self.assertIn("-i", seed.args[1])
        self.assertEqual(seed.kwargs["data"], b"fixture-only")
        self.assertNotIn("fixture-only", " ".join(seed.args[1]))
        self.assertIn("--detach", start.args[1])
        self.assertNotIn("--user", ready.args[1])
        client_args = sandbox._exec_args("disposable", command, backend=True)
        self.assertEqual(client_args[1:3], ("--user", "65533:65533"))

    @unittest.skipUnless(os.environ.get("RELAY_DYNAMIC_TEST_IMAGE"), "preinstalled enforcing OCI image required")
    def test_real_loopback_observer_and_candidate_uid(self):
        case = specimen(16, "easy")
        sandbox = ContainerSandbox(image=os.environ["RELAY_DYNAMIC_TEST_IMAGE"],
                                   socket_path=os.environ.get("RELAY_TEST_DOCKER_SOCKET"), profile="python")
        sandbox.check_available()
        supplied = """import json
import os
import sys
from urllib.request import Request, urlopen

assert os.getuid() == 65533
assert not os.access("/tmp/relay-controller/dynamic-http", os.R_OK | os.X_OK)
assert not os.access("/workspace", os.W_OK)
base, token = sys.argv[1:]
path = "/start"
items = []
while path:
    req = Request(base + path, headers={"Authorization": "Bearer " + token})
    with urlopen(req, timeout=1) as response:
        page = json.load(response)
    items.extend(page["items"])
    path = page["next"]
print(json.dumps({"items": items}))
"""
        self.assertEqual(verify_artifact(case, json.dumps({"files": {"client.py": supplied}}), sandbox, timeout=90),
                         {"behavior": True, "transport": True})

    @unittest.skipUnless(os.environ.get("RELAY_DYNAMIC_TEST_IMAGE"), "preinstalled enforcing OCI image required")
    def test_real_app_browser_and_persistence(self):
        case = specimen(11, "easy")
        sandbox = ContainerSandbox(image=os.environ["RELAY_DYNAMIC_TEST_IMAGE"],
                                   socket_path=os.environ.get("RELAY_TEST_DOCKER_SOCKET"), profile="web")
        sandbox.check_available()
        solution = """import json
from pathlib import Path
import sqlite3

with sqlite3.connect("state.sqlite") as database:
    database.execute("CREATE TABLE balances(item TEXT PRIMARY KEY, quantity INTEGER)")
    for kind, item, quantity in json.loads(Path("task-input.json").read_text())["operations"]:
        if quantity > 0:
            database.execute("INSERT INTO balances VALUES (?,?) ON CONFLICT(item) "
                             "DO UPDATE SET quantity = quantity + excluded.quantity", (item, quantity))
    print(json.dumps({"balances": dict(database.execute("SELECT item, quantity FROM balances"))}))
"""
        app = """from http.server import HTTPServer, BaseHTTPRequestHandler
import os
import sqlite3

with sqlite3.connect("browser.sqlite") as database:
    database.execute("CREATE TABLE quantity(value INTEGER)")
    database.execute("INSERT INTO quantity VALUES (0)")

class Handler(BaseHTTPRequestHandler):
    def reply(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        with sqlite3.connect("browser.sqlite") as database:
            count, = database.execute("SELECT value FROM quantity").fetchone()
        self.reply(f'<input id="quantity"><button id="apply">Save</button>'
                   f'<p id="result">TOTAL={count}</p>'
                   '<script>document.querySelector("#apply").onclick = async () => {'
                   'const input = document.querySelector("#quantity");'
                   'const r = await fetch("/", {method: "POST", body: input.value});'
                   'document.querySelector("#result").textContent = await r.text();'
                   '};</script>')

    def do_POST(self):
        value = int(self.rfile.read(int(self.headers["Content-Length"])))
        with sqlite3.connect("browser.sqlite") as database:
            database.execute("UPDATE quantity SET value = value + ?", (value,))
            count, = database.execute("SELECT value FROM quantity").fetchone()
        self.reply(f"TOTAL={count}")

HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Handler).serve_forever()
"""
        payload = {"files": {"solution.py": solution, "app.py": app}}
        self.assertEqual(verify_artifact(case, json.dumps(payload), sandbox, timeout=90),
                         {"behavior": True, "persistence": True, "browser": True})

    @unittest.skipUnless(os.environ.get("RELAY_DYNAMIC_TEST_IMAGE"), "preinstalled enforcing OCI image required")
    def test_real_isolated_repair_rejects_unfixed_starter(self):
        case = specimen(12, "medium")
        path, = case.public.inputs["editable_files"]
        sandbox = ContainerSandbox(image=os.environ["RELAY_DYNAMIC_TEST_IMAGE"],
                                   socket_path=os.environ.get("RELAY_TEST_DOCKER_SOCKET"), profile="python")
        sandbox.check_available()
        repaired = "def quote(start, end):\n    return (end - start) % 1440\n"
        answer = json.dumps({"files": {path: repaired}})
        self.assertEqual(verify_artifact(case, answer, sandbox, timeout=90), {"behavior": True})
        baseline = json.dumps({"files": {path: case.public.inputs["starter_files"][path]}})
        self.assertEqual(verify_artifact(case, baseline, sandbox, timeout=90), {"behavior": False})
