import json
from random import Random
import unittest

from lab.dynamic.contract import Case, DIFFICULTIES, PublicTask
from lab.dynamic.grading import structured_grade
from lab.dynamic.reasoning import FAMILIES as DECISIONS
from lab.dynamic.reasoning import _schedule_score
from lab.dynamic.research_cases import FAMILIES as RESEARCH


FAMILIES = {family.number: family for family in (*DECISIONS, *RESEARCH)}


def build(number, seed=0):
    family = FAMILIES[number]
    draft = family.build(Random(seed), "hard", "en")
    return Case(PublicTask("case", draft.prompt, draft.inputs, "en", family.lane), family, "hard",
                draft.expected, draft.rubric)


class FamilyOracleTests(unittest.TestCase):
    def test_replay_and_translation_preserve_task_while_difficulty_changes_it(self):
        for family in FAMILIES.values():
            variants = []
            for difficulty in DIFFICULTIES:
                with self.subTest(family=family.number, difficulty=difficulty):
                    english = family.build(Random(18), difficulty, "en")
                    hebrew = family.build(Random(18), difficulty, "he")
                    self.assertEqual(english, family.build(Random(18), difficulty, "en"))
                    self.assertEqual(english.inputs, hebrew.inputs)
                    self.assertEqual(english.expected, hebrew.expected)
                    self.assertRegex(hebrew.prompt, r"[\u0590-\u05ff]")
                    self.assertNotEqual(english.prompt, hebrew.prompt)
                    other = family.build(Random(19), difficulty, "en")
                    self.assertNotEqual(english.inputs, other.inputs)
                    variants.append(english.inputs)
            self.assertEqual(len({json.dumps(variant, sort_keys=True) for variant in variants}), 3)

    def test_finance_optimizes_integer_lots_and_rejects_correct_choice_with_false_profit(self):
        case = build(1)
        # Hand-check seed 0: one lot of offer-141 yields 135; two of offer-530 yield 65.
        answer = {"lots": {"offer-141": 1, "offer-494": 0, "offer-530": 2, "offer-876": 0, "offer-964": 0},
                  "profit": 200, "cash_spent": 150, "hours": 13}
        self.assertTrue(structured_grade(case, json.dumps(answer)).passed)
        self.assertFalse(structured_grade(case, json.dumps({**answer, "profit": 201})).passed)

    def test_shift_metamorphism_and_negative_constraints(self):
        workers = {"a": {"skills": ["x"], "hourly_cost": 2, "max_hours": 4}}
        setup = {"id": "setup", "start": 2, "duration": 2, "value": 5, "skill": "x", "prerequisites": []}
        followup = {**setup, "id": "followup", "start": 4, "value": 11, "prerequisites": ["setup"]}
        assign = ("a", "a")
        self.assertEqual(_schedule_score(assign, [setup, followup], workers, 8), (-16, 8, assign))
        shifted = [{**task, "start": task["start"] + 100} for task in (setup, followup)]
        self.assertEqual(_schedule_score(assign, shifted, workers, 8), (-16, 8, assign))
        self.assertIsNone(_schedule_score(assign, [setup, {**followup, "start": 3}], workers, 8))
        self.assertIsNone(_schedule_score(("", "a"), [setup, followup], workers, 8))
        self.assertIsNone(_schedule_score(assign, [setup, followup], workers, 7))

    def test_known_product_result_rejects_citation_of_future_stock(self):
        case = build(6)
        answer = {"item": "item-141", "total_cents": 13867,
                  "evidence": {"catalog": "catalog-0", "inventory": "inventory-0-1", "promotion": "promotion-0"}}
        self.assertTrue(structured_grade(case, json.dumps(answer)).passed)
        future = next(record for record in case.public.inputs["inventory"]
                      if record["item"] == answer["item"] and record["day"] > case.public.inputs["as_of_day"])
        wrong_citation = {**answer, "evidence": {**answer["evidence"], "inventory": future["source"]}}
        result = structured_grade(case, json.dumps(wrong_citation))
        self.assertFalse(result.passed)
        self.assertEqual(result.dimensions, {"correctness": 1, "grounding": 0})

    def test_syndication_and_estimates_cannot_produce_a_verified_fact(self):
        insufficient = build(8, 1)
        answer = {"verdict": "insufficient", "supports": ["correction"], "refutes": []}
        self.assertTrue(structured_grade(insufficient, json.dumps(answer)).passed)
        duplicate_origin = {**answer, "verdict": "supported", "supports": ["correction", "syndicated"]}
        self.assertFalse(structured_grade(insufficient, json.dumps(duplicate_origin)).passed)

        mixed = build(10)
        guessed = {**mixed.expected, "totals": {**mixed.expected["totals"], "visits": 500}}
        self.assertIsNone(mixed.expected["totals"]["visits"])
        self.assertEqual(mixed.expected["totals"]["completed"], 900)
        self.assertFalse(structured_grade(mixed, json.dumps(guessed)).passed)

    def test_samples_include_both_positive_and_inconclusive_research(self):
        selectors = {6: lambda answer: answer["item"] is not None,
                     7: lambda answer: answer["version"] is not None,
                     8: lambda answer: answer["verdict"] in ("supported", "refuted"),
                     9: lambda answer: answer["net_total"] > 0,
                     10: lambda answer: any(value is not None for value in answer["totals"].values())}
        for number, selector in selectors.items():
            with self.subTest(family=number):
                positives = sum(selector(build(number, seed).expected) for seed in range(40))
                self.assertGreaterEqual(positives, 6)
                self.assertLessEqual(positives, 34)
