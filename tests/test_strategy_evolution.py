"""The lab evaluates executable variants under frozen criteria and keeps the evidence private."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from lab.dynamic.adapters import LocalSolver
from lab.dynamic.cohort import digest
from lab.dynamic.contract import Case, ContestantReply, Family, PublicTask
from lab.dynamic.dashboard import snapshot
from lab.dynamic.runner import KIND, Limits
from lab.dynamic.strategy import EXPERIMENT_KIND, REGRESSION_FAMILIES, assess, experiment, propose
from lab.state import LabLedger
from models import RunBudget
from strategy_contract import DynamicStrategy, SINGLE_AGENT_STRATEGY


PIN = "sha256:" + "a" * 64
REVISION = {"sha": "1" * 40, "dirty": False}


def _arms(*, savings=False, sample=24):
    pairs = []
    for stage in ("development", "fresh", "regressions"):
        numbers = REGRESSION_FAMILIES if stage == "regressions" else range(sample)
        basic = {
            "cohort": stage, "seed": stage, "oracle_commitment": stage,
            "family_order": list(numbers), "case_hashes": [f"{stage}-{number}" for number in numbers],
            "generator": "gen", "evaluator": "eval", "budget": {"tokens": 1000},
            "evidence": "local_model", "constraints": {"public_network": False},
            "revision": REVISION.copy(), "host": {"system": "synthetic"},
        }
        pair = []
        for arm in ("baseline", "candidate"):
            inputs = {**deepcopy(basic), "config": {"mode": "workflow" if arm == "baseline" else "dynamic",
                                                  "model": "fixture:1b", "digest": PIN}}
            rows = []
            for index, number in enumerate(numbers):
                gain = stage != "regressions" and index < 6 and not savings
                passed = not gain or arm == "candidate"
                rows.append({
                    "id": f"{stage}-{number}", "family": number, "outcome": "pass" if passed else "fail",
                    "calls": 1, "uncertain_calls": 0, "tokens": 50 if savings and arm == "candidate" else 100,
                    "cost_usd": 0, "seconds": 1, "execution": {"estimated_tokens": False, "mode": inputs["config"]["mode"],
                    "agents": 1, "retry_attempts": 0, "plan_revisions": 0},
                    "dimensions": {"security" if stage == "regressions" else "correctness": float(passed)},
                })
            pair.append({"run_id": f"{stage}-{arm}", "state": "finished", "inputs": inputs, "rows": rows,
                         "model_identity_rechecked": True})
        pairs.append(tuple(pair))
    return tuple(pairs)


class StrategyContractTests(unittest.TestCase):
    def test_candidate_settings_are_strict_including_deny_path(self):
        strategy = DynamicStrategy(max_agents=2, max_parallel=3, max_replans=0, independent_review=False)
        self.assertEqual(DynamicStrategy.from_data(strategy.as_data()), strategy)
        for patch_values in ({"max_agents": True}, {"max_replans": 2}, {"max_parallel": 5},
                             {"independent_review": "off"}, {"tools": ["shell"]}, {"cost": 1},
                             {"success_criteria": []}):
            with self.subTest(values=patch_values), self.assertRaises(ValueError):
                DynamicStrategy.from_data(strategy.as_data() | patch_values)

    def test_quality_and_efficiency_recommend_a_review_only(self):
        quality = assess(*_arms())
        efficiency = assess(*_arms(savings=True))
        self.assertEqual((quality["state"], quality["reason"], quality["activation"]),
                         ("reviewable", "repeatable_quality_gain", "operator_review_required"))
        self.assertAlmostEqual(quality["comparisons"]["fresh"]["exact_mcnemar_p"], .03125)
        self.assertEqual((efficiency["state"], efficiency["reason"]), ("reviewable", "repeatable_token_savings"))
        self.assertEqual(efficiency["comparisons"]["development"]["efficiency"]["improvement"], .5)

    def test_regression_vetoes_candidate_and_weak_samples_cannot_qualify(self):
        pairs = _arms()
        pairs[2][1]["rows"][0].update(outcome="fail", dimensions={"security": 0})
        self.assertEqual(assess(*pairs)["reason"], "regression")
        self.assertEqual(assess(*_arms(sample=8))["reason"], "sample_too_small")
        pairs = _arms(savings=True)
        pairs[1][1]["rows"][0]["execution"]["estimated_tokens"] = True
        self.assertEqual(assess(*pairs)["reason"], "benefit_not_established")
        pairs = _arms()
        pairs[1][1]["rows"][0]["uncertain_calls"] = 1
        self.assertEqual(assess(*pairs)["state"], "blocked")

    def test_comparison_rejects_cross_model_hardware_and_reused_tasks(self):
        pairs = _arms()
        pairs[0][1]["inputs"]["config"]["digest"] = "sha256:" + "b" * 64
        with self.assertRaisesRegex(ValueError, "variants|pinned digest"):
            assess(*pairs)
        pairs = _arms()
        pairs[0][1]["inputs"]["host"] = {"system": "another"}
        with self.assertRaisesRegex(ValueError, "scope|host"):
            assess(*pairs)
        pairs = _arms()
        pairs[1][1]["inputs"]["case_hashes"][0] = pairs[0][1]["inputs"]["case_hashes"][0]
        with self.assertRaisesRegex(ValueError, "disjoint"):
            assess(*pairs)


def _public_id(stage, number):
    return f"d{number:02d}-" + digest([stage, number])[:20]


def _fixture_queues(profile, seed, include_artifacts):
    assert profile == "quick" and not include_artifacts
    queues = {}
    for stage in ("development", "fresh", "regressions"):
        numbers = REGRESSION_FAMILIES if stage == "regressions" else range(1, 7)
        cases = []
        for number in numbers:
            key = f"{stage}-{number}"
            public = PublicTask(_public_id(stage, number), "Double the supplied number.", {"value": number, "nonce": key}, "en", "structured")
            cases.append(Case(public, Family(number, "arithmetic", "reasoning", None),
                              "easy", {"result": number * 2}, {"result": "correctness"}))
        queues[stage] = (profile, f"{seed}-{stage}", tuple(cases))
    return queues


class StrategyExperimentTests(unittest.IsolatedAsyncioTestCase):
    async def test_trial_preregisters_pairs_and_uses_a_public_only_solver(self):
        calls = []
        with TemporaryDirectory() as tmp, LabLedger(Path(tmp) / "state") as ledger:
            class FixtureSolver:
                def __init__(self, model, url, mode, limits, *, strategy):
                    self.mode, self.strategy = mode, strategy

                async def __call__(self, task, budget):
                    stored = next(row for row in ledger.history() if row["kind"] == EXPERIMENT_KIND)
                    self.assert_registered(stored)
                    if set(task.__dict__) != {"id", "prompt", "inputs", "language", "lane"}:
                        raise AssertionError("Oracle fields entered the solver")
                    calls.append((self.mode, self.strategy, task.id))
                    budget.calls = 1
                    budget.output_tokens = 15
                    value = task.inputs["value"] * 2
                    if self.mode == "dynamic" and task.inputs["nonce"] == "fresh-1":
                        value += 1
                    return ContestantReply(json.dumps({"result": value}),
                                           {"estimated_tokens": False, "mode": self.mode, "agents": 1,
                                            "retry_attempts": 0, "plan_revisions": 0})

                @staticmethod
                def assert_registered(stored):
                    if (stored["status"] != "running"
                            or set(stored["inputs"]["queues"]) != {"development", "fresh", "regressions"}):
                        raise AssertionError("Model was dispatched before preregistration")

            strategy = DynamicStrategy(max_parallel=1)
            candidate = {"hypothesis": "private-hypothesis-marker", "settings": strategy.as_data()}
            proposal = await propose(ledger, candidate=candidate)
            with (
                patch("lab.dynamic.strategy.inspect_inventory", return_value=({"fixture:1b": PIN}, "installed")),
                patch("lab.dynamic.strategy._queues", side_effect=_fixture_queues),
                patch("lab.dynamic.strategy.revision", return_value=REVISION),
                patch("lab.dynamic.strategy.LocalSolver", FixtureSolver),
            ):
                args = dict(proposal_id=proposal["proposal_id"], baseline="workflow", profile="quick", model="fixture:1b",
                            model_url="http://127.0.0.1:11434/v1", limits=Limits(), seed="strategy-fixture")
                result = await experiment(ledger, **args)
                with self.assertRaisesRegex(ValueError, "already have"):
                    await experiment(ledger, **args)
            self.assertEqual(result["state"], "rejected")
            self.assertEqual(result["comparisons"]["fresh"]["regressions"], [_public_id("fresh", 1)])
            self.assertEqual(len(calls), 34)
            self.assertTrue(all(settings == strategy for mode, settings, _ in calls if mode == "dynamic"))
            self.assertEqual(len(ledger.inspect(result["experiment_id"])["checkpoints"]), 6)
            dashboard = snapshot(ledger)
            self.assertEqual(dashboard["strategies"][0]["trials"][0]["state"], "rejected")
            self.assertNotIn(candidate["hypothesis"], json.dumps(dashboard))

    async def test_missing_model_records_a_blocked_trial_without_dispatch(self):
        with TemporaryDirectory() as tmp, LabLedger(Path(tmp) / "state") as ledger:
            variant = {"hypothesis": "Fixture candidate", "settings": DynamicStrategy().as_data()}
            proposal = await propose(ledger, candidate=variant)
            with (
                patch("lab.dynamic.strategy.inspect_inventory", return_value=({}, "model_missing")),
                patch("lab.dynamic.strategy.revision", return_value=REVISION),
                patch("lab.dynamic.strategy.LocalSolver") as solver,
            ):
                result = await experiment(
                    ledger, proposal_id=proposal["proposal_id"], baseline="workflow", profile="quick",
                    model="fixture:1b", model_url="http://127.0.0.1:11434/v1", limits=Limits(),
                )
            solver.assert_not_called()
            self.assertEqual(result["reason"], "model_missing")
            self.assertEqual(snapshot(ledger)["strategies"][0]["trials"][0]["state"], "blocked")

    async def test_local_adviser_proposes_a_new_combination_from_aggregate_signals(self):
        option = DynamicStrategy(max_agents=4, max_parallel=1, max_replans=0, independent_review=False)
        reply = SimpleNamespace(
            model="fixture:1b", simulated=False, provider="local",
            text=json.dumps({"hypothesis": "A longer serial team may improve synthesis.", "settings": option.as_data()}),
        )
        gateway = SimpleNamespace(generate=AsyncMock(return_value=reply))
        with TemporaryDirectory() as tmp, LabLedger(Path(tmp) / "state") as ledger:
            source = ledger.begin(KIND, inputs={"private_marker": "NEVER_IN_ADVISER"})
            ledger.finish(source, {
                "state": "finished", "inputs": {"evidence": "local_model", "revision": REVISION},
                "model_identity_rechecked": True,
                "diagnostics": {"bottlenecks": [{"category": "accuracy", "count": 3, "recurring": True,
                                                 "case_ids": ["PRIVATE_CASE_ID"]}]},
            })
            with (
                patch("lab.dynamic.strategy.inspect_inventory", return_value=({"fixture:1b": PIN}, "installed")),
                patch("lab.dynamic.strategy.make_gateway", return_value=gateway),
            ):
                result = await propose(ledger, from_run=source, model="fixture:1b", model_url="http://127.0.0.1:11434/v1")
        self.assertEqual(result["settings"], option.as_data())
        self.assertEqual(result["source"], "local_adviser")
        self.assertEqual(json.loads(gateway.generate.await_args.kwargs["prompt"]), {"accuracy": 3})
        self.assertFalse(gateway.generate.await_args.kwargs["allow_external"])

    async def test_solver_wires_the_single_agent_ablation_to_runtime(self):
        budget = RunBudget(max_tokens=1000)
        record = {"status": "completed", "plan": {"mode": "dynamic", "revision": 0}, "steps": {"answer": {"attempts": 1}},
                  "result": {"answer": "answer"}}
        task = PublicTask("case", "Return a value.", {"value": 5}, "en", "structured")
        with patch("lab.dynamic.adapters.run_detached_conversation", AsyncMock(return_value=(record, []))) as runtime:
            solver = LocalSolver("fixture:1b", "http://127.0.0.1:11434/v1", "single_agent", Limits())
            answer = await solver(task, budget)
        self.assertEqual(runtime.await_args.args[2], "dynamic")
        self.assertEqual(runtime.await_args.kwargs["strategy"], SINGLE_AGENT_STRATEGY)
        self.assertEqual(answer.execution["agents"], 1)
        self.assertEqual(answer.text, "answer")
