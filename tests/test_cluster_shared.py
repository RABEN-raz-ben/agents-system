import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from strategy_contract import DynamicStrategy
from memory.store import Store
from relay_cluster.shared import (MEASURED, SharedConflict, SharedStore, content_digest,
                                  validate_knowledge, validate_receipt)
from relay_cluster.transfer import (AdminTransfer, Outbox, TransferRejected, TransferUnavailable, project_dynamic_receipt,
                                    project_lab_lesson, project_ledger_receipt, project_local_note,
                                    project_strategy_lesson)


DATE = "2026-12-03T09:00:00Z"
SENTINEL = "private evaluator sentinel"


def specimen(run=None, evidence="evaluator_controls"):
    local = evidence == MEASURED
    return {
        "run_id": run or "f" * 32, "state": "finished", "ended_at": DATE, "model_identity_rechecked": local,
        "inputs": {
            "evidence": evidence, "revision": {"sha": "a" * 40, "dirty": False}, "generator": "gen-v1",
            "evaluator": "runner-v1", "cohort": "b" * 64, "seed": SENTINEL, "oracle_commitment": SENTINEL,
            "config": {"mode": "model", "model": "test-model:7b", "digest": "sha256:" + "c" * 64} if local else {"mode": "controls"},
            "host": {"system": "Linux", "machine": "x86_64", "machine_id": SENTINEL},
            "budget": {"seconds": 60, "case_seconds": 10, "tokens": 12_000, "case_tokens": 2_000, "parallel": 1, "cost_usd": 0},
            "constraints": {"public_network": False, "external_spend_usd": 0},
        },
        "resources": {"logical_cpus": 4, "system_ram_total_mib": 8192.0, "sensor": SENTINEL},
        "rows": [
            {"outcome": "pass", "family": 1, "answer": SENTINEL, "id": SENTINEL, "calls": int(local), "tokens": 17 if local else 0},
            {"outcome": "timeout", "family": 1, "id": SENTINEL, "calls": int(local), "tokens": 16 if local else 0},
            {"outcome": "blocked", "family": 7, "id": SENTINEL, "calls": 0, "tokens": 0},
        ],
        "wall_seconds": 1.8,
    }


def strategy_spec(mode):
    return {"version": 1, "mode": mode, "settings": DynamicStrategy().as_data() if mode == "dynamic" else None}


def strategy_specimen(mode, run=None, node="worker-one"):
    report = specimen(run=run or uuid4().hex, evidence=MEASURED)
    report["inputs"]["config"].update(mode=mode, strategy=strategy_spec(mode)["settings"])
    report["rows"][0]["execution"] = {"mode": mode}
    report["rows"][1]["execution"] = {"mode": SENTINEL}
    return project_dynamic_receipt(report, node=node)


def knowledge(feedback=None):
    return {"kind": "lesson" if feedback else "observation",
            "verification": "verified" if feedback else "unverified",
            "title": "Parallel validation", "body": "Use a verified checkpoint before resuming a task.",
            "scope": "One cohort and one revision", "provenance": {
                "source": "dynamic-evaluation" if feedback else "operator",
                "source_id": feedback["id"] if feedback else "manual-review",
                "digest": content_digest(feedback) if feedback else "a" * 64,
                "observed_at": DATE, "revision": feedback["revision"] if feedback else None,
            }}


def operation(record=None):
    value = record or knowledge()
    return {"kind": "knowledge", "project": "demo", "item": "example",
            "record": value, "expected_version": 0}


