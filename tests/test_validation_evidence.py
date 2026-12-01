import io
import json
from contextlib import redirect_stderr
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import validation_evidence as evidence


class ValidationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.revision = self.enterContext(patch.object(evidence, "revision", return_value=(self.sha, False)))

    def test_fixture_output_and_inherited_settings_stay_out_of_receipts(self):
        secret = "SYNTHETIC_EVIDENCE_CANARY"
        with patch.dict(os.environ, {"MODEL_EXTERNAL_KEY": secret, "PYTHONOPTIMIZE": "1",
                                     "RELAY_TEST_PARSER_IMAGE": secret}), patch.object(
            evidence, "run_gate", return_value=(0, f"{secret}\nRan 7 tests in 0.12s\n\nOK\n".encode())
        ) as run:
            receipt = evidence.measure("integration")
        self.assertFalse({"MODEL_EXTERNAL_KEY", "PYTHONOPTIMIZE", "RELAY_TEST_PARSER_IMAGE"} & run.call_args.args[1].keys())
        self.assertEqual((receipt["status"], receipt["counts"]["run"], receipt["commit_sha"]),
                         ("VERIFIED", 7, self.sha))
        self.assertFalse(receipt["model"]["live_inference"])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "integration.json"
            evidence.write_receipt(path, receipt)
            self.assertNotIn(secret, path.read_text())
            self.assertEqual(json.loads(path.read_text()), receipt)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_existing_receipt_or_dangling_link_preserved_before_any_execution(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "receipt.json"
            target.write_text("first writer")
            link = Path(tmp) / "link.json"
            link.symlink_to(Path(tmp) / "missing")
            for output in (target, link):
                with (self.subTest(output=output), patch("sys.argv", ["evidence", "real-model", "--run-local-model",
                      "--output", str(output)]), patch.object(evidence, "measure") as measure,
                      redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit_status):
                    evidence.main()
                self.assertEqual(exit_status.exception.code, 1)
                measure.assert_not_called()
                # A competing writer can create the target after the CLI precheck.
                with self.assertRaises(FileExistsError):
                    evidence.write_receipt(output, {"status": "new"})
            self.assertEqual(target.read_text(), "first writer")
            self.assertTrue(link.is_symlink())
            self.assertEqual(set(Path(tmp).iterdir()), {target, link})

    def test_failed_skipped_empty_missing_and_timed_out_runs_cannot_pass(self):
        for code, data in ((1, b"Ran 1 test in 0.1s\n\nOK"), (0, b"Ran 3 tests in 0.1s\n\nOK (skipped=1)"),
                           (0, b"Ran 0 tests in 0.0s\n\nOK"), (0, b"synthetic log"), (None, b"")):
            with self.subTest(code=code, data=data), patch.object(evidence, "run_gate", return_value=(code, data)):
                self.assertEqual(evidence.measure("unit")["status"], "FAILED")

    def test_managed_worker_prerequisite_and_fixture_provenance(self):
        with patch.object(evidence.platform, "system", return_value="Darwin"), patch.object(evidence, "run_gate") as run:
            receipt = evidence.measure("managed-application")
            self.assertEqual((receipt["status"], receipt["executed"]), ("BLOCKED", False))
            run.assert_not_called()
        with (patch.object(evidence.platform, "system", return_value="Linux"),
              patch.object(evidence.os, "pidfd_open", create=True),
              patch.object(evidence.signal, "pidfd_send_signal", create=True),
              patch.object(evidence.os, "geteuid", return_value=1000, create=True),
              patch.object(evidence.sqlite3, "sqlite_version_info", (3, 50, 0)),
              patch.object(evidence, "run_gate", return_value=(0, b"PRIVATE_APP_RECORD\nRan 28 tests in 9.0s\n\nOK"))):
            receipt = evidence.measure("managed-application")
        self.assertEqual((receipt["status"], receipt["counts"]["run"]), ("VERIFIED", 28))
        self.assertFalse(receipt["model"]["live_inference"])
        self.assertNotIn("PRIVATE_APP_RECORD", json.dumps(receipt))

    def test_browser_and_compose_blockers_differ_from_failed_executions(self):
        for tier in ("browser", "container"):
            for code, status in ((1, "FAILED"), (2, "BLOCKED"), (0, "VERIFIED")):
                data = (b"RELAY_BROWSER_RUNTIME Chromium 156.0.1.2 0.1.25" if tier == "browser" else
                        b"RELAY_CONTAINER_RUNTIME 29.9.2 2.40.3 sha256:" + b"0"*64)
                with self.subTest(tier=tier, code=code), patch.object(evidence, "run_gate", return_value=(code, data)):
                    self.assertEqual(evidence.measure(tier)["status"], status)

    def test_failed_browser_receipt_reports_only_a_known_scenario(self):
        output = (b"RELAY_BROWSER_SCENARIO appearance.js\nRELAY_BROWSER_SCENARIO chat-history.js\n"
                  b"RELAY_BROWSER_SCENARIO private-detail.js\nprivate fixture error")
        with patch.object(evidence, "run_gate", return_value=(1, output)):
            receipt = evidence.measure("browser")
        self.assertEqual(receipt["last_scenario"], "chat-history.js")
        self.assertEqual(receipt["status"], "FAILED")
        self.assertNotIn("private-detail", json.dumps(receipt))
        self.assertNotIn("private fixture error", json.dumps(receipt))

    def test_untrusted_tool_version_lines_never_become_receipt_fields(self):
        for data in (b"", b"RELAY_BROWSER_RUNTIME Chromium NOT_A_VERSION 0.1.25", b"RELAY_BROWSER_RUNTIME Chrome 1.2 2.3 extra"):
            with self.subTest(data=data), patch.object(evidence, "run_gate", return_value=(0, data)):
                receipt = evidence.measure("browser")
            self.assertEqual(receipt["status"], "FAILED")
            self.assertNotIn("runtime", receipt)

    def test_oci_requires_pinned_image_and_qualifying_engine(self):
        from execution.sandbox import SandboxError

        with patch.object(evidence, "run_gate") as run:
            self.assertEqual(evidence.measure("oci")["reason"], "immutable_image_id_required")
            with patch.object(evidence, "oci_environment", side_effect=SandboxError("sandbox_unavailable", "private")):
                self.assertEqual(evidence.measure("oci", image="sha256:" + "0"*64)["status"], "BLOCKED")
            run.assert_not_called()

    def test_conflicting_inventory_blocks_inference_before_dispatch(self):
        pin = {"name": evidence.MODEL, "digest": "a" * 64}
        for extra in ({"digest": "b" * 64}, {"remote_model": "unit"}, {"digest": ""}):
            response = Mock(status=200)
            response.read.return_value = json.dumps({"models": [pin, {**pin, **extra}]}).encode()
            with (self.subTest(extra=extra), patch("lab.local_inventory.http.client.HTTPConnection") as connect,
                  patch.object(evidence, "run_gate") as run):
                connect.return_value.getresponse.return_value = response
                receipt = evidence.measure("real-model", run_local_model=True)
                self.assertEqual(receipt["reason"], "installed_loopback_model_unavailable")
                run.assert_not_called()

    def test_model_unavailable_or_opt_in_absent_never_submits_inference(self):
        for digest, opt_in in [(None, True), ("sha256:" + "0"*64, False)]:
            with (self.subTest(digest=digest), patch.object(evidence, "installed_model_digest", return_value=digest),
                  patch.object(evidence, "run_gate") as run):
                receipt = evidence.measure("real-model", run_local_model=opt_in)
                self.assertEqual(receipt["status"], "BLOCKED")
                self.assertFalse(receipt["executed"])
                run.assert_not_called()

    def test_real_model_requires_exact_answers_calls_and_zero_cost(self):
        case = {"status": "completed", "correct": True, "calls": 4, "uncertain_calls": 0,
                "cost_usd": 0, "observed_answer": "SYNTHETIC_PRIVATE_ANSWER"}
        report = {"provider": "local", "model": evidence.MODEL, "mode": "tasks", "simulated": False,
                  "evidence_class": "response_name_checked_local"}
        for overrides, simulated, expected in [({}, False, "VERIFIED"), ({}, True, "FAILED"),
                ({"correct": False}, False, "FAILED"), ({"calls": 0}, False, "FAILED"), ({"case": "hebrew"}, False, "FAILED"),
                ({"cost_usd": 1}, False, "FAILED"), ({"uncertain_calls": 1}, False, "FAILED")]:
            rows = [{**case, "case": name} for name in ("arithmetic", "hebrew", "extraction", "order")]
            rows[-1].update(overrides)
            sample = {**report, "simulated": simulated, "levels": [{"cases": rows}]}
            with (self.subTest(overrides=overrides, simulated=simulated),
                  patch.object(evidence, "installed_model_digest", return_value="sha256:" + "0"*64),
                  patch.object(evidence, "run_gate", return_value=(0, json.dumps(sample).encode()))):
                receipt = evidence.measure("real-model", run_local_model=True)
            self.assertEqual(receipt["status"], expected)
            self.assertNotIn("SYNTHETIC_PRIVATE_ANSWER", json.dumps(receipt))

    def test_transport_and_legacy_reports_cannot_be_real_model_evidence(self):
        report = {"provider": "local", "model": evidence.MODEL, "mode": "tasks", "simulated": False}
        for source in ({}, {"evidence_class": "transport_fixture"}, {"evidence_class": "mock"}):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "configuration"):
                evidence.model_counts(json.dumps({**report, **source}))

    def test_revision_switch_invalidates_an_otherwise_passing_run(self):
        self.revision.side_effect = [(self.sha, True), ("b"*40, True)]
        with patch.object(evidence, "run_gate", return_value=(0, b"")):
            receipt = evidence.measure("browser")
        self.assertTrue(receipt["dirty_before"])
        self.assertEqual((receipt["status"], receipt["reason"]), ("FAILED", "revision_changed_during_run"))
        self.revision.side_effect = [(self.sha, False), (self.sha, True)]
        with patch.object(evidence, "run_gate", return_value=(0, b"Ran 1 test in 0.01s\n\nOK")):
            self.assertEqual(evidence.measure("unit")["reason"], "worktree_changed_during_run")
