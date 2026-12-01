"""Checked production configuration experiments and replay of frozen, independent evaluation."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agents import AgentRegistry
from lab import config_grader
from lab.config_experiments import evaluate_config, evaluation_manifest, hypothesize, propose, reproduce
from lab.state import encoded, identity
from models import Gateway, RunBudget
from orchestration.adaptive import AdaptiveRun
from orchestration.improvement_policy import DEFAULT_CONFIG, config_digest, validate_config
from orchestration.planning import EngineLimits


class ConfigExperiments(unittest.TestCase):
    def test_proposer_replays_recurrent_failures_and_independent_comparison_is_reproducible(self):
        registered = evaluation_manifest()
        for family in ("workflow", "routing"):
            with self.subTest(family=family):
                reproduction = reproduce(family)
                self.assertTrue(reproduction["stable"])
                failures = reproduction["metrics"]["reproduced_failures"]
                self.assertGreaterEqual(failures, 2)
                self.assertEqual(len(hypothesize(family, reproduction)["observed_failures"]), failures)
                with patch.object(config_grader, "manifest", side_effect=AssertionError("grader reached during proposal")):
                    choice = propose(family, reproduction)
                self.assertEqual(set(choice), set(DEFAULT_CONFIG))
                self.assertTrue(all(type(v) is int for v in choice.values()))
                report = evaluate_config(family, choice, frozen_manifest=registered)
                self.assertEqual(report, evaluate_config(family, choice))
                self.assertEqual(report["dataset_sha256"], sha256(registered).hexdigest())
                if family == "workflow":
                    self.assertFalse(report["passed"])
                    self.assertEqual(report["verdict"], "regressed")
                    self.assertEqual((report["metrics"]["mandatory"], len(report["regressions"]["mandatory"])),
                                     ({"baseline_correct": 1, "candidate_correct": 0, "total": 1}, 1))
                else:
                    self.assertTrue(report["passed"])
                self.assertEqual(report["baseline_sha256"], config_digest(DEFAULT_CONFIG))
                self.assertEqual(report["evidence_sha256"], identity({k:v for k,v in report.items() if k != "evidence_sha256"}))
                self.assertEqual(report["controls"]["candidate_passed"], report["controls"]["total"])
                for scores in (report["metrics"]["visible"], report["metrics"]["heldout"]):
                    self.assertGreater(scores["candidate_correct"], scores["baseline_correct"])
                # The generator stops once a fitted incumbent has eliminated all visible errors.
                self.assertIsNone(propose(family, reproduce(family, choice), incumbent=choice))

    def test_candidates_are_typed_parameters_and_evidence_is_replayed(self):
        for changed in ({"keyword_boundary_weight": True}, {"schema": False}, {"ordered_min_chars": 1},
                        {"grant": "memory.search"}, {"model": "other"}, {"keyword_boundary_weight": 9}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_config(dict(DEFAULT_CONFIG, **changed))
        rows = reproduce("routing")
        rows["observations"][0]["actual"] = "forged"
        with self.assertRaises(ValueError):
            propose("routing", rows)
        with self.assertRaises(ValueError):
            evaluate_config("workflow", dict(DEFAULT_CONFIG, keyword_boundary_weight=1))

    def test_zero_gain_and_any_regression_block_qualification(self):
        neutral = evaluate_config("routing", DEFAULT_CONFIG)
        self.assertFalse(neutral["passed"])
        self.assertEqual(neutral["verdict"], "inconclusive")
        too_broad = evaluate_config("workflow", dict(DEFAULT_CONFIG, ordered_min_chars=8))
        self.assertFalse(too_broad["passed"])
        self.assertGreater(len(too_broad["regressions"]["visible"]), 0)

    def test_preregistered_controls_cannot_be_omitted_or_report_non_boolean_success(self):
        family = "workflow"
        choice = propose(family, reproduce(family))
        flags = dict.fromkeys(config_grader.RULES["controls"], True)
        for checks in ({}, {next(iter(flags)): True}, {**flags, "zero_allowance": 1}):
            with self.subTest(checks=checks), patch.object(config_grader, "_controls", return_value=checks), self.assertRaises(ValueError):
                evaluate_config(family, choice)

    def test_owner_cohort_supplements_and_can_veto_while_artifacts_remain_sanitized(self):
        family = "workflow"
        candidate = propose(family, reproduce(family))
        text = "Explain the meaning of the time marker then within a paragraph."
        private = {"schema": 1, "cases": [{"family":family,"goal":text,"expected":"direct","id":"private-sample"}]}
        with TemporaryDirectory() as temp:
            path = Path(temp, "blind.json")
            path.write_text(json.dumps(private))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                evaluation_manifest(heldout_path=path)
            path.chmod(0o600)
            frozen = evaluation_manifest(heldout_path=path)
            report = evaluate_config(family, candidate, heldout_path=path)
            path.unlink()
        self.assertEqual(report, evaluate_config(family, candidate, frozen_manifest=frozen))
        self.assertEqual(report["verdict"], "regressed")
        self.assertEqual(len(report["regressions"]["private"]), 1)
        self.assertGreater(report["metrics"]["heldout"]["candidate_correct"], report["metrics"]["heldout"]["baseline_correct"])
        self.assertNotIn(text, encoded(report))
        self.assertNotIn("private-sample", encoded(report))
        for mutation in (lambda x: x["visible"]["cases"].pop(), lambda x: x["rules"].update(max_regressions=1),
                         lambda x: x.update(private=x["visible"]), lambda x: x.pop("mandatory")):
            data = json.loads(frozen)
            mutation(data)
            with self.assertRaises(ValueError):
                evaluate_config(family, candidate, frozen_manifest=encoded(data).encode())
        with self.assertRaises(ValueError):
            evaluate_config(family, candidate, frozen_manifest=frozen, heldout_path=path)

    def test_application_uses_selected_policy_per_call_and_keeps_original_default(self):
        async def exercise():
            runtime = AdaptiveRun(AgentRegistry.load(), Gateway.from_env({"MODEL_PROVIDER":"mock"}), None, EngineLimits())
            for family,mode,goal in (("workflow","auto","Read the findings, then assemble a short review."),
                                     ("routing","specialist","Calculate the median response time for the observers.")):
                candidate = propose(family, reproduce(family))
                async def prepare(**kwargs):
                    plan = await runtime.prepare(goal, [], mode, RunBudget(), lambda *args: None, **kwargs)
                    return plan.mode if family == "workflow" else plan.nodes[0].agent
                before = await prepare()
                incumbent = await prepare(planning_config=DEFAULT_CONFIG)
                after = await prepare(planning_config=candidate)
                self.assertNotEqual(after, incumbent)
                self.assertEqual(await prepare(), before)
        asyncio.run(exercise())