class SharedProjectionTests(unittest.TestCase):
    def test_hosted_strategy_contract_does_not_import_worker_runtime(self):
        startup = """
import sys

class WorkerRuntimeExcluded:
    def find_spec(self, fullname, *args):
        if fullname.split(".", 1)[0] in {"agents", "execution", "models", "tools", "orchestration"}:
            raise ModuleNotFoundError(fullname)

sys.meta_path.insert(0, WorkerRuntimeExcluded())
from app import app
assert app.state.control_plane
from relay_cluster.contracts import strategy_variant
assert strategy_variant({"version": 1, "mode": "model", "settings": None})["mode"] == "model"
"""
        result = subprocess.run([sys.executable, "-c", startup], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=10, env={"PATH": os.defpath})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_projects_only_allowlisted_evaluation_counts(self):
        report = specimen()
        projected = project_dynamic_receipt(report, node="worker-one")
        self.assertEqual(projected["families"]["1"], {"sample": 2, "scored": 2, "passed": 1})
        self.assertEqual(projected["outcomes"], {"pass": 1, "timeout": 1, "blocked": 1})
        self.assertEqual(projected["hardware"]["ram_mib"], 8192)
        self.assertNotIn(SENTINEL, json.dumps(projected))
        with self.assertRaises(ValueError):
            validate_receipt({**projected, "heldout": SENTINEL})
        with self.assertRaises(ValueError):
            validate_receipt({**projected, "outcomes": {"pass": 3}})
        with self.assertRaises(ValueError):
            validate_receipt({**projected, "model": "invented:7b"})
        report["inputs"]["constraints"]["public_network"] = True
        with self.assertRaises(ValueError):
            project_dynamic_receipt(report)

    def test_strategy_projection_exports_only_versioned_settings_of_measured_runs(self):
        baseline, candidate = (strategy_specimen(mode) for mode in ("model", "dynamic"))
        self.assertEqual(baseline["strategy"], strategy_spec("model"))
        self.assertEqual(candidate["strategy"], strategy_spec("dynamic"))
        self.assertEqual(candidate["observed_modes"], {"dynamic": 1})
        with self.assertRaisesRegex(ValueError, "observed"):
            validate_receipt({**candidate, "observed_modes": {"dynamic": 10}})
        self.assertNotIn(SENTINEL, json.dumps(candidate))
        with self.assertRaisesRegex(ValueError, "matching"):
            validate_receipt({**candidate, "mode": "model"})
        changed = {**candidate["strategy"]["settings"], "tools": ["write"]}
        with self.assertRaisesRegex(ValueError, "strategy"):
            validate_receipt({**candidate, "strategy": {**candidate["strategy"], "settings": changed}})
        with self.assertRaisesRegex(ValueError, "matching"):
            synthetic = project_dynamic_receipt(specimen())
            validate_receipt({**synthetic, "strategy": strategy_spec("dynamic"), "observed_modes": {}})

    def test_protected_kind_and_unverified_model_rejected(self):
        report = specimen(evidence=MEASURED)
        report["model_identity_rechecked"] = False
        with self.assertRaises(ValueError):
            project_dynamic_receipt(report)
        report["inputs"]["evidence"] = "protected_offline"
        with self.assertRaises(ValueError):
            project_dynamic_receipt(report)
        class Ledger:
            def inspect(self, run):
                return {"kind": "protected-holdout", "result": specimen(), "status": "completed"}
        with self.assertRaises(ValueError):
            project_ledger_receipt(Ledger(), "f" * 32)

    def test_revalidated_legacy_lesson_drops_protected_cohorts(self):
        class Ledger:
            def inspect(self, run):
                return {"kind": "general-improvement", "inputs": {}, "completed_at": DATE, "status": "completed"}
        fake = {
            "evidence": {"run_id": "d" * 32, "answer": SENTINEL}, "decision": "candidate_for_review",
            "setting": {"name": "keyword_boundary_weight", "baseline": 0, "candidate": 3},
            "paired_results": {"visible": {"total": 10, "baseline_correct": 4, "candidate_correct": 6}, "private": SENTINEL},
        }
        with patch("lab.lessons.verified_lessons", return_value=[fake]):
            with self.assertRaises(ValueError):
                project_lab_lesson(Ledger(), "d" * 32, "routing")
            result = project_lab_lesson(Ledger(), "d" * 32, "routing", revision="a" * 40)
            self.assertEqual(result["verification"], "verified")
            self.assertNotIn(SENTINEL, json.dumps(result))
            fake["setting"]["candidate"] = 100
            with self.assertRaises(ValueError):
                project_lab_lesson(Ledger(), "d" * 32, "routing", revision="a" * 40)

    def test_strategy_lesson_regrades_registered_arms_and_excludes_private_rows(self):
        from lab.dynamic.runner import KIND
        from lab.dynamic.strategy import EXPERIMENT_KIND, POLICY_VERSION, REGRESSION_FAMILIES

        class Ledger:
            items = {}

            def inspect(self, run):
                return self.items[run]

        ledger = Ledger()
        experiment = uuid4().hex
        plan = {"version": POLICY_VERSION, "queues": {}, "variants": {}}
        checkpoints = []
        for stage in ("development", "fresh", "regressions"):
            cohort = content_digest(stage)
            seed = SENTINEL + stage
            plan["queues"][stage] = {"public_cohort": cohort, "seed": seed, "profile": "quick"}
            numbers = REGRESSION_FAMILIES if stage == "regressions" else range(1, 25)
            for arm, mode in (("baseline", "model"), ("candidate", "dynamic")):
                run_id = uuid4().hex
                report = specimen(run_id, MEASURED)
                inputs = report["inputs"]
                inputs.update(profile="quick", cohort=cohort, seed=seed, family_order=list(numbers),
                              case_hashes=[content_digest([stage, number]) for number in numbers])
                inputs["config"].update(mode=mode, strategy=strategy_spec(mode)["settings"])
                plan["variants"][arm] = inputs["config"]
                plan.update(constraints=inputs["constraints"], budget_per_arm=inputs["budget"], revision=inputs["revision"])
                report["rows"] = []
                for number in numbers:
                    passed = stage == "regressions" or arm == "candidate" or number > 6
                    report["rows"].append({
                        "id": f"{SENTINEL}-{stage}-{number}", "family": number, "outcome": "pass" if passed else "fail",
                        "dimensions": {"security": float(passed)}, "calls": 1, "uncertain_calls": 0,
                        "tokens": 20, "seconds": 1, "cost_usd": 0,
                        "execution": {"mode": mode, "agents": int(mode == "dynamic"), "retry_attempts": 0,
                                      "plan_revisions": 0, "estimated_tokens": False},
                    })
                checkpoints.append({"step": f"{stage}-{arm}", "evidence": {"run_id": run_id, "state": "finished"}})
                ledger.items[run_id] = {"kind": KIND, "status": "completed", "result": report}
        ledger.items[experiment] = {
            "kind": EXPERIMENT_KIND, "status": "completed", "completed_at": DATE, "inputs": plan,
            "result": {"plan": plan, "state": "reviewable", "reason": "repeatable_quality_gain"},
            "checkpoints": checkpoints,
        }
        lesson = project_strategy_lesson(ledger, experiment, node="worker-one")
        self.assertEqual(lesson["verification"], "verified")
        self.assertIn("Fresh had 24 pairs, 6 gains and 0 regressions", lesson["body"])
        self.assertEqual(lesson["provenance"]["revision"], plan["revision"]["sha"])
        self.assertNotIn(SENTINEL, json.dumps(lesson))
        report["rows"][0].update(outcome="fail", dimensions={"security": 0})
        with self.assertRaisesRegex(ValueError, "Regraded"):
            project_strategy_lesson(ledger, experiment)
        report["inputs"]["seed"] = "wrong-registered-seed"
        with self.assertRaisesRegex(ValueError, "registered"):
            project_strategy_lesson(ledger, experiment)

    def test_only_explicitly_selected_shared_notes_can_leave_local_store(self):
        with TemporaryDirectory() as tmp:
            database = Path(tmp) / "local.sqlite3"
            store = Store(database)
            try:
                private = store.create_note("one", "private", "user", "Private", SENTINEL)
                shared = store.create_note("one", "shared", "user", "Design decision", "Use durable checkpoints.")
                other = store.create_note("two", "shared", "user", "Foreign", SENTINEL)
            finally:
                store.close()
            for identifier in private["id"], other["id"]:
                with self.assertRaises(KeyError):
                    project_local_note(database, "one", identifier)
            record = project_local_note(database, "one", shared["id"])
            self.assertEqual(record["verification"], "unverified")
            self.assertNotIn(SENTINEL, json.dumps(record))
            with self.assertRaises(ValueError):
                validate_knowledge({**record, "verification": "verified"})

    def test_outbox_resumes_ambiguous_delivery_and_contains_conflicts(self):
        with TemporaryDirectory() as tmp:
            first = Outbox(Path(tmp) / "outbox")
            event = operation()
            identifier = first.stage(event)
            self.assertEqual(first.stage(event), identifier)
            # An acknowledgement is lost after the remote service stored the event.
            stored = {}
            def ambiguous(payload):
                stored.setdefault(payload["item"], content_digest(payload["record"]))
                raise TransferUnavailable()
            self.assertEqual(first.flush(ambiguous)["unavailable"], 1)
            restarted = Outbox(first.home)
            def idempotent(payload):
                self.assertEqual(stored[payload["item"]], content_digest(payload["record"]))
            self.assertEqual(restarted.flush(idempotent)["acknowledged"], 1)
            self.assertEqual(restarted.status(), [])
            restarted.stage(event)
            def stale(_):
                raise SharedConflict()
            self.assertEqual(restarted.flush(stale)["conflict"], 1)
            self.assertEqual(restarted.status(), [{"key": identifier, "state": "conflict"}])
            self.assertTrue(restarted.drop(identifier))

    def test_transport_refuses_unknown_receipts_and_admin_denial(self):
        event = operation()
        for code, data, error in ((200, {"id": "wrong"}, TransferUnavailable), (403, {}, TransferRejected),
                                  (409, {}, SharedConflict), (302, {}, TransferUnavailable)):
            with self.subTest(status=code):
                def reply(request):
                    self.assertEqual(request.url.path, "/api/cluster/projects/demo/knowledge/example")
                    self.assertEqual(json.loads(request.content)["expected_version"], 0)
                    return httpx.Response(code, json=data)
                with AdminTransfer("http://127.0.0.1:8600", "a" * 32, transport=httpx.MockTransport(reply)) as client:
                    with self.assertRaises(error):
                        client(event)
        with AdminTransfer("https://coordinator.example", "a" * 32, transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"id": "example", "digest": content_digest(event["record"])}))) as client:
            self.assertIsNone(client(event))


