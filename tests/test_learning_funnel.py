"""Registered synthetic evaluations and reserve-only resource limits."""

import unittest

from lab.dynamic.adapters import public_prompt
from lab.dynamic.cohort import digest
from relay_cluster.db import ClusterError
from relay_cluster.learning_protocol import (
    DEFAULT,
    STEPS,
    TOKENS,
    adaptive_proposals,
    baseline_for_profile,
    batch,
    compare,
    experiment_stages,
    experiment_steps,
    grade_batch,
    new_plan,
    profile_limits,
    selection_signal,
    stages,
    variant,
    work_limits,
)


class LearningFunnelTests(unittest.TestCase):
    def setUp(self):
        self.experiment = {
            "id": "study",
            "model_digest": "sha256:" + "a" * 64,
            "baseline": DEFAULT,
            "candidate": variant("model"),
            "plan": new_plan(funnel=True),
        }

    def scores(self, *, pairs=None, gains=0, regressions=0, security_loss=False, fresh_gains=None):
        steps = experiment_steps(self.experiment)
        batches = []
        for step, (stage, arm, offset) in enumerate(steps[:None if pairs is None else pairs * 2]):
            is_baseline = arm == "baseline"
            stage_gains = fresh_gains if stage == "fresh" and fresh_gains is not None else gains
            passed = stage == "regressions" or (offset >= stage_gains if is_baseline else offset >= regressions)
            scores = [{
                "id": f"{stage}-{offset}",
                "passed": passed,
                "security": 0 if security_loss and not is_baseline else 1,
                "outcome": "answered",
                "tokens": 400 if not is_baseline else 1800,
                "elapsed_ms": 100,
                "calls": 1,
                "mode": "dynamic" if is_baseline else "model",
            }]
            batches.append({"step": step, "result": {"scores": scores}})
        return batches

    def test_disjoint_cohorts_and_attempt_limits_are_frozen_for_both_arms(self):
        names = experiment_stages(self.experiment)
        groups = [{digest(case.public.inputs) for case in stages(self.experiment["plan"], name)} for name in names]
        self.assertEqual(names, ("exploratory", "development", "fresh", "regressions"))
        self.assertEqual([len(group) for group in groups], [6, 30, 30, 6])
        self.assertEqual(len(set.union(*groups)), 72)
        steps = experiment_steps(self.experiment)
        self.assertEqual(len(steps), len(STEPS) + 12)
        self.assertTrue(all(work_limits(self.experiment, i) == work_limits(self.experiment, i + 1)
                            for i in range(0, len(steps), 2)))
        old_twelve_reservations = TOKENS * 12
        new_twelve_reservations = sum(work_limits(self.experiment, i).tokens for i in range(12))
        self.assertEqual((old_twelve_reservations, new_twelve_reservations), (144_000, 72_000))

    def test_eco_scope_can_complete_an_exploratory_study_at_lower_limits(self):
        self.experiment["plan"] = new_plan(funnel=True, profile="light")
        self.assertEqual(baseline_for_profile("light"), variant("direct"))
        limits = profile_limits("light", exploratory=True)
        self.assertEqual((limits.tokens, limits.seconds, limits.context_tokens), (4500, 30, 4096))
        for index in range(12):
            payload, cases = batch(self.experiment, index)
            self.assertEqual(payload["governor"], {"profile": "light", "idle_only": True, "context_tokens": 4096})
            self.assertLess(len(public_prompt(cases[0].public).encode()) + 1500, limits.context_tokens)
        result = compare(self.scores(pairs=6, gains=6), self.experiment, partial=True)
        self.assertEqual(result[:2], ("inconclusive", "eco_screen_complete"))
        self.assertEqual(result[2]["development"]["paired"], 0)

    def test_screening_rejects_regression_and_records_no_signal_without_promoting(self):
        zero = compare(self.scores(pairs=6), self.experiment, partial=True)
        self.assertEqual(zero[:2], ("inconclusive", "screen_no_signal"))
        promising = compare(self.scores(pairs=6, gains=6), self.experiment, partial=True)
        self.assertEqual(promising[:2], (None, None))
        self.assertEqual(promising[2]["exploratory"]["gains"], 6)
        regression = compare(self.scores(pairs=1, regressions=1), self.experiment, partial=True)
        self.assertEqual(regression[:2], ("rejected", "regression"))
        unsafe = compare(self.scores(pairs=1, gains=1, security_loss=True), self.experiment, partial=True)
        self.assertEqual(unsafe[:2], ("rejected", "regression"))

    def test_full_gates_remain_mandatory_for_a_promising_screen(self):
        weak_development = compare(self.scores(pairs=36, gains=7), self.experiment, partial=True)
        self.assertEqual(weak_development[:2], ("inconclusive", "development_gate_not_met"))
        weak_fresh = compare(self.scores(gains=8, fresh_gains=7), self.experiment)
        self.assertEqual(weak_fresh[:2], ("inconclusive", "benefit_not_established"))
        complete = compare(self.scores(gains=8), self.experiment)
        self.assertEqual(complete[:2], ("reviewable", "repeatable_quality_gain"))
        self.assertEqual(complete[2]["regressions"]["candidate_passed"], 6)

    def test_receipt_cannot_claim_over_cap_or_accept_changed_comparison_envelope(self):
        payload, cases = batch(self.experiment, 0)
        task = {"payload": payload, "selected_model": {"digest": self.experiment["model_digest"]},
                "max_tokens": 6000, "timeout_seconds": 35, "requirements": {"context_tokens": 8192}}
        result = {"protocol": 1, "experiment_id": self.experiment["id"], "cohort_digest": payload["cohort_digest"],
                  "model_digest": self.experiment["model_digest"], "cases": [
                      {"id": cases[0].public.id, "status": "answered", "answer": "{}", "tokens": 6000,
                       "calls": 1, "elapsed_ms": 100, "mode": "dynamic"}]}
        self.assertEqual(grade_batch(self.experiment, 0, task, result)["scores"][0]["tokens"], 6000)
        result["cases"][0]["tokens"] += 1
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            grade_batch(self.experiment, 0, task, result)
        result["cases"][0]["tokens"] -= 1
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            grade_batch(self.experiment, 0, {**task, "max_tokens": TOKENS}, result)

    def test_selection_uses_matched_baseline_history_and_avoids_failed_candidates(self):
        baseline = baseline_for_profile("balanced")
        first = adaptive_proposals(baseline, [], profile="balanced")
        self.assertEqual(first[0][2], variant("model"))
        _, _, metrics = compare(self.scores(pairs=6, gains=6), self.experiment, partial=True)
        history = [{"baseline": baseline, "candidate": variant("specialist"), "metrics": metrics}]
        self.assertEqual(selection_signal(history), "quality_misses")
        ranked = adaptive_proposals(baseline, history, profile="balanced")
        self.assertEqual(ranked[0][0], "reasoning_planning")
        self.assertEqual(ranked[0][2]["settings"]["max_agents"], 4)
        self.assertNotIn(variant("specialist"), [item[2] for item in ranked])
        unmatched = adaptive_proposals(DEFAULT, history, profile="balanced")
        self.assertEqual(unmatched[0][2], variant("model"))
