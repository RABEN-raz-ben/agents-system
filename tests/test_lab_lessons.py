"""Lessons are reconstructed from completed, bound, paired observations in the private ledger."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from automation.lab_intents import DEFAULT_LIMITS
from lab.general import run_general
from lab.lessons import verified_lessons
from lab.state import LabLedger, encoded, identity, stamp


class VerifiedLessonsTests(unittest.TestCase):
    def test_persistent_project_window_regression_and_reviewable_setting(self):
        with TemporaryDirectory() as temp:
            home = Path(temp) / "lab"
            # Private control text and its identifier must stay out of the reusable projection.
            private_id = "historian-private-control"
            private_goal = "Describe what historians mean by the word then in a single sentence."
            cohort = Path(temp) / "control.json"
            cohort.write_text(json.dumps({"schema": 1, "cases": [
                {"family": "workflow", "id": private_id, "goal": private_goal, "expected": "direct"}]}))
            cohort.chmod(0o600)
            ref = "9" * 32
            observation = {"version": 1, "rows": [{"ref": ref, "source": "conversation", "status": "failed",
                           "signals": ["invalid_plan"], "provenance": "unattributed", "check": None}]}
            envelope = {"version": 2, "id": "8" * 32, "schedule_id": "7" * 32, "profile": "controlled-improvement",
                        "project": "private-project", "issued_at": stamp(), "failure_signals": {},
                        "limits": DEFAULT_LIMITS, "observations": observation}
            with LabLedger(home) as ledger:
                self.assertTrue(ledger.queue(envelope))
                outcome = run_general(ledger, request=ledger.take({"controlled-improvement"}), heldout_path=cohort)
            cohort.unlink()
            command = [sys.executable, "-m", "lab", "--home", str(home), "status", "--verified-lessons"]
            rows = json.loads(subprocess.check_output(command, text=True))
            self.assertEqual([r["family"] for r in rows], ["workflow", "routing"])
            workflow, routing = rows
            self.assertEqual(workflow["decision"], "retain_baseline")
            self.assertEqual(workflow["paired_results"]["private"], {"total": 1, "baseline_correct": 1,
                             "candidate_correct": 0, "net_gain": -1, "retained_correct": 0, "regressions": 1})
            self.assertEqual(routing["decision"], "candidate_for_review")
            score = routing["paired_results"]["heldout"]
            self.assertGreater(score["net_gain"], 0)
            self.assertEqual(score["retained_correct"], score["baseline_correct"])
            self.assertEqual(routing["setting"]["name"], "keyword_boundary_weight")
            self.assertNotEqual(routing["setting"]["baseline"], routing["setting"]["candidate"])
            for row in rows:
                self.assertEqual(row["evidence"]["run_id"], outcome["run_id"])
                self.assertEqual(row["evidence"]["observation_window_sha256"], identity(observation))
                self.assertEqual(row["evidence"]["sampled_outcomes"], 1)
                self.assertGreater(row["reproduced_probe_failures"], 0)
                self.assertEqual(row["scope"], "registered planner tasks")
            for excluded in (ref, private_id, private_goal, "private-project", envelope["id"], envelope["schedule_id"]):
                self.assertNotIn(excluded, encoded(rows))
            self.assertEqual(json.loads(subprocess.check_output(command + ["--family", "routing"], text=True)), [routing])
            with LabLedger(home) as ledger:
                self.assertEqual(verified_lessons(ledger, limit=1), [workflow])
                for values in ({"family": "unknown"}, {"limit": True}, {"limit": 101}):
                    with self.assertRaises(ValueError):
                        verified_lessons(ledger, **values)
                ledger.db.execute("UPDATE requests SET envelope=?", (encoded(dict(envelope, observations={"version": 1, "rows": []})),))
                with self.assertRaisesRegex(ValueError, "receipt"):
                    verified_lessons(ledger)

    def test_privately_changed_evaluation_or_hypothesis_cannot_supply_advice(self):
        with TemporaryDirectory() as home, LabLedger(home) as ledger:
            run = run_general(ledger)["run_id"]
            self.assertEqual(verified_lessons(ledger)[0]["evidence"]["sampled_outcomes"], 0)
            for step, field in (("evaluate", "private_prompt"), ("hypothesis", "cause")):
                with self.subTest(step=step):
                    original = ledger.db.execute("SELECT evidence FROM checkpoints WHERE run_id=? AND step=?",
                                                  (run, step)).fetchone()[0]
                    changed = json.loads(original)
                    changed["routing"][field] = "untrusted free text"
                    if step == "evaluate":
                        grade = changed["routing"]
                        grade["evidence_sha256"] = identity({k: v for k, v in grade.items() if k != "evidence_sha256"})
                    ledger.db.execute("UPDATE checkpoints SET evidence=? WHERE run_id=? AND step=?", (encoded(changed), run, step))
                    with self.assertRaisesRegex(ValueError, "receipt"):
                        verified_lessons(ledger, "routing")
                    ledger.db.execute("UPDATE checkpoints SET evidence=? WHERE run_id=? AND step=?", (original, run, step))
