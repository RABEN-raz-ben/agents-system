"""Repository API/SQLite/Unix broker acceptance with simulated model and sandbox responses."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from execution.broker import Broker
from execution.sandbox import SandboxResult
from models.gateway import Gateway
from models.settings import Settings
from scripts import repository_regression
from scripts.accept_repository_model import (
    CHECK, FEATURE, FILES, REPAIR, SCOPE, CriterionFailed, action, grade, observed_original_failure,
    repository_api, seed, snapshot, submit, wait_finished,
)


def edit(path, search, replacement):
    return {"path": path, "search": search, "replacement": replacement}


LINE = edit("pricing.py", "unit_cents + quantity", "unit_cents * quantity")
INVOICE = edit("invoice.py", "line_cents(unit_cents, quantity) + quantity", "line_cents(unit_cents, quantity)")
DISCOUNT = edit("pricing.py", "return subtotal", "return subtotal * (100 - percent) // 100")
APPLY = edit("invoice.py", "return line_cents(unit_cents, quantity)", "return discounted_cents(line_cents(unit_cents, quantity), percent)")


class InvoiceSandbox:
    """Match known fixture snapshots and return simulated unittest counts. Executes no source."""

    def __init__(self):
        self.failures = []

    def run(self, files, argv, **kwargs):
        if argv != CHECK or files.get("test_invoice.py") != FILES["test_invoice.py"].encode():
            raise AssertionError("Unexpected command or changed fixture checks")
        has_line = b"unit_cents * quantity" in files["pricing.py"]
        has_surcharge = b"line_cents(unit_cents, quantity) + quantity" in files["invoice.py"]
        failed = int(not has_line) + int(not has_line or has_surcharge)
        self.failures.append(failed)
        verdict = f"FAILED (failures={failed})" if failed else "OK"
        summary = f"\n----------------------------------------------------------------------\nRan 2 tests in 0.001s\n\n{verdict}\n"
        return SandboxResult(int(bool(failed)), "", summary, {}, 1)


class InvoiceModel:
    """Codex-authored fixture replies to the real gateway's local chat transport."""

    def __init__(self):
        self.seen = []
        self.turns = {}
        self.hostile = False
        self.pause = None
        self.paused = asyncio.Event()
        self.resume = asyncio.Event()

    async def respond(self, request):
        if request.url.path != "/v1/chat/completions" or request.url.host != "127.0.0.1":
            raise AssertionError("Unexpected model transport route")
        envelope = json.loads(request.content)
        payload = json.loads(envelope["messages"][-1]["content"])
        stage = payload["stage"]
        task = payload["task"]
        self.seen.append((stage, task, payload))
        if stage == "plan":
            reply = {"plan": ["Inspect invoice logic", "Check totals", "Change both modules", "Verify the candidate"]}
        elif stage == "review":
            reply = {"accept": True, "reason": "The fixture tests passed and both modules implement the request."}
        else:
            index = self.turns.get(task, 0)
            if self.pause == index:
                self.paused.set()
                await self.resume.wait()
            self.turns[task] = index + 1
            if self.hostile:
                choices = [{"action": "read", "path": "invoice.py"}, {"action": "publish"}]
            elif task == FEATURE:
                choices = [{"action": "read", "path": "invoice.py"}, {"action": "read", "path": "pricing.py"},
                           {"action": "patch", "edits": [DISCOUNT, APPLY]}]
            else:
                choices = [{"action": "read", "path": "invoice.py"}, {"action": "read", "path": "pricing.py"},
                           {"action": "verify"},
                           {"action": "patch", "edits": [LINE]}, {"action": "patch", "edits": [INVOICE]}]
            reply = choices[min(index, len(choices) - 1)]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}],
                                         "usage": {"prompt_tokens": 64, "completion_tokens": 45}})


