"""Regrade real candidates and verify exact owner-reviewed private staging transitions."""

import copy
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agents import AgentRegistry
from lab.config_experiments import evaluate_config, observe
from lab.config_release import apply_config_release, config_stage_status, review_config_release
from lab.general import run_general, verified_config_candidate
from lab.state import LabLedger, encoded, identity
from orchestration.improvement_policy import DEFAULT_CONFIG, config_digest


class ConfigurationRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.lab = self.enterContext(LabLedger(self.directory / "lab"))
        self.run = run_general(self.lab)
        routing = next(c for c in self.run["candidates"] if c["kind"] == "routing")
        self.assertEqual(routing["verdict"], "qualified_for_review")
        self.arguments = (self.lab, self.run["run_id"], routing["id"])
        self.version = "1.3.0-lab"

    def review(self, *, rollback=False):
        return review_config_release(*self.arguments, version=self.version, rollback=rollback)

    def apply(self, approval, *, rollback=False):
        return apply_config_release(*self.arguments, version=self.version, approval=approval, rollback=rollback)

    def test_private_rehearsal_installs_and_restores_exact_bytes_with_distinct_one_use_reviews(self):
        production = self.directory / "independent-config.json"
        production.write_text('{"production":true}')
        initial = config_stage_status(self.lab)
        self.assertEqual(initial["config"], DEFAULT_CONFIG)
        self.assertEqual(initial["generation"], 0)
        registry = AgentRegistry.load()
        goal = "Plan a backup for a directory of codebooks."
        self.assertEqual(observe("routing", goal, initial["config"], registry), "software_engineer")
        original = encoded(initial["config"]).encode()
        self.assertEqual(initial["config_sha256"], sha256(original).hexdigest())
        first, stale = self.review(), self.review()
        self.assertEqual(config_stage_status(self.lab), initial)
        self.assertNotEqual(first["approval"], stale["approval"])
        with self.assertRaises(PermissionError):
            self.apply("a" * 64)
        with self.assertRaises(PermissionError):
            apply_config_release(*self.arguments, version="1.3.1", approval=first["approval"])
        with self.assertRaises(PermissionError):
            self.apply(first["approval"], rollback=True)
        installed = self.apply(first["approval"])
        status = config_stage_status(self.lab)
        expected = verified_config_candidate(*self.arguments)["candidate"]
        persisted = json.loads((self.lab.home / "configuration-stage" / "state.json").read_bytes())
        self.assertEqual(persisted["config"], expected)
        self.assertEqual(status["config"], expected)
        self.assertEqual(observe("routing", goal, persisted["config"], registry), "devops")
        self.assertEqual((installed["applied_generation"], status["version"], status["config_sha256"]),
                         (1, self.version, self.arguments[2]))
        for wrong in (first["approval"], stale["approval"]):
            with self.assertRaises(PermissionError):
                self.apply(wrong, rollback=True)
        archive = self.lab.home / "configuration-stage" / "incumbent.json"
        self.assertEqual(archive.read_bytes(), original)
        with patch("lab.config_release.evaluate_config", side_effect=ValueError("future grading rule")), patch(
                "lab.config_release.DEFAULT_CONFIG", dict(DEFAULT_CONFIG, ordered_min_chars=200)):
            rollback = self.review(rollback=True)
            self.assertEqual(rollback["before_sha256"], installed["after_sha256"])
            self.assertEqual(rollback["after_sha256"], installed["before_sha256"])
            archive.write_bytes(encoded(dict(DEFAULT_CONFIG, ordered_min_chars=199)).encode())
            with self.assertRaises(ValueError):
                self.apply(rollback["approval"], rollback=True)
            archive.write_bytes(original)
            self.apply(rollback["approval"], rollback=True)
            self.assertEqual(config_stage_status(self.lab)["config"], initial["config"])
            with self.assertRaisesRegex(ValueError, "future grading rule"):
                self.review()
        restored = config_stage_status(self.lab)
        self.assertEqual((restored["generation"], restored["version"], restored["release"]), (2, "incumbent", None))
        self.assertEqual(encoded(restored["config"]).encode(), original)
        self.assertEqual(observe("routing", goal, restored["config"], registry), "software_engineer")
        self.assertEqual(production.read_text(), '{"production":true}')
        with self.assertRaises(PermissionError):
            self.apply(first["approval"])
        # Even different content that also passes all independent gates cannot take an installed release's name.
        alternate = copy.deepcopy(verified_config_candidate(*self.arguments))
        alternate["candidate"]["keyword_boundary_weight"] += 1
        alternate["evaluation"] = evaluate_config("routing", alternate["candidate"], incumbent=alternate["baseline"],
                                                  frozen_manifest=alternate["manifest"])
        self.assertTrue(alternate["evaluation"]["passed"])
        with patch("lab.config_release.verified_config_candidate", return_value=alternate), self.assertRaisesRegex(
                PermissionError, "different configuration"):
            review_config_release(self.lab, self.run["run_id"], config_digest(alternate["candidate"]), version=self.version)

    def test_forged_grade_or_regression_cannot_open_a_staging_review(self):
        genuine = verified_config_candidate(*self.arguments)
        before = config_stage_status(self.lab)
        forged = copy.deepcopy(genuine)
        forged["evaluation"]["controls"]["candidate_passed"] -= 1
        forged["evaluation"]["evidence_sha256"] = identity({
            k: v for k, v in forged["evaluation"].items() if k != "evidence_sha256"})
        with patch("lab.config_release.verified_config_candidate", return_value=forged), self.assertRaises(PermissionError):
            self.review()

        rejected = next(c for c in self.run["candidates"] if c["kind"] == "workflow")
        self.assertEqual(rejected["verdict"], "regressed")
        self.assertEqual(rejected["regressions"], 1)
        with self.assertRaises(ValueError):
            review_config_release(self.lab, self.run["run_id"], rejected["id"], version=self.version)

        # A further private counterexample is measured alongside the mandatory quoted-word failure.
        private = self.directory / "extra.json"
        private.write_text(json.dumps({"schema": 1, "cases": [{"id": "independentReleaseCheck",
            "family": "workflow", "expected": "direct",
            "goal": "Explain the use of the word then in this short sentence about historical chronology."}]}))
        private.chmod(0o600)
        run = run_general(self.lab, heldout_path=private)
        tested = next(c for c in run["candidates"] if c["kind"] == "workflow")
        self.assertEqual(tested["verdict"], "regressed")
        self.assertGreater(tested["regressions"], rejected["regressions"])
        with self.assertRaises(ValueError):
            review_config_release(self.lab, run["run_id"], tested["id"], version="1.3.2")
        self.assertEqual(config_stage_status(self.lab), before)
        with self.assertRaises(ValueError):
            review_config_release(self.lab, self.run["run_id"], "0" * 64, version=self.version)

    def test_expiry_cross_lab_and_interruption_do_not_consume_or_misapply_unpublished_changes(self):
        with patch("lab.config_release.time.time", return_value=5000):
            review = self.review()
        with patch("lab.config_release.time.time", return_value=5901), self.assertRaises(PermissionError):
            self.apply(review["approval"])
        fresh = self.review()
        with patch("lab.config_release.os.replace", side_effect=OSError("injected interruption")), self.assertRaises(OSError):
            self.apply(fresh["approval"])
        self.assertEqual(config_stage_status(self.lab)["generation"], 0)
        with LabLedger(self.directory / "other") as other:
            other_run = run_general(other)
            with self.assertRaises(PermissionError):
                apply_config_release(other, other_run["run_id"], self.arguments[2], version=self.version, approval=fresh["approval"])
        self.apply(fresh["approval"])
        self.assertEqual(config_stage_status(self.lab)["generation"], 1)

    def test_alias_and_tampered_current_content_are_refused(self):
        stage = self.lab.home / "configuration-stage"
        foreign = self.directory / "external"
        foreign.mkdir(mode=0o700)
        stage.symlink_to(foreign, target_is_directory=True)
        with self.assertRaises(OSError):
            config_stage_status(self.lab)
        self.assertEqual(list(foreign.iterdir()), [])
        stage.unlink()
        config_stage_status(self.lab)
        state = stage / "state.json"
        alias = foreign / "alias"
        os.link(state, alias)
        with self.assertRaises(PermissionError):
            self.review()
        alias.unlink()
        data = json.loads(state.read_bytes())
        data["config"]["ordered_min_chars"] += 1
        state.write_bytes(encoded(data).encode())
        with self.assertRaises(ValueError):
            config_stage_status(self.lab)
