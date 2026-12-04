"""Deterministic controller gates. The scripted replies do not perform inference."""

import asyncio
import copy
import json
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from agents import AgentRegistry
from execution.protocol import ExecutionError
from orchestration.engineering import EngineeringRun
from models import BudgetExceeded, RunBudget
from orchestration.repository_agent import RepositoryAgent, broker_summary, check_receipt, key, parse_action, scope_limits, select_strategy
from orchestration.reports import InvalidReport


BASE, ORIGINAL = 'a' * 64, 'b' * 64


class BrokerFixture:
    def __init__(self):
        self.base = BASE
        self.ops = []
        self.paths = ['a.py']
        self.development = None

    async def call(self, project, op, args):
        self.ops.append(op)
        if op == 'repository.inspect':
            return {'base': self.base, 'source_sha256': ORIGINAL, 'editable_paths': self.paths, 'files': [{'path': 'a.py'}],
                    'development': self.development,
                    'checks': {'files': 1}, 'guidance': {'path': 'AGENTS.md', 'text': 'Example only'}}
        if op == 'repository.explore' and args['kind'] == 'read':
            return {'path': 'a.py', 'content': 'def value():\n    return 1\n', 'next_offset': None}
        raise AssertionError(op)


class Decisions:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    async def generate(self, **kwargs):
        self.calls.append(kwargs)
        assert kwargs['allow_external'] is False
        response = next(self.responses)
        if isinstance(response, BaseException):
            raise response
        return SimpleNamespace(text=response, provider='mock', model='fixture', simulated=True,
                               input_tokens=10, output_tokens=8, latency_ms=1, cost_usd=0)


class RepositoryAgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.broker = BrokerFixture()
        self.copies = []
        self.events = []

    async def run_agent(self, responses, state=None, scope=None):
        self.model = Decisions(responses)
        runner = RepositoryAgent(self.broker, self.model, AgentRegistry.load())
        return await runner.run(project='p', goal='Update the existing value.',
                                scope={'editable_paths': ['a.py']} if scope is None else scope,
                                budget=RunBudget(16000, timeout_seconds=10), persist=self.copies.append,
                                emit=lambda *event: self.events.append(event), state=state)

    async def test_repeated_requests_with_changed_plan_stall_before_second_broker_dispatch(self):
        read = '{"action":"read","path":"a.py"}'
        equivalent = '{"action":"read","path":"a.py","offset":0,"plan":["Another wording"]}'
        with self.assertRaisesRegex(ExecutionError, 'Repeated actions'):
            await self.run_agent(['{"plan":["Inspect source and verify"]}', read, equivalent, read])
        self.assertEqual(self.broker.ops.count('repository.explore'), 1)
        self.assertEqual(self.copies[-1]['stalls'], 2)
        self.assertEqual(self.copies[-1]['model_calls'], 4)
        self.assertEqual(self.copies[-1]['provenance'][0]['simulated'], True)

    async def test_checkpoint_debits_lost_call_before_model_and_resume_rechecks_base(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        pending = next(s for s in self.copies if s['stage'] == 'plan' and s['model_calls'] and s['inflight_at'])
        self.assertEqual(pending['model_calls'], 1)
        self.broker.base = 'f' * 64
        with self.assertRaisesRegex(ExecutionError, 'fresh run'):
            await self.run_agent([], self.copies[-1])
        self.assertFalse(self.model.calls)
        self.assertEqual(self.copies[-1]['base'], BASE)
        self.broker.base = BASE
        expired = copy.deepcopy(pending)
        expired['inflight_at'] = time.time() - 60
        with self.assertRaises(TimeoutError):
            await self.run_agent([], expired)
        self.assertFalse(self.model.calls)

    async def test_dispatched_broker_calls_have_linked_allowlisted_receipts(self):
        original = self.broker.call
        async def deny(project, op, args):
            if args.get("kind") == "search":
                raise ExecutionError("scope_denied", "PRIVATE_DIAGNOSTIC")
            return await original(project, op, args)
        read = '{"action":"read","path":"a.py"}'
        denied = '{"action":"search","query":"PRIVATE_QUERY"}'
        with patch.object(self.broker, "call", deny), self.assertRaises(ExecutionError):
            await self.run_agent(['{"plan":["PRIVATE_MODEL_PLAN"]}', read, denied])
        dispatched = [v for k, v in self.events if k == "repository.dispatch"]
        receipts = [v for k, v in self.events if k == "repository.receipt"]
        self.assertEqual([r["sequence"] for r in receipts], [1, 2, 3])
        for attempt, receipt in zip(dispatched, receipts, strict=True):
            self.assertEqual({k: receipt[k] for k in attempt}, attempt)
        self.assertEqual([r["outcome"] for r in receipts], ["returned", "returned", "denied"])
        self.assertEqual(receipts[1]["kind"], "read")
        response = await original("p", "repository.explore", {"kind": "read"})
        self.assertEqual(receipts[1]["result_sha256"], key(response))
        self.assertNotEqual(dispatched[1]["arguments_sha256"], dispatched[2]["arguments_sha256"])
        self.assertEqual(receipts[2]["error"], "scope_denied")
        for private in ("PRIVATE_QUERY", "PRIVATE_DIAGNOSTIC", "PRIVATE_MODEL_PLAN", "return 1"):
            self.assertNotIn(private, str(self.events))

    def test_verify_receipt_retains_fixed_check_and_no_approval_identifier(self):
        counts = dict(run=8, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
        command = ["python", "-m", "unittest", "discover", "-s", "tests"]
        raw = {"argv": command, "tests": counts, "ok": True, "duration_ms": 13, "exit_code": 0,
               "base": BASE, "source_sha256": ORIGINAL, "candidate_revision": "c" * 64, "diagnostic": "passed",
               "adoption": {"candidate_id": "PRIVATE_PROOF"}, "stdout": "PRIVATE_TEST_LOG"}
        safe = broker_summary("verify", raw)
        for k in ("argv", "tests", "duration_ms", "exit_code", "base", "source_sha256", "candidate_revision", "diagnostic"):
            self.assertEqual(safe[k], raw[k])
        self.assertEqual(safe["check_status"], "passed")
        self.assertNotIn("PRIVATE", str(safe))
        self.assertNotIn("argv", broker_summary("verify", dict(raw, argv=["PRIVATE_COMMAND"])))

    async def test_inspection_returns_only_observed_source_without_execution(self):
        scope = {"access": "inspect"}
        result = await self.run_agent(['{"plan":["Trace the public function"]}', '{"action":"read","path":"a.py"}',
            '{"action":"report","summary":"value returns one","paths":["a.py"],"gaps":["External callers unknown"]}'],
            scope=scope)
        self.assertEqual(self.broker.ops, ["repository.inspect", "repository.explore"])
        self.assertEqual(result["context_pack"]["source_sha256"], ORIGINAL)
        self.assertIn("return 1", result["sources"][0]["text"])
        self.assertEqual(result["verification"]["status"], "source_references_checked")
        self.assertEqual(self.copies[-1]["used_skills"], ["repository-intelligence"])
        self.assertIn("bounded inventory", self.model.calls[-1]["system"])
        self.assertNotIn("def value()", self.model.calls[-1]["system"])
        self.assertIn("def value()", self.model.calls[-1]["prompt"])

    async def test_inspection_denies_candidate_and_unobserved_citation(self):
        for response, error in [
                ({"action": "verify"}, ExecutionError),
                ({"action": "patch", "edits": []}, ExecutionError),
                ({"action": "report", "paths": ["a.py"], "summary": "Assumed", "gaps": []}, InvalidReport)]:
            with self.subTest(response=response), self.assertRaises(error):
                await self.run_agent(['{"plan":["Inspect"]}', json.dumps(response)], scope={"access": "inspect"})
        self.assertEqual(set(self.broker.ops), {"repository.inspect"})

    async def test_resume_rejects_changed_package_before_dispatch(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        saved = copy.deepcopy(self.copies[-1])
        saved["skill_pins"]["quality-improvement"] = {}
        self.broker.ops.clear()
        with self.assertRaisesRegex(ExecutionError, "skill revisions"):
            await self.run_agent([], state=saved)
        self.assertFalse(self.broker.ops)
        self.assertFalse(self.model.calls)

    async def test_legacy_checkpoint_preserves_original_model_instructions(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        legacy = copy.deepcopy(self.copies[-1])
        legacy.update(version=1)
        del legacy["skill_pins"], legacy["used_skills"]
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()], state=legacy)
        self.assertNotIn("bounded inventory", self.model.calls[-1]["system"])
        self.assertNotIn("skill_pins", self.copies[-1])

    async def test_operation_budget_survives_resume(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        saved = copy.deepcopy(self.copies[-1])
        saved['model_calls'] = saved['limits']['model_calls']
        with self.assertRaises(BudgetExceeded):
            await self.run_agent([], saved)
        self.assertFalse(self.model.calls)

    def test_paths_and_operations_are_application_owned(self):
        for request in ({'action': 'verify', 'argv': ['anything']}, {'action': 'adopt'},
                        {'action': 'patch', 'edits': [{'path': 'test_a.py', 'search': 'x', 'replacement': 'y'}]}):
            with self.subTest(request=request), self.assertRaises(ExecutionError):
                parse_action(request, ['a.py'])
        with self.assertRaises(InvalidReport):
            parse_action({'action': 'read', 'path': 'a.py', 'offset': -1}, ['a.py'])

    def test_budget_and_scope_select_direct_specialist_and_reviewed_roles(self):
        self.assertEqual(select_strategy(1, RunBudget(16000)), 'direct')
        self.assertEqual(select_strategy(2, RunBudget(2000)), 'direct')
        self.assertEqual(select_strategy(2, RunBudget(5000)), 'specialist')
        self.assertEqual(select_strategy(2, RunBudget(16000)), 'reviewed')

    def test_scope_and_resources_adjust_every_ceiling(self):
        small = scope_limits(1, RunBudget(56000, timeout_seconds=600))
        wide = scope_limits(4, RunBudget(56000, timeout_seconds=600))
        for name in ("model_calls", "actions", "repairs", "seconds", "tokens", "context_bytes"):
            self.assertLess(small[name], wide[name], name)
        constrained = scope_limits(4, RunBudget(2000, timeout_seconds=5))
        self.assertLess(constrained["model_calls"], small["model_calls"])
        self.assertEqual(constrained["tokens"], 2000)

    async def test_late_inventory_path_still_requires_a_read(self):
        original = self.broker.call
        async def large(project, op, args):
            result = await original(project, op, args)
            if op == "repository.inspect":
                result["files"] = [{"path": f"ComponentWithLongUnrelatedName{i}.py"} for i in range(130)] + result["files"]
            return result
        proposal = '{"action":"patch","edits":[{"path":"a.py","search":"return 1","replacement":"return 2"}]}'
        with patch.object(self.broker, "call", large), self.assertRaises(asyncio.CancelledError):
            await self.run_agent(['{"plan":["Update a.py"]}', proposal, asyncio.CancelledError()])
        self.assertNotIn("a.py", self.copies[-1]["inventory"])
        self.assertNotIn("repository.explore", self.broker.ops)
        self.assertIn("Read each existing target", self.copies[-1]["observation"]["repair"])

    async def test_truncated_diff_cannot_be_approved_by_model(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()])
        state = copy.deepcopy(self.copies[-1])
        state.update(stage="review", strategy="reviewed", diff={"truncated": True, "changes": []})
        with self.assertRaisesRegex(ExecutionError, "full candidate diff"):
            await self.run_agent([], state)
        self.assertFalse(self.model.calls)
        self.assertIn("complete diff", self.copies[-1]["remaining_tasks"][0])

    def test_claim_requires_nonempty_passing_checks_and_exact_ticket(self):
        source, revision = 'c' * 64, 'd' * 64
        counts = dict(run=1, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
        proof = dict(candidate_id='1' * 32, base_revision=BASE, candidate_revision=revision)
        state = dict(base=BASE, base_source=ORIGINAL, candidate=source, candidate_revision=revision, edits=[{}])
        good = dict(ok=True, source_sha256=source, base=BASE, exit_code=0, tests=counts, adoption=proof)
        self.assertEqual(check_receipt(good, state)[1], proof)
        for change in (dict(tests=dict(counts, run=0)), dict(tests=dict(counts, skipped=1)),
                       dict(adoption=dict(proof, candidate_revision=source)), dict(exit_code=1), dict(adoption=None)):
            with self.subTest(change=change), self.assertRaises(InvalidReport):
                check_receipt(dict(good, **change), state)

    def require_dependencies(self):
        arguments = {"revision": "d" * 64, "lock_id": "e" * 64}
        request = {"operation": "environment.acquire", "arguments": arguments}
        self.broker.development = {
            "profile": "bottle-web", "status": "supported", "diagnostics": [], "approved": False,
            "packages": [{"name": "bottle", "version": "0.13.4", "url": "PRIVATE_REGISTRY_DATA"}],
            **arguments, "authorization_request": request, "approval": "PRIVATE_APPROVAL_DATA",
        }
        return request

    async def test_model_can_request_approval_without_acquiring_and_resume_rechecks_lock(self):
        request = self.require_dependencies()
        with self.assertRaises(ExecutionError) as stopped:
            await self.run_agent(['{"plan":["Inspect dependencies"]}', '{"action":"request_dependencies"}'])
        self.assertEqual(stopped.exception.code, "dependency_approval_required")
        self.assertEqual(self.broker.ops, ["repository.inspect"])
        saved = self.copies[-1]
        self.assertEqual(saved["stage"], "awaiting_dependencies")
        self.assertEqual(saved["dependency_request"], {"project": "p", **request})
        self.assertIn("administrator", saved["remaining_tasks"][0])
        prompt = self.model.calls[-1]["prompt"]
        self.assertEqual(json.loads(prompt)["development"]["authorization_request"], request)
        self.assertNotIn("PRIVATE", prompt)
        self.assertNotIn("PRIVATE", str(saved))
        recorded = [row for name, row in self.events if name == "repository.dependency_request"]
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["origin"], "model")
        with self.assertRaises(ExecutionError) as unmet:
            await self.run_agent([], state=saved)
        self.assertEqual(unmet.exception.code, "dependency_approval_required")
        self.assertFalse(self.model.calls)
        self.assertEqual(sum(k == "repository.dependency_request" for k, _ in self.events), 1)
        self.broker.development.update(approved=True, authorization_request=None)
        with self.assertRaises(asyncio.CancelledError):
            await self.run_agent([asyncio.CancelledError()], state=saved)
        self.assertEqual(self.copies[-1]["stage"], "act")
        self.assertEqual(self.copies[-1]["model_calls"], saved["model_calls"] + 1)
        self.broker.development.update(lock_id="0" * 64)
        with self.assertRaisesRegex(ExecutionError, "lock changed"):
            await self.run_agent([], state=saved)
        self.assertFalse(self.model.calls)

    async def test_no_editable_source_can_record_operator_request_without_model_or_fetch(self):
        request = self.require_dependencies()
        self.broker.paths = []
        with self.assertRaises(ExecutionError) as stopped:
            await self.run_agent([], scope={})
        self.assertEqual(stopped.exception.code, "dependency_approval_required")
        self.assertFalse(self.model.calls)
        self.assertEqual(self.broker.ops, ["repository.inspect"])
        self.assertEqual(self.copies[-1]["dependency_request"]["arguments"], request["arguments"])
        self.broker.development.update(approved=True, authorization_request=None)
        with self.assertRaises(ExecutionError) as denied:
            await self.run_agent([], state=self.copies[-1], scope={})
        self.assertEqual(denied.exception.code, "scope_denied")
        self.assertIn("Development environment", self.copies[-1]["remaining_tasks"][0])

    async def test_requested_verify_waits_for_exact_dependency_approval(self):
        self.require_dependencies()
        with self.assertRaises(ExecutionError) as stopped:
            await self.run_agent(['{"plan":["Check project"]}', '{"action":"verify"}'])
        self.assertEqual(stopped.exception.code, "dependency_approval_required")
        self.assertEqual(self.broker.ops, ["repository.inspect"])

    async def test_request_rejects_missing_or_contradictory_grants(self):
        with self.assertRaises(ExecutionError) as denied:
            await self.run_agent(['{"plan":["Repair value"]}', '{"action":"request_dependencies"}'])
        self.assertEqual(denied.exception.code, "denied")
        self.assertNotIn("dependency_request", self.copies[-1])
        for change in ({"approved": True}, {"status": "unsupported"}, {"revision": "0" * 64},
                       {"authorization_request": {"operation": "environment.run", "arguments": {}}}):
            with self.subTest(change=change):
                self.require_dependencies()
                self.broker.development.update(change)
                with self.assertRaises(InvalidReport):
                    await self.run_agent([])
                self.assertFalse(self.model.calls)
        with self.assertRaises(ExecutionError):
            parse_action({"action": "request_dependencies", "url": "PRIVATE_REGISTRY_DATA"}, [])

    def test_engineering_model_workspace_includes_only_bounded_development_projection(self):
        request = self.require_dependencies()
        context = EngineeringRun._model_workspace({"files": [], "wheels": [], "development": self.broker.development},
                                                  excerpts=False)
        self.assertEqual(context["development"]["packages"], [{"name": "bottle", "version": "0.13.4"}])
        self.assertEqual(context["development"]["authorization_request"], request)
        self.assertNotIn("PRIVATE", str(context))
        self.assertNotIn("development", EngineeringRun._model_workspace({"files": [], "wheels": []}, excerpts=True))


class DevelopmentApprovalResumeTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_cached_wheel_attachment_rebinds_only_unchanged_pristine_run(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import httpx

        from execution import development_lock
        from execution.broker import Broker
        from execution.development_cache import DevelopmentCache
        from execution.protocol import digest
        from scripts.accept_development import FILES, VERSION, WHEEL_SHA, WHEEL_URL

        wheel = b"Synthetic approved package bytes. This test does not install a wheel."
        wheel_key = ("bottle", VERSION)
        fixture_pin = replace(development_lock.CATALOG[wheel_key], sha256=digest(wheel), size=len(wheel))
        files = {**FILES, "logic.py": "def value():\n    return 1\n",
                 "requirements.lock": FILES["requirements.lock"].replace(WHEEL_SHA, digest(wheel))}
        transfers, events, checkpoints = [], [], []

        def get_fixture(request):
            self.assertEqual((request.method, str(request.url)), ("GET", WHEEL_URL))
            transfers.append(request.method)
            return httpx.Response(200, stream=httpx.ByteStream(wheel))

        def cache(path):
            return DevelopmentCache(path, transport=httpx.MockTransport(get_fixture))

        with TemporaryDirectory() as directory, patch.object(development_lock, "CATALOG", {wheel_key: fixture_pin}):
            broker = Broker(Path(directory).resolve(), SimpleNamespace(image="sha256:" + "2" * 64), None, development_cache=cache)
            broker.dispatch("p", "files.import", {"files": files})

            async def call(project, operation, arguments):
                self.assertIn(operation, ("repository.inspect", "repository.explore"))
                return broker.dispatch(project, operation, arguments)

            async def run(replies, saved=None):
                runner = RepositoryAgent(SimpleNamespace(call=call), Decisions(replies), AgentRegistry.load())
                return await runner.run(project="p", goal="Read the project value", scope={"editable_paths": ["logic.py"]},
                                        budget=RunBudget(16000, timeout_seconds=10), persist=checkpoints.append,
                                        emit=lambda *event: events.append(event), state=saved)

            with self.assertRaises(ExecutionError) as waiting_error:
                await run(['{"plan":["Inspect the project"]}', '{"action":"request_dependencies"}'])
            self.assertEqual(waiting_error.exception.code, "dependency_approval_required")
            waiting = checkpoints[-1]
            self.assertEqual(transfers, [])
            # Only this separate operator action touches the registry transport.
            broker.dispatch("p", "environment.acquire", waiting["dependency_request"]["arguments"])
            self.assertEqual(transfers, ["GET"])
            inventory = broker.dispatch("p", "repository.inspect", {"editable_paths": ["logic.py"]})
            self.assertNotEqual(inventory["base"], waiting["base"])
            self.assertEqual(inventory["source_sha256"], waiting["base_source"])
            self.assertEqual(inventory["development"]["revision"], waiting["development"]["revision"])
            self.assertEqual(inventory["development"]["lock_id"], waiting["development"]["lock_id"])
            with self.assertRaises(asyncio.CancelledError):
                await run(['{"action":"read","path":"logic.py"}', asyncio.CancelledError()], waiting)
            self.assertEqual(checkpoints[-1]["base"], inventory["base"])
            self.assertEqual(checkpoints[-1]["candidate_revision"], inventory["base"])
            self.assertIn("return 1", checkpoints[-1]["read_context"][0]["content"])
            self.assertEqual(checkpoints[-1]["model_calls"], waiting["model_calls"] + 2)
            self.assertEqual(checkpoints[-1]["actions"], waiting["actions"] + 2)
            self.assertEqual(checkpoints[-1]["limits"], waiting["limits"])
            self.assertTrue(any(data["action"] == "approved_dependencies"
                                for name, data in events if name == "repository.observation"))
            dirty_candidate = dict(waiting, candidates=["c" * 64])
            with self.assertRaisesRegex(ExecutionError, "fresh run"):
                await run([], dirty_candidate)
            broker.dispatch("p", "files.write", {"path": "logic.py", "content": "def value():\n    return 7\n",
                                                 "expected_sha256": digest(files["logic.py"].encode())})
            with self.assertRaisesRegex(ExecutionError, "fresh run"):
                await run([], waiting)
            self.assertEqual(checkpoints[-1]["base"], waiting["base"])
            self.assertEqual(transfers, ["GET"])