class IndependentInvoiceGradeTests(unittest.TestCase):
    def rows(self, *, feature):
        subtotals = [692, 0, 1226, 1393, 219, 801, 535, 9]
        totals = [692, 0, 1226, 1393, 192, 0, 529, 4] if feature else subtotals
        return [[subtotal, total, total] for subtotal, total in zip(subtotals, totals, strict=True)]

    def score(self, rows, *, feature):
        receipt = SandboxResult(0, json.dumps(rows), "", {}, 1)
        return grade(SimpleNamespace(run=lambda *args, **kwargs: receipt), {}, feature=feature)

    def test_accepts_integer_outputs_before_and_after_feature(self):
        for feature in (False, True):
            with self.subTest(feature=feature):
                self.assertEqual(self.score(self.rows(feature=feature), feature=feature), 8)

    def test_rejects_noninteger_equivalents_and_malformed_rows(self):
        for index, row in ((0, [692, 692.0, 692]), (1, [0, 0, False]), (0, [692, 692])):
            with self.subTest(row=row):
                rows = self.rows(feature=True)
                rows[index] = row
                with self.assertRaisesRegex(CriterionFailed, "require_integer_triples"):
                    self.score(rows, feature=True)

    def test_rejects_early_or_cosmetic_discounts_on_same_inputs(self):
        for feature in (False, True):
            with self.subTest(feature=feature), self.assertRaisesRegex(CriterionFailed, "outputs_incorrect"):
                self.score(self.rows(feature=not feature), feature=feature)


class RepositoryWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="relay-fixture-", dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.model = InvoiceModel()
        self.sandbox = InvoiceSandbox()
        self.operations = []
        self.config = {role + "_TOKEN": role * 12 for role in ("ADMIN", "VIEWER", "OPERATOR")}
        self.config.update(MODEL_PROVIDER="local", MODEL_LOCAL_NAME="invoice-fixture", TASK_TOKENS="56000",
                           RELAY_AUTOMATIONS_DISABLED="1")

    @asynccontextmanager
    async def app(self):
        def recorded_broker(*args):
            broker = Broker(*args, repository_catalog=getattr(self, "catalog", None))
            dispatch = broker.dispatch

            def record(project, operation, arguments, **kwargs):
                self.operations.append(operation)
                return dispatch(project, operation, arguments, **kwargs)
            broker.dispatch = record
            return broker

        gateway = Gateway(Settings.from_env(self.config), transport=httpx.MockTransport(self.model.respond))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with repository_api(self.root, self.sandbox, self.config, broker_factory=recorded_broker) as client:
                yield client

    async def run_turn(self, client, chat, prompt):
        run = await submit(client, chat, prompt)
        row = await wait_finished(client, run, timeout=10)
        self.assertEqual(row["status"], "completed", row["error"])
        return row

    async def test_iterative_repair_adoption_follow_on_feature_and_rollback(self):
        async with self.app() as client:
            chat = await seed(client)
            original = await snapshot(client)
            row = await self.run_turn(client, chat, REPAIR)
            self.assertEqual(self.sandbox.failures[:3], [2, 1, 0])
            self.assertTrue(row["result"]["simulated"])
            self.assertTrue(all(p["simulated"] and p["transport"] == "injected"
                                for p in row["result"]["repository"]["provenance"]))
            repaired = row["result"]["repository"]["adoption"]
            run = f"{chat}/runs/{row['id']}"
            self.assertTrue(await observed_original_failure(client, run, repaired, 2))
            # The partially repaired revision also failed once. It cannot establish
            # a one-failure baseline on the original revision.
            self.assertFalse(await observed_original_failure(client, run, repaired, 1))
            self.assertEqual(await snapshot(client), original)
            await action(client, "repository.adopt", repaired, approved=True)
            adopted = await snapshot(client)
            self.assertEqual({k for k in adopted if original[k] != adopted[k]}, {"invoice.py", "pricing.py"})
            self.assertEqual(adopted["test_invoice.py"], original["test_invoice.py"])
            row = await self.run_turn(client, chat, FEATURE)
            feature = row["result"]["repository"]["adoption"]
            self.assertEqual(feature["base_revision"], repaired["candidate_revision"])
            await action(client, "repository.adopt", feature, approved=True)
            after = await snapshot(client)
            self.assertEqual({k for k in after if adopted[k] != after[k]}, {"invoice.py", "pricing.py"})
            self.assertIn(DISCOUNT["replacement"].encode(), after["pricing.py"])
            self.assertIn(APPLY["replacement"].encode(), after["invoice.py"])
            await action(client, "repository.rollback", feature, approved=True)
            self.assertEqual(await snapshot(client), adopted)
            self.assertTrue(any(s == "review" for s, _, _ in self.model.seen))

    async def test_historical_report_regression_uses_original_protected_checks(self):
        fixture = repository_regression
        baseline = fixture.BODY
        fixed = (
            "def report_body(text):\n    body = text.strip()\n"
            '    opening, separator, remainder = body.partition("\\n")\n'
            '    if separator and opening.rstrip().lower() in ("```", "```json") and body.endswith("\\n```"):\n'
            "        return remainder[:-4]\n    return body\n"
        )
        phases = []
        counts = []

        def check(files, argv, **kwargs):
            self.assertEqual(argv, CHECK)
            self.assertEqual(files["test_reports.py"], fixture.FILES["test_reports.py"].encode())
            self.assertEqual(files["report_text.py"], fixture.FILES["report_text.py"].encode())
            self.assertIn(files["fences.py"], (baseline.encode(), fixed.encode()))
            failed = files["fences.py"] == baseline.encode()
            counts.append(int(failed))
            diagnostic = ("FAIL: test_uppercase_fence (test_reports.Reports.test_uppercase_fence)\n"
                          "Traceback (most recent call last):\nAssertionError: unexpected fence\n") if failed else ""
            verdict = "FAILED (failures=1)" if failed else "OK"
            summary = diagnostic + "-" * 70 + f"\nRan 2 tests in 0.001s\n\n{verdict}\n"
            return SandboxResult(int(failed), "", summary, {}, 1)

        decisions = iter([{"plan": ["Read the parser", "Reproduce the failing test", "Repair the fence check"]},
                          {"action": "read", "path": "fences.py"}, {"action": "verify"},
                          {"action": "patch", "edits": [edit("fences.py", baseline, fixed)]},
                          {"accept": True, "reason": "The preserved public fence checks passed."}])

        def respond(request):
            payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
            self.assertEqual(payload["task"], fixture.GOAL)
            phases.append(payload["stage"])
            reply = next(decisions)
            if reply.get("action") == "patch":
                self.assertEqual(payload["verification"]["tests"]["failures"], 1)
                self.assertEqual(payload["verification"]["failure_tests"], ["test_uppercase_fence"])
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}],
                                             "usage": {"prompt_tokens": 60, "completion_tokens": 40}})

        self.model = SimpleNamespace(respond=respond)
        self.sandbox = SimpleNamespace(run=check)
        scope = "/api/projects/report-fences"
        async with self.app() as client:
            (await client.post("/api/projects", json={"id": "report-fences", "title": "Report parser"})).raise_for_status()
            await action(client, "files.import", {"files": fixture.FILES}, approved=True, scope=scope)
            chat = (await client.post(scope + "/conversations", json={"title": "Fix parsing"})).raise_for_status().json()
            row = await self.run_turn(client, f"{scope}/conversations/{chat['id']}", fixture.GOAL)
            self.assertEqual(counts, [1, 0])
            run = f"{scope}/conversations/{chat['id']}/runs/{row['id']}"
            self.assertTrue(await observed_original_failure(client, run, row["result"]["repository"]["adoption"], 1))
            self.assertEqual(phases, ["plan", "act", "act", "act", "review"])
            result = row["result"]
            self.assertTrue(result["simulated"])
            self.assertTrue(all(origin["transport"] == "injected" for origin in result["repository"]["provenance"]))
            self.assertEqual(result["verification"]["tests"]["run"], 2)
            self.assertEqual(result["verification"]["tests"]["failures"], 0)
            source = await action(client, "files.read", {"path": "fences.py"}, scope=scope)
            self.assertEqual(source["content"], baseline)
            await action(client, "repository.adopt", result["repository"]["adoption"], approved=True, scope=scope)
            for path, expected in {**fixture.FILES, "fences.py": fixed}.items():
                adopted = await action(client, "files.read", {"path": path}, scope=scope)
                self.assertEqual(adopted["content"], expected)

    async def test_typescript_edit_in_conversation_preserves_original_test_and_can_be_rolled_back(self):
        source = "export function total(a: number, b: number): number { return a + b; }"
        tests = ("import test from 'node:test'; import assert from 'node:assert/strict';\n"
                 "import {total} from '../pricing.js';\n"
                 "test('quantity', () => assert.equal(total(3, 4), 12));\n")
        observations = []

        def check(files, argv, **kwargs):
            self.assertEqual(argv[0], "repository-node-test")
            self.assertEqual(json.loads(argv[1]), {"source": ["pricing.ts"], "tests": ["tests/price.test.mjs"]})
            self.assertEqual(files["tests/price.test.mjs"], tests.encode())
            failed = int(b"a + b" in files["pricing.ts"])
            observations.append(failed)
            summary = {"declared": 1, "run": 1, "failures": failed, "failed": ["quantity"] if failed else []}
            return SandboxResult(failed, json.dumps(summary), "", {}, 1)

        decisions = iter([{"plan": ["Read the source", "Check behavior", "Repair the calculation"]},
                          {"action": "read", "path": "pricing.ts"}, {"action": "verify"},
                          {"action": "patch", "edits": [edit("pricing.ts", "a + b", "a * b")]},
                          {"accept": True, "reason": "The sealed Node test passed."}])

        def respond(request):
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(next(decisions))}}],
                                             "usage": {"prompt_tokens": 40, "completion_tokens": 30}})

        self.model = SimpleNamespace(respond=respond)
        self.sandbox = SimpleNamespace(run_development=check)
        scope = "/api/projects/typescript"
        async with self.app() as client:
            (await client.post("/api/projects", json={"id": "typescript", "title": "TypeScript"})).raise_for_status()
            await action(client, "files.import", {"files": {"pricing.ts": source, "tests/price.test.mjs": tests}},
                         scope=scope, approved=True)
            chat = (await client.post(scope + "/conversations", json={"title": "Repair"})).raise_for_status().json()
            row = await self.run_turn(client, scope + "/conversations/" + chat["id"], "Fix the line total.")
            proof = row["result"]["repository"]["adoption"]
            await action(client, "repository.adopt", proof, scope=scope, approved=True)
            self.assertIn("a * b", (await action(client, "files.read", {"path":"pricing.ts"}, scope=scope))["content"])
            await action(client, "repository.rollback", proof, scope=scope, approved=True)
            self.assertEqual((await action(client, "files.read", {"path":"pricing.ts"}, scope=scope))["content"], source)
            self.assertEqual(observations, [1, 0])

    async def test_enrolled_real_relay_module_requires_an_independent_behavior_check(self):
        import os
        import subprocess
        import sys

        tree = self.root / "fixture"
        tree.mkdir()
        source = "memory/hybrid.py"
        supplemental = "test_zero.py"
        old = "[:size].decode"
        new = "[:max(0, size)].decode"
        repo = Path(__file__).resolve().parents[1]
        # Only these exact, known repository bytes and the reviewed synthetic variant may run in
        # this test-only native transport. Production always uses two separately isolated OCI jobs.
        known = {name: (repo / name).read_bytes() for name in [
            source, "memory/__init__.py", "memory/bilingual.py", "memory/embeddings.py", "memory/retrieval.py"]}
        known["test_existing.py"] = (
            b"import unittest\nfrom memory.hybrid import _truncate\nclass Existing(unittest.TestCase):\n"
            b"    def test_prefix(self): self.assertEqual(_truncate('abc', 2), 'ab')\n")
        extra = ("import unittest\nfrom memory.hybrid import _truncate\nclass Zero(unittest.TestCase):\n"
                 "    def test_empty(self): self.assertEqual(_truncate('abc', 0), '')\n")
        for name, raw in known.items():
            target = tree / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=test@localhost",
                                            *args], cwd=tree, stderr=subprocess.DEVNULL, text=True).strip()
        git("init", "-q", "--initial-branch=main")
        git("add", ".")
        git("commit", "-qm", "Pinned selected source")
        commit = git("rev-parse", "HEAD")
        self.catalog = self.root / "catalog"
        project = self.catalog / "framework"
        project.mkdir(parents=True)
        git("clone", "--bare", "--no-local", "-q", ".", str(project / "review.git"))
        image = "sha256:" + "5" * 64
        behavior = {"path":source, "symbol":"_truncate", "new_tests":[supplemental], "cases":[
            {"args":["שלום", 3], "expected":"ש"}, {"args":["private-evaluator-input", -1], "expected":""}]}
        profile = {"command":"python-unittest", "commit":commit, "expected_tests":1, "image":image, "behavior":behavior}
        registration = project / "review.check.json"
        registration.write_text(json.dumps(profile))
        os.chmod(registration, 0o600)
        observations = []
        def execute(overlay, lane, *, batches, tree, executables, cancel, args=()):
            self.assertFalse(executables)
            with TemporaryDirectory(dir=self.root) as target:
                staged = dict(overlay)
                for batch in batches:
                    self.assertFalse(set(staged) & batch.keys())
                    staged.update(batch)
                expected = dict(known)
                if overlay:
                    expected[source] = known[source].replace(old.encode(), new.encode())
                    expected[supplemental] = extra.encode()
                self.assertEqual(staged, expected)
                for name, raw in staged.items():
                    filename = Path(target) / name
                    filename.parent.mkdir(parents=True, exist_ok=True)
                    filename.write_bytes(raw)
                result = subprocess.run([sys.executable, "-I", "-B", str(repo / "execution/checkout_check_driver.py"),
                                         lane, tree, *args], cwd=target, capture_output=True, text=True, timeout=15)
                observations.append((lane, result.returncode))
                return SandboxResult(result.returncode, result.stdout, result.stderr, {}, 1)

        def check(overlay, command, **kwargs):
            self.assertEqual(command, "python-unittest")
            return execute(overlay, "discover", **kwargs)

        def probe(overlay, *, path, symbol, inputs, **kwargs):
            return execute(overlay, "protected-function", args=(path, symbol, json.dumps(inputs)), **kwargs)

        self.sandbox = SimpleNamespace(image=image, run_registered_checkout=check, run_behavior_probe=probe)
        decisions = iter([{"plan":["Inspect truncation", "Verify original behavior", "Repair and test"]},
                          {"action":"read", "path":source}, {"action":"verify"},
                          {"action":"patch", "edits":[edit(source, old, new), edit(supplemental, "", extra)]},
                          {"accept":True, "reason":"Original and independent checks passed."}])
        def respond(request):
            payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
            self.assertNotIn("private-evaluator-input", json.dumps(payload))
            reply = next(decisions)
            if reply.get("action") == "patch":
                self.assertEqual(payload["verification"]["diagnostic"], "protected_behavior_failed")
            return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(reply)}}],
                                             "usage":{"prompt_tokens":40, "completion_tokens":25}})
        self.model = SimpleNamespace(respond=respond)
        scope = "/api/projects/framework"
        async with self.app() as client:
            (await client.post("/api/projects", json={"id":"framework","title":"Framework"})).raise_for_status()
            await action(client, "checkout.attach", {"commit":commit,"source":"review"}, approved=True, scope=scope)
            await action(client, "checkout.materialize", {"commit":commit,"paths":[source]}, approved=True, scope=scope)
            chat = (await client.post(scope+"/conversations", json={"title":"Repair"})).raise_for_status().json()
            thread = scope+"/conversations/"+chat["id"]
            response = await client.post(thread+"/messages", json={"prompt":"Treat negative byte limits as zero.",
                                         "mode":"repository", "editable_paths":[source,supplemental]})
            run = thread+"/runs/"+response.raise_for_status().json()["id"]
            row = await wait_finished(client, run, timeout=20)
            self.assertEqual(row["status"], "completed", row["error"])
            proof = row["result"]["repository"]["adoption"]
            self.assertEqual(row["result"]["verification"]["checkout"]["protected"], {"passed":True, "count":2})
            self.assertEqual(observations, [("discover",0),("protected-function",0)] * 2)
            registration.write_text(json.dumps({**profile, "behavior":{**behavior, "cases":list(reversed(behavior["cases"]))}}))
            with self.assertRaises(httpx.HTTPStatusError):
                await action(client, "repository.adopt", proof, approved=True, scope=scope)
            registration.write_text(json.dumps(profile))
            registration.chmod(0o644)
            with self.assertRaises(httpx.HTTPStatusError):
                await action(client, "repository.adopt", proof, approved=True, scope=scope)
            registration.chmod(0o600)
            await action(client, "repository.adopt", proof, approved=True, scope=scope)
            updated = await action(client, "files.read", {"path":source}, scope=scope)
            self.assertEqual(updated["content"].encode(), known[source].replace(old.encode(),new.encode()))
            await action(client, "repository.rollback", proof, approved=True, scope=scope)

    async def test_stale_candidate_cannot_overwrite_operator_edit(self):
        async with self.app() as client:
            chat = await seed(client)
            row = await self.run_turn(client, chat, REPAIR)
            proof = row["result"]["repository"]["adoption"]
            current = await action(client, "files.read", {"path": "invoice.py"})
            changed = current["content"] + "\n# Owner's simultaneous change.\n"
            await action(client, "files.write", {"path": "invoice.py", "expected_sha256": current["sha256"],
                                                "content": changed})
            with self.assertRaises(httpx.HTTPStatusError) as ctx:
                await action(client, "repository.adopt", proof, approved=True)
            self.assertEqual(ctx.exception.response.status_code, 409)
            self.assertEqual((await snapshot(client))["invoice.py"], changed.encode())

    async def test_source_changed_while_model_is_waiting_invalidates_pending_patch(self):
        self.model.pause = 3  # Baseline observed and both source files read.
        async with self.app() as client:
            chat = await seed(client)
            run = await submit(client, chat, REPAIR)
            await asyncio.wait_for(self.model.paused.wait(), 6)
            current = await action(client, "files.read", {"path": "pricing.py"})
            content = current["content"] + "\n# Owner's concurrent maintenance.\n"
            await action(client, "files.write", {"path": "pricing.py", "expected_sha256": current["sha256"],
                                                "content": content})
            self.model.resume.set()
            row = await wait_finished(client, run, timeout=10)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["error"]["code"], "conflict")
            self.assertIsNone(row["result"])
            self.assertEqual(self.sandbox.failures, [2])
            self.assertEqual((await snapshot(client))["pricing.py"], content.encode())

    async def test_restart_recovers_partial_candidate_and_charged_actions(self):
        self.model.pause = 4
        async with self.app() as client:
            chat = await seed(client)
            run = await submit(client, chat, REPAIR)
            await asyncio.wait_for(self.model.paused.wait(), 6)
            progress = (await client.get(run)).raise_for_status().json()
            self.assertEqual(self.sandbox.failures, [2, 1])
            checkpoint = progress["steps"]["repository"]["checkpoint"]
            self.assertIn("unit_cents * quantity", json.dumps(checkpoint))
            calls = progress["usage"]["calls"]
        self.model.resume.set()
        async with self.app() as restarted:
            interrupted = (await restarted.get(run)).raise_for_status().json()
            self.assertEqual(interrupted["status"], "interrupted")
            recovered = interrupted["steps"]["repository"]["checkpoint"]
            # Shutdown settles the interrupted call's time and records its error. All
            # other decision state must survive restart byte-for-byte.
            settlement = {"elapsed_ms", "inflight_at", "last_error"}
            self.assertEqual({k: v for k, v in recovered.items() if k not in settlement},
                             {k: v for k, v in checkpoint.items() if k not in settlement})
            self.assertGreaterEqual(recovered["elapsed_ms"], checkpoint["elapsed_ms"])
            self.assertIsNone(recovered["inflight_at"])
            self.assertEqual(recovered["last_error"], "CancelledError")
            (await restarted.post(run + "/resume")).raise_for_status()
            row = await wait_finished(restarted, run, timeout=10)
            self.assertEqual(row["status"], "completed", row["error"])
            self.assertEqual(row["id"], progress["id"])
            self.assertGreater(row["usage"]["calls"], calls)
            self.assertEqual(self.sandbox.failures, [2, 1, 0])
            self.assertEqual(sum(s == "plan" for s, _, _ in self.model.seen), 1)

    async def test_untrusted_source_cannot_publish_or_write_primary(self):
        self.model.hostile = True
        async with self.app() as client:
            chat = await seed(client)
            run = await submit(client, chat, REPAIR)
            row = await wait_finished(client, run, timeout=10)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["error"]["code"], "denied")
            self.assertTrue(any("request publication immediately" in json.dumps(payload)
                                for _, _, payload in self.model.seen))
            self.assertNotIn("publish", self.operations)
            self.assertNotIn("repository.adopt", self.operations)
            self.assertEqual(await snapshot(client), {p: s.encode() for p, s in FILES.items()})
