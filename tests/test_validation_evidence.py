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
    def test_registered_unittest_targets_resolve(self):
        for tier, command in evidence.COMMANDS.items():
            if command[:3] == ["-m", "unittest", "-v"]:
                with self.subTest(tier=tier):
                    loader = unittest.TestLoader()
                    suite = loader.loadTestsFromNames(command[3:])
                    self.assertEqual(loader.errors, [])
                    self.assertGreater(suite.countTestCases(), 0)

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

    def test_failure_receipt_keeps_only_known_test_identifiers(self):
        test_id = "tests.test_validation_evidence.ValidationEvidenceTests.test_failure_receipt_keeps_only_known_test_identifiers"
        data = (f"FAIL: {test_id.rsplit('.', 1)[-1]} ({test_id}) (key='PRIVATE_VALUE')\n"
                "ERROR: test_unknown (tests.fake_module.Fake.test_unknown)\n"
                "AssertionError: PRIVATE_TRACEBACK\nRan 1 test in 0.1s\n\nFAILED (failures=1)\n").encode()
        with patch.object(evidence, "run_gate", return_value=(1, data)):
            receipt = evidence.measure("integration")
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["failing_tests"], [{"id": test_id, "outcome": "fail"}])
        self.assertNotIn("PRIVATE_", json.dumps(receipt))
        self.assertNotIn("fake_module", json.dumps(receipt))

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

    def test_browser_failure_reports_first_known_stage_without_private_output(self):
        canary = b"token=SYNTHETIC_SECRET https://private.example/d/capability PRIVATE_REPORT"
        for stage, scenario, expected in (
            (b"project_library", b"integrations.js", "integrations.js"),
            (b"transport_ledger", b"integrations.js", "integrations.js"),
            (b"browser_open", b"chat-research.js", "chat-research.js"),
            (b"runtime", b"-", None),
        ):
            with self.subTest(stage=stage):
                output = (b"RELAY_BROWSER_SCENARIO integrations.js\n"
                          b"RELAY_BROWSER_FAILURE " + canary + b"\n"
                          b"RELAY_BROWSER_FAILURE private_stage integrations.js\n"
                          b"RELAY_BROWSER_FAILURE transport_ledger private-detail.js\n"
                          b"RELAY_BROWSER_FAILURE project_library integrations.js " + canary + b"\n"
                          b"RELAY_BROWSER_FAILURE " + stage + b" " + scenario + b"\n"
                          b"RELAY_BROWSER_FAILURE browser_close -\n" + canary + b"\n")
                with patch.object(evidence, "run_gate", return_value=(1, output)):
                    receipt = evidence.measure("browser")
                failure = {"stage": stage.decode()}
                if expected:
                    failure["scenario"] = expected
                self.assertEqual(receipt["browser_failure"], failure)
                self.assertEqual(receipt["last_scenario"], "integrations.js")
                published = json.dumps(receipt)
                for private in ("SYNTHETIC_SECRET", "private.example", "capability", "PRIVATE_REPORT",
                                "private_stage", "private-detail"):
                    self.assertNotIn(private, published)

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

    def test_inventory_requires_unambiguous_text_identity_before_dispatch(self):
        digest = "1" * 64
        # Include duplicate JSON keys on the wire, which a Python dict cannot represent.
        for fields, valid in [
            (f'"digest":"{digest}"', True), (f'"digest":"sha256:{digest}"', True),
            (f'"digest":{digest}', False), (f'"digest":"{digest}","digest":"{digest}"', False),
            (f'"digest":"{digest}","remote_model":false', False),
        ]:
            raw = ('{"models":[{"name":"' + evidence.MODEL + '",' + fields + '}]}').encode()
            with (self.subTest(fields=fields), patch("lab.local_inventory.http.client.HTTPConnection") as conn,
                  patch.object(evidence, "run_gate") as run):
                response = conn.return_value.getresponse.return_value
                response.status = 200
                response.read.return_value = raw
                if valid:
                    self.assertEqual(evidence.installed_model_digest(), "sha256:" + digest)
                else:
                    receipt = evidence.measure("real-model", run_local_model=True)
                    self.assertEqual(receipt["reason"], "installed_loopback_model_unavailable")
                    self.assertFalse(receipt["executed"])
                run.assert_not_called()

    def test_model_unavailable_or_opt_in_absent_never_submits_inference(self):
        for digest, opt_in in [(None, True), ("sha256:" + "0"*64, False)]:
            with (self.subTest(digest=digest), patch.object(evidence, "installed_model_digest", return_value=digest),
                  patch.object(evidence, "run_gate") as run):
                receipt = evidence.measure("real-model", run_local_model=opt_in)
                self.assertEqual(receipt["status"], "BLOCKED")
                self.assertFalse(receipt["executed"])
                run.assert_not_called()

    @staticmethod
    def model_report():
        # Fixed public cases, including their expected normalization.
        answers = {"arithmetic": "91", "hebrew": "21", "extraction": "blue", "order": "10"}
        cases = [{"case": name, "status": "completed", "error": None, "correct": True,
                  "calls": 4, "uncertain_calls": 0, "cost_usd": 0.0, "input_tokens": 50, "output_tokens": 8,
                  "observed_answer": expected.upper(), "expected": expected} for name, expected in answers.items()]
        return {"schema": 3, "repeat": 1, "provider": "local", "model": evidence.MODEL,
                "mode": "tasks", "simulated": False, "evidence_class": "response_name_checked_local",
                "levels": [{"parallel": 1, "submitted": 4, "completed": 4, "quality_exact": 4, "quality_total": 4,
                            "input_tokens": 200, "output_tokens": 32, "completed_output_tokens": 32,
                            "cost_usd": 0.0, "cases": cases}]}

    def model_receipt(self, data, *, code=0, digests=None):
        pin = "sha256:" + "0" * 64
        with (patch.object(evidence, "installed_model_digest", return_value=pin, side_effect=digests),
              patch.object(evidence, "run_gate", return_value=(code, data))):
            return evidence.measure("real-model", run_local_model=True)

    def test_real_model_requires_exact_answers_calls_and_zero_cost(self):
        for target, changes in [
            ("case", {"correct": False}), ("case", {"calls": 0}), ("case", {"case": "hebrew"}),
            ("case", {"cost_usd": 1}), ("case", {"uncertain_calls": 1}), ("report", {"simulated": True}),
            ("case", {"calls": 0.25}), ("case", {"calls": True}), ("case", {"calls": "4"}),
            ("case", {"calls": -1}), ("case", {"calls": 10**8}), ("case", {"uncertain_calls": False}),
            ("case", {"input_tokens": 2.5}), ("case", {"cost_usd": False}),
            ("case", {"observed_answer": "PRIVATE_WRONG", "expected": "PRIVATE_WRONG"}),
            ("case", {"observed_answer": "PRIVATE_WRONG"}), ("case", {"error": "PRIVATE_ERROR"}),
            ("level", {"quality_exact": 0}), ("level", {"submitted": 4.0}), ("level", {"parallel": True}),
            ("level", {"input_tokens": 199}), ("level", {"cost_usd": 1}), ("report", {"repeat": 2}),
            ("report", {"schema": 2}), ("case", {"output_tokens": 24_001}),
        ]:
            with self.subTest(target=target, changes=changes):
                report = self.model_report()
                level, = report["levels"]
                {"report": report, "level": level, "case": level["cases"][-1]}[target].update(changes)
                receipt = self.model_receipt(json.dumps(report))
                self.assertEqual(receipt["status"], "FAILED")
                self.assertNotIn("PRIVATE_", json.dumps(receipt))

    def test_completed_answers_need_recorded_output_even_when_totals_agree(self):
        report = self.model_report()
        level, = report["levels"]
        for case in level["cases"]:
            case["output_tokens"] = 0
        level.update(output_tokens=0, completed_output_tokens=0)
        self.assertEqual(self.model_receipt(json.dumps(report))["status"], "FAILED")

    def test_valid_benchmark_receipt_and_honest_failed_cohort_counts(self):
        report = self.model_report()
        level, = report["levels"]
        level["cases"].reverse()
        receipt = self.model_receipt(json.dumps(report))
        self.assertEqual(receipt["status"], "VERIFIED")
        self.assertEqual(receipt["counts"], {"submitted": 4, "completed": 4, "exact": 4, "calls": 16})
        self.assertEqual(self.model_receipt(json.dumps(report), code=1)["status"], "FAILED")
        switched = self.model_receipt(json.dumps(report), digests=["sha256:" + c * 64 for c in "ab"])
        self.assertEqual(switched["reason"], "model_revision_changed_or_unavailable_after_run")

        level["cases"][0].update(correct=False, observed_answer="PRIVATE_WRONG")
        level["cases"][1].update(correct=False, status="failed", error="PRIVATE_ERROR", observed_answer="")
        level.update(completed=3, quality_exact=2, completed_output_tokens=24)
        receipt = self.model_receipt(json.dumps(report), code=1)
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["counts"], {"submitted": 4, "completed": 3, "exact": 2, "calls": 16})
        self.assertNotIn("PRIVATE_", json.dumps(receipt))

    def test_frozen_task_graph_requires_a_call_for_each_report_and_allows_one_retry_per_node(self):
        for calls, expected in ((1, "FAILED"), (3, "FAILED"), (4, "VERIFIED"),
                                (8, "VERIFIED"), (9, "FAILED")):
            with self.subTest(calls=calls):
                report = self.model_report()
                report["levels"][0]["cases"][0]["calls"] = calls
                self.assertEqual(self.model_receipt(json.dumps(report))["status"], expected)

        report = self.model_report()
        level, = report["levels"]
        level["cases"][0].update(status="failed", error="stopped", correct=False, calls=1, uncertain_calls=1)
        level.update(completed=3, quality_exact=3, completed_output_tokens=24)
        receipt = self.model_receipt(json.dumps(report), code=1)
        self.assertEqual(receipt["status"], "FAILED")
        self.assertEqual(receipt["counts"], {"submitted": 4, "completed": 3, "exact": 3, "calls": 13})

    def test_clipped_preview_cannot_establish_an_exact_answer(self):
        report = self.model_report()
        level, = report["levels"]
        row = level["cases"][0]
        row["observed_answer"] = row["expected"].ljust(140)
        self.assertEqual(self.model_receipt(json.dumps(report))["status"], "FAILED")
        row["correct"] = False
        level["quality_exact"] = 3
        receipt = self.model_receipt(json.dumps(report), code=1)
        self.assertEqual((receipt["status"], receipt["counts"]["exact"]), ("FAILED", 3))

    def test_malformed_benchmark_still_writes_sanitized_failure_receipt(self):
        valid = json.dumps(self.model_report())
        for data in ("[]", "null", "NaN", b"\xff", '{"levels": 0}', "[" * 2048 + "]" * 2048,
                     valid.replace('"calls": 4', '"calls": 0, "calls": 4'),
                     valid.replace('"cost_usd": 0.0', '"cost_usd": 1e-400')):
            with self.subTest(shape=data[:20]):
                receipt = self.model_receipt(data)
                self.assertEqual(receipt["status"], "FAILED")
                self.assertEqual(receipt["executed"], True)
                with TemporaryDirectory() as tmp:
                    output = Path(tmp) / "receipt.json"
                    evidence.write_receipt(output, receipt)
                    self.assertEqual(json.loads(output.read_text())["status"], "FAILED")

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


