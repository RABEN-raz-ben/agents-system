import asyncio
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lab.dynamic.cohort import coverage, digest, generate
from lab.dynamic.contract import AdapterUnavailable
from lab.dynamic.dashboard import export
from lab.dynamic.grading import harness_controls, structured_grade
from lab.dynamic.protected import load_manifest, packet, score_packet
from lab.dynamic.results import metrics, paired
from lab.dynamic.runner import KIND, Limits, evaluate
from lab.state import LabLedger


REVISION = {"sha": "1" * 40, "dirty": False}


class GeneratorTests(unittest.TestCase):
    def test_reproducibility_diversity_and_balanced_release(self):
        release = generate("release", "test-release")
        sample = coverage(release)
        self.assertEqual(set(sample["family"].values()), {10})
        self.assertEqual(set(sample["language"].values()), {150})
        self.assertEqual(set(sample["difficulty"].values()), {100})
        self.assertEqual(len({digest(case.public.inputs) for case in release}), 300)
        self.assertEqual(release, generate("release", "test-release"))
        self.assertFalse({c.public.id for c in release} & {c.public.id for c in generate("release", "other")})

    def test_pr_reuses_targeted_selection_even_when_signals_change(self):
        cohort = generate("pr", "pr-seed", changed_paths=("memory/conversations.py",), failures={21: 3})
        self.assertIn(21, {case.family.number for case in cohort})
        self.assertGreaterEqual(len({case.family.category for case in cohort}), 5)
        self.assertEqual(cohort, generate("pr", "pr-seed", selection=[case.family.number for case in cohort]))
        with self.assertRaises(ValueError):
            generate("pr", "pr-seed", selection=[1] * 7)


class GradeTests(unittest.TestCase):
    def test_partial_types_and_contradictions_never_pass(self):
        cases = generate("standard", "grade")
        for case in cases:
            if case.public.lane == "structured":
                with self.subTest(case=case.public.id):
                    self.assertTrue(harness_controls(case))
        case = next(c for c in cases if c.family.number == 1)
        wrong = {key: str(value) for key, value in case.expected.items()}
        self.assertFalse(structured_grade(case, json.dumps(wrong)).passed)
        self.assertFalse(structured_grade(case, '{"answer":1e999999}').passed)

    def test_failed_work_remains_in_denominator(self):
        template = {"seconds": 1, "calls": 1, "tokens": 12, "cost_usd": 0, "dimensions": {}}
        rows = [dict(template, outcome=outcome)
                for outcome in ("pass", "timeout", "budget", "error", "interrupted", "blocked", "undecidable")]
        report = metrics(rows)
        self.assertEqual((report["sample"], report["scored"], report["success_rate"]), (7, 5, .2))
        self.assertEqual(report["calls"], 7)
        self.assertGreater(report["wilson_95"][1], .2)


class PairedComparisonTests(unittest.TestCase):
    def receipt(self, config, *observations):
        inputs = dict.fromkeys(("cohort", "oracle_commitment", "generator", "evaluator",
                                "budget", "evidence", "constraints"), "same")
        inputs["config"] = config
        rows = [{"id": case_id, "outcome": outcome, "seconds": 1, "calls": 1,
                 "tokens": 12, "cost_usd": 0, "dimensions": {}}
                for case_id, outcome in observations]
        return {"inputs": inputs, "rows": rows}

    def test_duplicate_candidate_cannot_hide_a_regression(self):
        before = self.receipt("baseline", ("a", "pass"))
        after = self.receipt("candidate", ("a", "fail"), ("a", "pass"))
        with self.assertRaisesRegex(ValueError, "duplicate candidate case ID"):
            paired(before, after)

    def test_duplicate_baseline_is_rejected_even_when_candidate_matches(self):
        before = self.receipt("baseline", ("a", "pass"), ("a", "fail"))
        after = self.receipt("candidate", ("a", "fail"))
        with self.assertRaisesRegex(ValueError, "duplicate baseline case ID"):
            paired(before, after)

    def test_unique_pairs_keep_regressions_gains_and_unpaired_cases(self):
        before = self.receipt("baseline", ("a", "pass"), ("b", "fail"), ("c", "pass"))
        after = self.receipt("candidate", ("c", "blocked"), ("b", "pass"), ("a", "fail"))
        result = paired(before, after)
        self.assertEqual((result["paired"], result["unpaired"]), (2, 1))
        self.assertEqual(result["regressions"], ["a"])
        self.assertEqual(result["gains"], ["b"])


class EvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def test_packet_boundary_and_operational_failures(self):
        cases = generate("quick", "boundary", family_ids=(1,))
        expected = {case.public.id: case.expected for case in cases}
        seen = []
        async def contestant(task, budget):
            self.assertEqual(set(asdict(task)), {"id", "lane", "prompt", "inputs", "language"})
            seen.append(task.id)
            if len(seen) == 2:
                raise TimeoutError
            if len(seen) == 3:
                raise AdapterUnavailable("transport_fixture_missing")
            if len(seen) == 4:
                budget.input_tokens = budget.max_tokens + 1
            return json.dumps(expected[task.id])
        with TemporaryDirectory() as tmp, LabLedger(Path(tmp) / "state") as ledger:
            result = await evaluate(ledger, cases, profile="quick", seed="boundary", limits=Limits(),
                                    config={"mode": "model"}, solve=contestant, evidence="transport_fixture",
                                    git_revision=REVISION)
        self.assertEqual(result["metrics"]["overall"]["outcomes"],
                         {"pass": 3, "timeout": 1, "blocked": 1, "budget": 1})
        self.assertEqual(result["metrics"]["overall"]["success_rate"], .6)
        self.assertIsNone(result["diagnostics"])

    async def test_repeatable_resume_and_projection(self):
        cases = generate("quick", "pause", family_ids=(1,))
        with TemporaryDirectory() as tmp, LabLedger(Path(tmp) / "state") as ledger:
            arguments = dict(profile="quick", seed="pause", limits=Limits(), config={"mode": "controls"},
                             git_revision=REVISION)
            first = await evaluate(ledger, cases, pause_after=2, **arguments)
            self.assertEqual(first["state"], "paused")
            final = await evaluate(ledger, cases, resume=first["run_id"], **arguments)
            self.assertEqual(final["rows"][:2], first["rows"])
            other = await evaluate(ledger, cases, **arguments)
            comparison = paired(final, other)
            self.assertEqual(comparison["paired"], 6)
            self.assertEqual(comparison["regressions"], [])
            self.assertEqual(comparison["gains"], [])
            with self.assertRaises(ValueError):
                await evaluate(ledger, cases, resume=first["run_id"], **arguments)
            destination = Path(tmp) / "web.json"
            self.assertEqual(export(ledger, destination), {"runs": 3})
            contents = destination.read_text()
            self.assertNotIn(cases[0].public.prompt, contents)
            self.assertNotIn("expected", contents)
            self.assertNotIn("rubric", contents)

    async def test_restart_does_not_duplicate_uncertain_attempt(self):
        cases = generate("quick", "restart", family_ids=(1,))
        arguments = dict(profile="quick", seed="restart", limits=Limits(), config={"mode": "controls"},
                         git_revision=REVISION)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "state"
            async def stop(task, budget):
                raise asyncio.CancelledError
            with LabLedger(path) as ledger:
                with self.assertRaises(asyncio.CancelledError):
                    await evaluate(ledger, cases, solve=stop, **arguments)
                old = ledger.history()[0]["id"]
            with LabLedger(path) as ledger:
                self.assertEqual(ledger.inspect(old)["status"], "interrupted")
                result = await evaluate(ledger, cases, resume=old, **arguments)
            self.assertEqual(result["rows"][0]["outcome"], "interrupted")
            self.assertEqual(result["rows"][0]["uncertain_calls"], 1)
            self.assertEqual(result["metrics"]["overall"]["scored"], 6)

    async def test_reviewed_schedule_runs_once_without_model_or_network(self):
        from lab.dynamic.cli import scheduled
        from lab.state import stamp
        with TemporaryDirectory() as tmp, LabLedger(Path(tmp) / "state") as ledger:
            receipts = []
            for idx in ("1", "2"):
                envelope = {"version": 1, "id": idx * 32, "profile": "dynamic-standard", "project": "default",
                            "schedule_id": "3" * 32, "issued_at": stamp(), "failure_signals": {}}
                ledger.queue(envelope)
                request = ledger.take(("dynamic-standard",))
                receipts.append(await scheduled(ledger, envelope["profile"], request))
            self.assertEqual(receipts[0]["metrics"]["overall"]["calls"], 0)
            self.assertEqual(receipts[0]["metrics"]["overall"]["sample"], 30)
            self.assertEqual(receipts[1]["reason"], "scheduled_slot_already_run")
            self.assertEqual(len([row for row in ledger.history() if row["kind"] == KIND]), 1)
            with self.assertRaises(PermissionError):
                await evaluate(ledger, generate("quick", "denied"), profile="quick", seed="denied",
                               limits=Limits(), config={}, solve=object(), request=envelope["id"])


class ProtectedExchangeTests(unittest.TestCase):
    def test_manifest_commitment_scope_and_packet(self):
        task = {"id": "novel-structure", "language": "en", "difficulty": "hard", "prompt": "Return its invariant",
                "inputs": {"public": "records only"}, "expected": {"invariant": "operator-only-sentinel"},
                "rubric": {"invariant": "correctness"}}
        manifest = {"version": 1, "cohort_nonce": "a" * 32, "tasks": [task]}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps(manifest))
            path.chmod(0o600)
            with self.assertRaises(PermissionError):
                load_manifest(path, digest(manifest), repo=tmp)
            with self.assertRaises(ValueError):
                load_manifest(path, "0" * 64)
            cases = load_manifest(path, digest(manifest))
            public = packet(cases)
            self.assertNotIn("operator-only-sentinel", json.dumps(public))
            self.assertNotIn("rubric", json.dumps(public))
            submission = Path(tmp) / "reply.json"
            submission.write_text(json.dumps({"packet": public["packet"], "answers": {}}))
            skipped = score_packet(cases, submission)
            self.assertEqual(skipped["passed"], 0)
            submission.write_text(json.dumps({"packet": public["packet"],
                                              "answers": {task["id"]: json.dumps(task["expected"])}}))
            self.assertEqual(score_packet(cases, submission)["passed"], 1)
            path.chmod(0o644)
            with self.assertRaises(PermissionError):
                load_manifest(path, digest(manifest))
