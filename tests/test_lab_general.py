import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from datetime import UTC, datetime
from lab import config_worker
from lab.general import DEFAULT_LIMITS, run_general, validate_limits, verified_config_candidate
from lab.state import LabLedger


def envelope(signals):
    return {"version": 2, "id": "6"*32, "project": "default", "schedule_id": "7"*32,
            "profile": "controlled-improvement", "issued_at": datetime.now(UTC).isoformat(), "failure_signals": {},
            "limits": dict(DEFAULT_LIMITS, max_candidates=1), "observations": {"version": 1, "rows": [
                {"ref": "a"*32, "source": "conversation", "status": "failed", "provenance": "unattributed",
                 "signals": signals, "check": None}]}}


class GeneralCycleTests(unittest.TestCase):
    def test_unavailable_address_space_limit_stops_evaluation(self):
        with patch.object(sys, "argv", ["worker", "generate", "10"]), \
             patch.object(sys, "platform", "darwin"), patch.object(config_worker.resource, "setrlimit"):
            code = config_worker.main()
        self.assertEqual(code, config_worker.LIMIT_UNAVAILABLE)
        with TemporaryDirectory() as home, LabLedger(Path(home)) as lab:
            with patch("lab.general.subprocess.run", return_value=subprocess.CompletedProcess([], code)):
                with self.assertRaisesRegex(RuntimeError, "512 MiB address-space limit"):
                    run_general(lab)
            self.assertEqual(lab.history()[0]["status"], "failed")
            self.assertFalse(lab.champions())

    def test_public_cli_compares_two_isolated_candidates_and_keeps_bound_history(self):
        with TemporaryDirectory() as home:
            command = [sys.executable, "-m", "lab", "--home", home]
            def cli(*args):
                return json.loads(subprocess.check_output([*command, *args], text=True))
            report = cli("investigate")
            self.assertEqual([c["kind"] for c in report["candidates"]], ["workflow","routing"])
            rejected, eligible = report["candidates"]
            self.assertEqual(rejected["verdict"], "regressed")
            self.assertGreater(rejected["regressions"], 0)
            self.assertEqual(eligible["verdict"], "qualified_for_review")
            self.assertGreater(eligible["candidate"], eligible["baseline"])
            self.assertEqual(eligible["regressions"], 0)
            run = cli("status", "--run", report["run_id"])
            self.assertEqual([s["step"] for s in run["checkpoints"]],
                             ["observe","reproduce","hypothesis","candidate","evaluate","compare","report","request-review"])
            self.assertEqual(len(cli("status", "--champions")), 2)
            self.assertEqual(len(cli("status", "--learnings")), 1)
            with LabLedger(Path(home)) as lab:
                first = eligible["id"]
                with patch("lab.general.skill_pin", return_value={"version": 2}):
                    with self.assertRaisesRegex(ValueError, "improvement skill changed"):
                        verified_config_candidate(lab, report["run_id"], first)
                bound = verified_config_candidate(lab, report["run_id"], first)
                self.assertEqual(bound["evaluation"]["candidate_sha256"], first)
                with self.assertRaises(ValueError):
                    verified_config_candidate(lab, report["run_id"], "3"*64)
                lab.db.execute("UPDATE datasets SET source=?", (b"{}",))
                with self.assertRaisesRegex(ValueError,"comparison"):
                    verified_config_candidate(lab, report["run_id"], first)

    def test_unrelated_task_failures_do_not_fabricate_causal_experiments(self):
        with TemporaryDirectory() as home, LabLedger(Path(home)) as lab:
            request = envelope(["index_timeout"])
            self.assertTrue(lab.queue(request))
            dispatched = lab.take({"controlled-improvement"})
            report = run_general(lab, request=dispatched)
            self.assertEqual(report["verdict"],"inconclusive")
            self.assertTrue(report["unmapped_incidents"])
            self.assertEqual(report["candidates"], [])
            self.assertEqual(lab.learning_history(), [])
            self.assertFalse(lab.queue(request))
            self.assertIsNone(lab.take({"controlled-improvement"}))

    def test_missing_tool_is_diagnosed_without_creating_a_routing_candidate(self):
        with TemporaryDirectory() as home, LabLedger(Path(home)) as lab:
            lab.queue(envelope(["tool_unavailable"]))
            request = lab.take({"controlled-improvement"})
            with patch("lab.general._worker", side_effect=AssertionError("unjustified trial")):
                report = run_general(lab, request=request)
            self.assertEqual(report["skill"]["slug"], "controlled-self-improvement")
            self.assertEqual(report["candidates"], [])
            self.assertEqual(report["verdict"], "inconclusive")

    def test_expired_unmapped_project_research_never_reports_a_completed_run(self):
        with TemporaryDirectory() as home, LabLedger(Path(home)) as lab:
            request = envelope(["index_timeout"])
            lab.queue(request)
            with self.assertRaises(TimeoutError):
                run_general(lab, request=lab.take({"controlled-improvement"}),
                            started=monotonic() - request["limits"]["wall_seconds"] - 1)
            self.assertEqual(lab.history()[0]["status"], "failed")
            self.assertFalse(lab.learning_history())

    def test_project_triage_only_launches_matching_trials_with_both_owners_limits(self):
        with TemporaryDirectory() as home, LabLedger(Path(home)) as lab:
            request = envelope(["invalid_plan"])
            request["limits"]["max_candidates"] = 2
            lab.queue(request)
            report = run_general(lab, request=lab.take({"controlled-improvement"}),
                                 limits=dict(DEFAULT_LIMITS, max_candidates=1))
            self.assertEqual([row["kind"] for row in report["candidates"]], ["workflow"])
            self.assertEqual(report["verdict"], "regressed")
            self.assertEqual(len(lab.learning_history()), 1)
            self.assertNotIn("request-review", [s["step"] for s in lab.inspect(report["run_id"])["checkpoints"]])

    def test_limits_are_enforced_and_expired_runs_do_not_publish_candidates(self):
        for change in ({"cpu_seconds": 0}, {"wall_seconds": 121}, {"max_candidates": True},
                       {"max_cost_usd": 1}, {"allow_network": True}):
            with self.assertRaises(ValueError):
                validate_limits(dict(DEFAULT_LIMITS, **change))
        with TemporaryDirectory() as home, LabLedger(Path(home)) as lab:
            with patch("lab.general.subprocess.run", side_effect=subprocess.TimeoutExpired("trial",1)):
                with self.assertRaises(TimeoutError):
                    run_general(lab)
            self.assertEqual(lab.history()[0]["status"], "failed")
            self.assertEqual(lab.learning_history(), [])
            self.assertEqual(lab.champions(), [])