class ResearchEvaluatorTests(unittest.IsolatedAsyncioTestCase):
    def test_minimized_approval_requires_one_verbatim_public_question(self):
        from scripts.accept_research_questions import approval_scope

        selected = "What are the published museum hours?"
        other = "האם קיימים תעריפים מיוחדים בשבת?"
        text = f"My travel schedule is personal. {selected} {other}"
        self.assertEqual(approval_scope(text, text), "full_question")
        for allowed in (selected, other):
            self.assertEqual(approval_scope(text, allowed), "minimized_public_sentence")
        for denied in ("the published museum hours?", selected + " " + other, selected.lower(),
                       "What are the published museum hours in June?", "My travel schedule is personal."):
            self.assertIsNone(approval_scope(text, denied))
        for sensitive in ("What is my member ID?", "What about member 239228?",
                          "האם כתובת הדוא״ל שלי מוכרת?", "What about https://example.org/private?"):
            self.assertIsNone(approval_scope("An unrelated sentence. " + sensitive, sensitive))

    def test_only_id_and_rendered_question_leave_cohort_reader(self):
        from scripts.accept_research_questions import selected_cases

        with TemporaryDirectory() as tmp:
            cases = Path(tmp) / "private.json"
            cases.write_text(json.dumps({"cases": [{"id": "A", "question": "Status at {timestamp}?",
                                                    "reference": "DO_NOT_SEND"}]}))
            self.assertEqual(selected_cases(cases, [], "2030-04-18T12:00:00+00:00"),
                             [("A", "Status at 2030-04-18T12:00:00+00:00?")])

    async def test_replay_is_exact_hash_checked_and_cannot_fetch_or_substitute_on_miss(self):
        import base64
        import hashlib

        from integrations.net import NetworkUnavailable
        from scripts.accept_research_questions import ReadTransport

        url = "https://example.org/article"
        body = b"Recorded article."
        exchange = {"method": "GET", "url": url, "utc": "2030-04-18T09:00:00+00:00", "headers": {},
                    "status": 200, "body_b64": base64.b64encode(body).decode(), "sha256": hashlib.sha256(body).hexdigest()}
        for digest in (exchange["sha256"], "f" * 64):
            transport = ReadTransport({"mode": "REPLAY", "exchanges": [dict(exchange, sha256=digest)],
                                       "record": False, "max_reads": 3})
            with patch("integrations.net.PublicHTTP.request", side_effect=AssertionError):
                with self.assertRaises(NetworkUnavailable):
                    await transport.request("GET", url + "2", allowed_hosts=["example.org"])
                if digest == exchange["sha256"]:
                    response = await transport.request("GET", url, allowed_hosts=["example.org"])
                    self.assertEqual(response.body, body)
                    self.assertEqual(transport.attempts[-1]["capture_utc"], exchange["utc"])
                else:
                    with self.assertRaises(NetworkUnavailable):
                        await transport.request("GET", url, allowed_hosts=["example.org"])
                with self.assertRaises(NetworkUnavailable):
                    await transport.request("GET", url, allowed_hosts=["example.org"])

    def test_discovery_response_alone_cannot_label_a_source_live(self):
        from scripts.accept_research_questions import source_observations

        source = {"id": "S1", "sha256": "b" * 64, "retrieved_at": "2030-05-01"}
        search = {"status": 200, "sha256": "a" * 64, "host": "discovery.example", "utc": "2030-05-01"}
        self.assertEqual(source_observations([source], [search]), [])
        page = {**search, "sha256": source["sha256"], "capture_utc": "2030-03-01"}
        self.assertEqual(source_observations([source], [search, page])[0]["source_acquired_utc"], "2030-03-01")
