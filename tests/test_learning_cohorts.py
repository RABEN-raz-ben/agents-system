"""Deterministic, scoped exploratory selection; ordinary cases go through the real generators."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
import json
import unittest

from lab.dynamic.cohort import digest
from relay_cluster.learning_cohorts import diagnostic_cases, diagnostic_manifest


def observations(family, language, outcomes, level="medium"):
    return [{"id": f"receipt-{family}-{language}-{i}", "family": family, "language": language,
             "difficulty": level, "passed": passed} for i, passed in enumerate(outcomes)]


class DiagnosticCohortTests(unittest.TestCase):
    def test_restart_replays_committed_public_tasks_and_trusted_oracles(self):
        settings = {"family_ids": (1, 2, 3, 4, 6, 7, 12, 21), "required_family": 12,
                    "observations": observations(6, "he", [False] * 4)}
        manifest = diagnostic_manifest("cohort-a", 6, **settings)
        self.assertEqual(manifest, diagnostic_manifest("cohort-a", 6, **settings))
        cases = diagnostic_cases(manifest)
        restored = json.loads(json.dumps(manifest))
        self.assertEqual(cases, diagnostic_cases(restored))
        self.assertEqual((cases[0].public.lane, cases[0].family.number), ("artifact", 12))
        self.assertEqual(len({c.public.id for c in cases}), 6)
        self.assertEqual(len({digest(c.public.inputs) for c in cases}), 6)
        restored["slots"][0]["adjustment_reason"] = "increase"
        with self.assertRaisesRegex(ValueError, "Invalid diagnostic manifest"):
            diagnostic_cases(restored)

    def test_reserved_collisions_retry_and_replay_without_the_original_reserved_set(self):
        settings = {"family_ids": (1, 2, 6, 7)}
        original = diagnostic_cases(diagnostic_manifest("cohort-a", 4, **settings))
        new = diagnostic_cases(diagnostic_manifest("cohort-a", 4, reserved_cases=original, **settings))
        self.assertFalse({c.public.id for c in new} & {c.public.id for c in original})
        self.assertFalse({digest(c.public.inputs) for c in new} & {digest(c.public.inputs) for c in original})
        case = original[0]
        for public in (replace(case.public, id="unique-id"), replace(case.public, inputs={"new": 1})):
            with self.subTest(public=public.id), self.assertRaisesRegex(ValueError, "Duplicate reserved"):
                diagnostic_manifest("cohort-a", 4, reserved_cases=[case, replace(case, public=public)], **settings)

    def test_cold_start_balances_languages_and_categories_and_preserves_exploration(self):
        pool = (1, 2, 3, 4, 6, 8, 21, 22, 25)
        slots = diagnostic_manifest("cohort-b", 6, family_ids=pool)["slots"]
        self.assertEqual(len(set(s["family"] for s in slots)), 6)
        self.assertEqual(Counter(s["language"] for s in slots), {"en": 3, "he": 3})
        self.assertEqual(Counter(s["category"] for s in slots), {"reasoning": 2, "research": 2, "memory_agents": 2})
        self.assertTrue(all(s["difficulty"] == "medium" and s["adjustment_reason"] == "cold_start" for s in slots))
        history = observations(6, "he", [False] * 4)
        targeted = diagnostic_manifest("cohort-b", 4, family_ids=pool, observations=history)["slots"]
        self.assertTrue(all(s["family_observations"] == 0 for s in targeted if s["selection_reason"] == "explore"))
        self.assertEqual(targeted[1]["family"], 6)
        self.assertEqual(targeted[1]["priority_evidence_ids"], [r["id"] for r in history[-3:]])
        self.assertEqual((targeted[1]["language"], targeted[1]["difficulty"]), ("he", "easy"))
        # A recent frontend change raises family 2 above weak single-failure evidence for 6.
        targeted = diagnostic_manifest("cohort-b", 4, family_ids=pool, observations=history[:1],
                                       changed_paths=["frontend/main.js"])["slots"]
        self.assertEqual(targeted[1]["family"], 2)

    def test_calibration_separates_languages_levels_and_clamps_at_the_limits(self):
        for starting_level, outcomes, level, reason in [
            ("easy", [False] * 3, "easy", "at_floor"),
            ("easy", [True] * 3, "medium", "increase"),
            ("hard", [False] * 3, "medium", "decrease"),
            ("hard", [True] * 3, "hard", "at_ceiling"),
            ("medium", [True, False, True], "medium", "hold"),
            ("medium", [True, True], "medium", "insufficient_evidence"),
        ]:
            with self.subTest(starting_level=starting_level, reason=reason):
                rows = observations(1, "he", outcomes, starting_level)
                unrelated = observations(2, "he", [True] * 6)
                manifest = diagnostic_manifest("languages", 2, family_ids=(1,), observations=rows + unrelated)
                en, he = sorted(manifest["slots"], key=lambda s: s["language"])
                self.assertEqual((he["difficulty"], he["adjustment_reason"]), (level, reason))
                self.assertEqual(he["evidence_ids"], [r["id"] for r in rows])
                self.assertEqual((en["difficulty"], en["adjustment_reason"], en["evidence_ids"]),
                                 ("medium", "cold_start", []))
        rows = observations(1, "en", [True] * 5)
        rows[-1]["difficulty"] = "hard"
        slots = diagnostic_manifest("levels", 2, family_ids=(1,), observations=rows)["slots"]
        english = next(s for s in slots if s["language"] == "en")
        self.assertEqual(english["evidence_ids"], [rows[-1]["id"]])
        self.assertEqual(english["adjustment_reason"], "insufficient_evidence")

    def test_duplicate_evidence_and_duplicate_cases_cannot_force_a_tier_change(self):
        rows = observations(1, "en", [True] * 2)
        rows[0]["case_id"] = rows[1]["case_id"] = "same-public-case"
        rows.append(deepcopy(rows[0]))
        slots = diagnostic_manifest("dedup", 2, family_ids=(1,), observations=rows)["slots"]
        english = next(s for s in slots if s["language"] == "en")
        self.assertEqual(english["evidence_ids"], [rows[0]["id"]])
        self.assertEqual(english["adjustment_reason"], "insufficient_evidence")

    def test_invalid_selection_fails_before_generation(self):
        for overrides in ({"count": 31}, {"seed": None}, {"family_ids": [1, 1]}, {"required_family": 2}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                diagnostic_manifest(**{"seed": "bounded", "count": 6, "family_ids": [1], **overrides})

    def test_approved_proposal_is_frozen_and_materialized_only_in_its_selected_slot(self):
        approved = {"id": "c" * 32, "descriptor": {"family": 2, "difficulty": "hard",
                                                   "variation": "ignored_draft"}}
        manifest = diagnostic_manifest("registered", 6, family_ids=(1, 2, 3, 4, 7, 12), required_family=12,
                                       approved=[approved])
        proposal_slot = manifest["slots"][1]
        self.assertEqual(proposal_slot["proposal"], approved)
        self.assertEqual(proposal_slot["adjustment_reason"], "approved_difficulty")
        approved["descriptor"]["difficulty"] = "easy"
        cases = diagnostic_cases(json.loads(json.dumps(manifest)))
        self.assertEqual(cases[1].difficulty, "hard")
        self.assertTrue(cases[1].public.id.startswith("p02-"))
        self.assertEqual(sum(case.public.id.startswith("p02-") for case in cases), 1)
        self.assertEqual(sum(case.public.lane == "artifact" for case in cases), 1)
