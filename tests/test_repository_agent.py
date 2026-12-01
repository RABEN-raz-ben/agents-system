"""Deterministic controller gates. The scripted replies do not perform inference."""

import asyncio
import copy
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from agents import AgentRegistry
from execution.protocol import ExecutionError
from models import BudgetExceeded, RunBudget
from orchestration.repository_agent import RepositoryAgent, broker_summary, check_receipt, key, parse_action, scope_limits, select_strategy
from orchestration.reports import InvalidReport


BASE, ORIGINAL = 'a' * 64, 'b' * 64


class BrokerFixture:
    def __init__(self):
        self.base = BASE
        self.ops = []

    async def call(self, project, op, args):
        self.ops.append(op)
        if op == 'repository.inspect':
            return {'base': self.base, 'source_sha256': ORIGINAL, 'editable_paths': ['a.py'], 'files': [{'path': 'a.py'}],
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

    async def run_agent(self, responses, state=None):
        self.model = Decisions(responses)
        runner = RepositoryAgent(self.broker, self.model, AgentRegistry.load())
        return await runner.run(project='p', goal='Update the existing value.', scope={'editable_paths': ['a.py']},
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
