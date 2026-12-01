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
            broker = Broker(*args)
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