def _integration_dsn():
    value = os.environ.get("RELAY_CLUSTER_TEST_DSN")
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.hostname not in {"127.0.0.1", "::1"} or not (parsed.path == "/relay_cluster_test" or parsed.path.startswith("/relay_cluster_test_")):
        raise ValueError("The shared integration suite requires a disposable loopback PostgreSQL database")
    return value


@unittest.skipUnless(os.environ.get("RELAY_CLUSTER_TEST_DSN"), "requires disposable PostgreSQL")
class SharedPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from relay_cluster.db import Database

        dsn = _integration_dsn()
        cls.first_db = Database(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        cls.second_db = Database(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        cls.addClassCleanup(cls.first_db.close)
        cls.addClassCleanup(cls.second_db.close)
        cls.first_db.migrate()
        cls.first = SharedStore(cls.first_db)
        cls.second = SharedStore(cls.second_db)

    def setUp(self):
        self.project = "shared-" + uuid4().hex[:12]
        self.foreign = "foreign-" + uuid4().hex[:12]
        with self.first_db.transaction() as conn:
            for project in self.project, self.foreign:
                conn.execute("INSERT INTO relay_cluster.projects(id,daily_tokens) VALUES (%s,1000)", (project,))

    def test_evaluation_idempotence_conflicts_and_model_revision_comparison(self):
        before = project_dynamic_receipt(specimen(run=uuid4().hex, evidence=MEASURED), node="worker-one")
        other_report = copy.deepcopy(specimen(run=uuid4().hex, evidence=MEASURED))
        other_report["inputs"]["revision"]["sha"] = "d" * 40
        other_report["inputs"]["config"]["digest"] = "sha256:" + "f" * 64
        other_report["rows"][1]["outcome"] = "pass"
        after = project_dynamic_receipt(other_report, node="worker-two")
        first = self.first.put_feedback(self.project, before, "admin")
        self.assertEqual(self.second.put_feedback(self.project, before, "admin"), first)
        with self.assertRaises(SharedConflict):
            self.second.put_feedback(self.project, {**before, "wall_ms": 50}, "admin")
        self.second.put_feedback(self.project, after, "admin")
        compared = self.first.compare_evaluations(self.project, before["id"], after["id"])
        self.assertEqual(compared["comparison"], "aggregate")
        self.assertEqual(compared["before"]["success_rate"], .5)
        self.assertEqual(compared["after"]["success_rate"], 1.0)
        self.assertEqual(compared["different_conditions"], ["node", "model_digest", "revision"])
        self.assertEqual(len(self.second.evaluations(self.project)), 2)
        self.assertEqual(self.first.evaluations(self.foreign), [])
        with self.assertRaises(KeyError):
            self.first.compare_evaluations(self.foreign, before["id"], after["id"])

    def test_workers_share_strategy_evidence_without_pooling_incomparable_arms(self):
        baseline = strategy_specimen("model")
        candidate = strategy_specimen("dynamic")
        second_host = strategy_specimen("dynamic", node="worker-two")
        self.first.put_feedback(self.project, baseline, "admin")
        self.second.put_feedback(self.project, candidate, "admin")
        self.second.put_feedback(self.project, second_host, "admin")
        compared = self.first.compare_evaluations(self.project, baseline["id"], candidate["id"])
        self.assertEqual(compared["comparison"], "strategy_aggregate")
        self.assertIs(compared["same_conditions"], True)
        self.assertIs(compared["same_coverage"], True)
        self.assertEqual(compared["after"]["strategy"], strategy_spec("dynamic"))
        self.assertEqual(compared["after"]["tokens"], candidate["tokens"])
        different = self.first.compare_evaluations(self.project, baseline["id"], second_host["id"])
        self.assertIs(different["same_conditions"], False)
        self.assertIn("node", different["different_conditions"])
        with self.assertRaises(KeyError):
            self.first.compare_evaluations(self.foreign, baseline["id"], candidate["id"])
        with self.assertRaises(ValueError):
            self.second.put_knowledge(self.project, "promote-unpaired", knowledge(candidate), 0, "admin")
        self.assertEqual(self.second.lookup(self.project, "checkpoint"), [])

    def test_knowledge_verification_scope_conflict_correction_and_retraction(self):
        receipt = project_dynamic_receipt(specimen(run=uuid4().hex, evidence=MEASURED))
        self.first.put_feedback(self.project, receipt, "admin")
        proposal = knowledge(receipt)
        with self.assertRaises(ValueError):
            self.second.put_knowledge(self.foreign, "checkpoint-lesson", proposal, 0, "admin")
        with self.assertRaises(ValueError):
            self.second.put_knowledge(self.project, "wrong", {**proposal, "provenance": {
                **proposal["provenance"], "digest": "0" * 64}}, 0, "admin")
        self.first.put_knowledge(self.project, "raw", knowledge(), 0, "admin")
        first = self.first.put_knowledge(self.project, "checkpoint-lesson", proposal, 0, "admin")
        self.assertEqual(self.second.put_knowledge(self.project, "checkpoint-lesson", proposal, 0, "admin"), first)
        self.assertEqual([row["id"] for row in self.second.lookup(self.project, "verified checkpoint")], ["checkpoint-lesson"])
        self.assertEqual(self.second.lookup(self.foreign, "checkpoint"), [])
        updated = dict(proposal, body="Use the renewed checkpoint before processing more work.")
        self.second.put_knowledge(self.project, "checkpoint-lesson", updated, 1, "admin")
        with self.assertRaises(SharedConflict):
            self.first.put_knowledge(self.project, "checkpoint-lesson", proposal, 1, "admin")
        self.first.retract_knowledge(self.project, "checkpoint-lesson", 2, "admin")
        self.assertEqual(self.second.lookup(self.project, "checkpoint"), [])
        self.assertEqual(self.second.retract_knowledge(self.project, "checkpoint-lesson", 2, "admin")["version"], 3)
        with self.assertRaises(SharedConflict):
            self.second.put_knowledge(self.project, "checkpoint-lesson", updated, 3, "admin")
