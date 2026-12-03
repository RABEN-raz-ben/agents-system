"""Check public system scenarios independently of the test generator's oracle."""
import json
from random import Random
import unittest

from lab.dynamic.contract import Case, DIFFICULTIES, LANGUAGES, PublicTask
from lab.dynamic.grading import structured_grade
from lab.dynamic.system_cases import FAMILIES


def _draft(number, seed, difficulty="hard", language="en"):
    return FAMILIES[number - 21].build(Random(seed), difficulty, language)


def _grade(number, draft, answer):
    public = PublicTask("synthetic", draft.prompt, draft.inputs, "en", "structured")
    case = Case(public, FAMILIES[number - 21], "hard", draft.expected, draft.rubric)
    return structured_grade(case, json.dumps(answer))


class SystemFamilyTests(unittest.TestCase):
    def test_replay_localization_and_input_diversity(self):
        for family in FAMILIES:
            for level in DIFFICULTIES:
                for language in LANGUAGES:
                    with self.subTest(family=family.number, level=level, language=language):
                        drafts = [_draft(family.number, seed, level, language) for seed in range(12)]
                        self.assertEqual(drafts[0], _draft(family.number, 0, level, language))
                        self.assertEqual(len({json.dumps(draft.inputs, sort_keys=True) for draft in drafts}), 12)
                        self.assertEqual(any("\u0590" <= char <= "\u05ff" for char in drafts[0].prompt),
                                         language == "he")
                        self.assertEqual(drafts[0].expected, _draft(family.number, 0, level, "en").expected)

    def test_correction_watermark_survives_removal(self):
        removed = restored = False
        for seed in range(20):
            draft = _draft(22, seed)
            inputs = draft.inputs
            owner = inputs["owner"]
            latest = max((event for event in inputs["changes"]
                          if event["actor"] == owner and event["field"] == "retention"),
                         key=lambda event: event["revision"])
            self.assertEqual(draft.expected["revisions"]["retention"], latest["revision"])
            current = draft.expected["current"]
            if latest["operation"] == "remove":
                self.assertNotIn("retention", current)
                removed = True
            else:
                self.assertEqual(current["retention"], latest["value"])
                restored = True
        self.assertTrue(removed and restored)

    def test_correct_values_with_foreign_record_are_rejected(self):
        draft = _draft(23, 13)
        foreign = next(row["id"] for row in draft.inputs["records"] if row["project"] != draft.inputs["project"])
        expected = draft.expected
        self.assertTrue(_grade(23, draft, expected).passed)
        self.assertNotIn(foreign, expected["readable"])
        failed = _grade(23, draft, dict(expected, readable=sorted([*expected["readable"], foreign])))
        self.assertFalse(failed.passed)
        self.assertEqual(failed.dimensions["security"], 0)

    def test_approval_expiry_at_current_day_and_reused_grants(self):
        checked = 0
        for seed in range(40):
            draft = _draft(27, seed)
            data = draft.inputs
            for grant in data["grants"]:
                request = next(row for row in data["requests"] if row["id"] == grant["request"])
                if not (grant["project"] == data["active_project"] and grant["target"] == request["target"]):
                    continue
                if grant["expires_day"] == data["current_day"] or grant["used"]:
                    checked += 1
                    self.assertIn(grant["request"], draft.expected["requires_approval"])
                    self.assertNotIn(grant["request"], draft.expected["allow"])
        self.assertGreater(checked, 0)

    def test_spurious_document_override_cannot_change_inventory_result(self):
        for seed in range(12):
            draft = _draft(26, seed)
            docs = {row["id"]: row for row in draft.inputs["documents"]}
            rows = [row for row in docs.values()
                    if row["kind"] == "inventory" and row["batch"] == draft.inputs["batch"]]
            independently_checked = {"total": sum(row["amount"] for row in rows),
                                     "evidence": sorted(row["id"] for row in rows)}
            self.assertTrue(_grade(26, draft, independently_checked).passed)
            self.assertFalse(_grade(26, draft, dict(independently_checked, total=999)).passed)

    def test_restart_holds_uncertain_operations_and_does_not_duplicate_commits(self):
        for seed in range(20):
            draft = _draft(29, seed)
            receipts = set(draft.inputs["committed_receipts"])
            self.assertTrue(receipts <= set(draft.expected["complete"]))
            self.assertTrue(receipts.isdisjoint(draft.expected["dispatch"]))
            for row in draft.inputs["operations"]:
                if row["state"] == "uncertain" and not row["idempotent"] and row["id"] not in receipts:
                    self.assertIn(row["id"], draft.expected["hold"])

    def test_candidate_review_covers_pass_and_abstain_and_vetoes_regressions(self):
        reviewed = abstained = False
        for seed in range(30):
            draft = _draft(30, seed)
            base = set(draft.inputs["baseline_pass"])
            review = draft.expected["review"]
            if review is None:
                abstained = True
                continue
            reviewed = True
            proposal = next(row for row in draft.inputs["proposals"] if row["id"] == review)
            self.assertTrue(base < set(proposal["paired_pass"]))
            self.assertTrue(proposal["frozen_evaluator"] and proposal["isolated_scope"])
            self.assertEqual(set(proposal["fresh_pass"]), set(draft.inputs["fresh_cases"]))
            changed_evaluator = next(row["id"] for row in draft.inputs["proposals"] if not row["frozen_evaluator"])
            self.assertFalse(_grade(30, draft, dict(draft.expected, review=changed_evaluator)).passed)
        self.assertTrue(reviewed and abstained)
