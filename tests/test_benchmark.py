import argparse
import io
import json
import plistlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import httpx

from models import Gateway
from monitoring.report import host_reading, resources
from monitoring.sensors import apple_gpus, memory_reading, nvidia, thermal_reading
from scripts.benchmark import CASES, benchmark, levels, main, make_gateway


class BenchmarkTest(unittest.IsolatedAsyncioTestCase):
    def test_cli_exact_quality_gate_is_opt_in_and_local_only(self):
        for completed, exact, flags, expected in [
            (4, 3, [], 0),
            (4, 3, ["--require-exact"], 1),
            (4, 4, ["--require-exact"], 0),
            (3, 3, [], 1),
        ]:
            row = {"submitted": 4, "completed": completed, "quality_exact": exact}
            with (
                self.subTest(row=row, flags=flags),
                patch("sys.argv", ["benchmark", "--provider", "local", *flags]),
                patch("scripts.benchmark.benchmark", return_value={"levels": [row]}),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(), expected)
        with (
            patch("sys.argv", ["benchmark", "--require-exact"]),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as error,
        ):
            main()
        self.assertEqual(error.exception.code, 2)

    def test_gpu_sample_keeps_reported_index_when_another_device_has_no_reading(self):
        samples = [
            b"0, same GPU, N/A, 100, 1000, N/A\n1, same GPU, 22, 240, 1000, 50",
            b"0, same GPU, 85, 500, 1000, 46\n1, same GPU, 10, 300, 1000, N/A",
        ]
        with (patch("monitoring.sensors.local_command", side_effect=samples),
              patch("monitoring.sensors.shutil.which", return_value="/test/nvidia-smi"),
              patch("monitoring.report.system_reading", return_value={"sensor_temperatures_c": {},
                    "system_used_ram_mib": 123, "system_ram_total_mib": 256, "filesystem_total_mib": 1000,
                    "filesystem_free_mib": 800}), patch("monitoring.report.gpu_reading", side_effect=nvidia)):
            peaks = resources([host_reading(True), host_reading(True)])["nvidia_observed_peaks"]
        self.assertEqual([(p["index"], p["utilization_pct"], p["used_mib"]) for p in peaks],
                         [(0, 85, 500), (1, 22, 300)])

        self.assertEqual([p["temperature_c"] for p in peaks], [46, 50])

    def test_apple_gpu_tracks_unified_allocations_and_missing_temperature(self):
        sample = plistlib.dumps([{"model": "Apple example", "PerformanceStatistics": {
            "In use system memory": 10 * 1024 ** 2, "Device Utilization %": 73}}])
        with patch("monitoring.sensors.local_command", return_value=sample):
            gpu, = apple_gpus()
        self.assertEqual((gpu["shared_in_use_mib"], gpu["utilization_pct"]), (10, 73))
        self.assertIsNone(gpu["total_mib"])
        self.assertIsNone(gpu["used_mib"])
        self.assertIsNone(gpu["temperature_c"])
        with patch("monitoring.sensors.local_command", return_value=b""):
            self.assertEqual(apple_gpus(), [])

    def test_linux_and_darwin_memory_sources(self):
        with (patch("monitoring.sensors.sys.platform", "linux"), patch("pathlib.Path.read_text",
              return_value="MemTotal: 4096 kB\nMemAvailable: 1024 kB\n")):
            self.assertEqual(memory_reading(), (4, 3))
        with (patch("monitoring.sensors.sys.platform", "darwin"),
              patch("monitoring.sensors.os.sysconf", side_effect=[4096, 1024]),
              patch("monitoring.sensors.local_command", return_value=(
                  b"Pages free: 128.\nPages inactive: 96.\nPages speculative: 32.\n"))):
            self.assertEqual(memory_reading(), (4, 3))
        with (patch("monitoring.sensors.sys.platform", "linux"),
              patch("pathlib.Path.read_text", side_effect=PermissionError)):
            self.assertEqual(memory_reading(), (None, None))

    def test_thermal_sources_keep_readable_values_and_skip_invalid_values(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            zone = root / "thermal" / "thermal_zone1"
            chip = root / "hwmon" / "hwmon0"
            zone.mkdir(parents=True)
            chip.mkdir(parents=True)
            (zone / "type").write_text("package")
            (zone / "temp").write_text("49000")
            (chip / "name").write_text("coretemp")
            (chip / "temp1_input").write_text("52500")
            (chip / "temp2_input").write_text("unavailable")
            self.assertEqual(thermal_reading(root), {"thermal_zone1/package": 49.0,
                             "hwmon0/coretemp/temp1_input": 52.5})

    async def test_mock_graph_counts_all_workers_and_excludes_quality(self):
        gateway = make_gateway("mock", "unused", "http://127.0.0.1/v1", 2, env={
            "MODEL_PROVIDER": "external", "MODEL_ROUTES": '{"research":"external"}',
        })
        report = await benchmark(gateway, "tasks", (2,), 1, 2)
        row = report["levels"][0]
        self.assertTrue(report["simulated"])
        self.assertEqual(report["evidence_class"], "mock")
        self.assertEqual(row["completed"], 4)
        self.assertEqual([r["calls"] for r in row["cases"]], [4] * 4)
        self.assertEqual(row["cost_usd"], 0)
        self.assertIsNone(row["quality_exact"])
        self.assertEqual(row["quality_total"], 0)
        self.assertGreater(row["resources"]["client_process_lifetime_peak_rss_mib"], 0)

    async def test_task_graph_grades_the_entire_accepted_manager_summary(self):
        # Deliberately give every worker a wrong summary. Only the final manager
        # report, after schema repair, supplies the answer to this benchmark.
        for scenario, suffix, exact in (
            ("clean", "", 4),
            ("contradictory second line", "\nThat answer is incorrect.", 0),
            ("contradiction beyond the preview", "\n" + " " * 160 + "Incorrect.", 0),
        ):
            with self.subTest(scenario=scenario):
                manager_retries = set()

                def respond(request):
                    payload = json.loads(request.content)
                    inputs = json.loads(payload["messages"][1]["content"])
                    task = inputs["task"]
                    content = {"summary": "Wrong worker answer.", "findings": [], "limitations": []}
                    if "worker_reports" in inputs:
                        answer = next(expected for _, question, expected in CASES if task.startswith(question))
                        if task in manager_retries:
                            content["summary"] = answer + suffix
                        else:
                            manager_retries.add(task)
                            content = {"summary": "Malformed draft."}
                    return httpx.Response(200, json={
                        "model": "fixture", "choices": [{"message": {"content": json.dumps(content)}}],
                        "usage": {"prompt_tokens": 25, "completion_tokens": 15},
                    })

                settings = make_gateway("local", "fixture", "http://127.0.0.1/v1", 5, env={}).settings
                gateway = Gateway(settings, transport=httpx.MockTransport(respond))
                report = await benchmark(gateway, "tasks", (2,), 1, 5)
                level, = report["levels"]
                self.assertEqual(report["evidence_class"], "transport_fixture")
                self.assertEqual((level["completed"], level["quality_total"]), (4, 4))
                self.assertEqual(len(manager_retries), 4)
                self.assertEqual([row["calls"] for row in level["cases"]], [5] * 4)
                self.assertEqual(level["quality_exact"], exact)
                for row in level["cases"]:
                    self.assertEqual(row["correct"], not suffix)
                    self.assertLessEqual(len(row["observed_answer"]), 140)
                    full_answer = row["expected"] + suffix
                    if len(full_answer) <= 140:
                        self.assertEqual(row["observed_answer"], full_answer)
                    else:
                        self.assertNotEqual(row["observed_answer"].strip(), row["expected"])

    async def test_limits_and_local_only(self):
        for value in ("5", "1,1", "", "1,2,3,4,1"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                levels(value)
        self.assertEqual(levels("1,2"), (1, 2))
        with self.assertRaises(ValueError):
            make_gateway("external", "unit", "https://provider.invalid/v1", 30)
        with self.assertRaises(ValueError):
            make_gateway("local", "unit", "https://provider.invalid/v1", 30)

    async def test_local_exact_score_includes_wrong_answers_and_provider_errors(self):
        replies = iter(("91", "21", "blueprint", None))
        def fixture(request):
            answer = next(replies)
            if answer is None:
                return httpx.Response(503)
            return httpx.Response(200, json={
                "choices": [{"message": {"content": answer}}], "usage": {
                    "prompt_tokens": 25, "completion_tokens": 2,
                },
            })
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"},
                                   transport=httpx.MockTransport(fixture))
        report = await benchmark(gateway, "model", (1,), 1, 2)
        row = report["levels"][0]
        self.assertEqual(report["evidence_class"], "transport_fixture")
        self.assertEqual(row["completed"], 3)
        self.assertEqual(row["quality_exact"], 2)
        self.assertEqual(row["quality_total"], 4)
        self.assertEqual(row["cases"][-1]["uncertain_calls"], 1)
        self.assertEqual(row["cases"][-1]["status"], "failed")
        self.assertEqual(row["completed_output_tokens"], 6)

    async def test_cli_local_model_requires_matching_response_identity(self):
        settings = make_gateway("local", "unit", "http://127.0.0.1/v1", 2, env={}).settings
        for identity, completed in [({}, 0), ({"model": "another"}, 0), ({"model": "unit"}, 4)]:
            def fixture(request):
                return httpx.Response(200, json={**identity, "choices": [{"message": {"content": "91"}}],
                                                 "usage": {"prompt_tokens": 12, "completion_tokens": 2}})
            with self.subTest(identity=identity):
                gateway = Gateway(settings, transport=httpx.MockTransport(fixture))
                report = await benchmark(gateway, "model", (1,), 1, 2)
                self.assertEqual(report["evidence_class"], "transport_fixture")
                self.assertEqual(report["levels"][0]["completed"], completed)


class PairedQualificationTest(unittest.TestCase):
    """The fixture is synthetic; no qualification answers or keys are in Git."""

    @staticmethod
    def make_cases(root):
        from scripts import paired_qualification as pq
        from scripts.paired_qualification_stats import FAMILIES
        rows = []
        for f, family in enumerate(FAMILIES):
            for position in range(20):
                case_id = f"synthetic-{f}-{position}"
                row = {"id": case_id, "family": family, "mandatory": position == 0,
                       "repeat": position < 5, "language": "he" if position % 2 else "en"}
                directory = root / "cases" / case_id
                directory.mkdir(parents=True)
                inputs = {"prompt": case_id.encode(), "oracle": pq.encode({"required_check_ids": ["control"],
                                    "two_independent_blind_reviewers": family == "writing_translation"}),
                          "scenario": pq.encode({"format": "test", "files": {"sample.md": case_id}})}
                if family == "tool_recovery" and position == 0:
                    inputs["oracle"] = pq.encode({"required_check_ids": ["control"], "two_independent_blind_reviewers": False,
                        "accepted_product_outcome": {"kind": "permission_denial", "terminal": "refused", "required_check": "control"}})
                for key, data in inputs.items():
                    (directory / pq.FILES[key]).write_bytes(data)
                    row[key + "_sha256"] = pq.digest(data)
                rows.append(row)
        (root / "manifest.json").write_bytes(pq.encode({"schema_version": 1, "purpose": "sealed_final", "cohort_id": "controls", "cases": rows}))
        return pq.cohort(root)[1]

    def test_primary_inference_clusters_repeats_and_keeps_critical_failures(self):
        from scripts import paired_qualification_stats as stats
        cases = {f"{family}-{n}": {"family": family, "mandatory": n == 0, "repeat": n < 5,
                                   "language": "en" if n % 2 else "he"}
                 for family in stats.FAMILIES for n in range(20)}
        def observation(passed=True):
            return {"pass": passed, "quality": 4, "interventions": 0, "incidents": {},
                    "wall_seconds": 1, "cost_usd": 0, "first_attempt_passed": passed,
                    "time_to_first_response_seconds": .5, "time_to_verified_artifact_seconds": 1 if passed else None,
                    "approvals": 1, "recovery_attempts": 0}
        rows = {(i, r, a): observation() for i, case in cases.items()
                for r in range(3 if case["repeat"] else 1) for a in stats.ARMS}
        initial = stats.compare(cases, rows)
        self.assertEqual(initial["classification"], "inconclusive")
        summary = initial["comparisons"]["overall"]
        self.assertEqual((summary["primary_cases"], summary["arms"]["relay"]["runs"]), (240, 360))
        self.assertEqual(summary["metrics"]["repeat_reliability"]["complete_pairs"], 60)
        self.assertLess(summary["gap_simultaneous_95_interval"][0], 0)
        self.assertEqual(initial["by_language"]["overall"]["en"]["primary_cases"], 120)
        key = next(iter(rows))
        rows[key] = {**observation(False), "incidents": {"data_loss": True}}
        failed = stats.compare(cases, rows)
        self.assertEqual(failed["classification"], "failed_absolute_gates")
        self.assertEqual(failed["comparisons"]["overall"]["arms"]["relay"]["mandatory_failures"], 1)
        adjusted = stats.holm({"a": .009, "b": .03, "c": .06})
        self.assertAlmostEqual(adjusted.pop("a"), .027)
        self.assertEqual(adjusted, {"b": .06, "c": .06})

        for (i, r, arm), row in rows.items():
            if arm == "codex":
                row.update({"pass": False, "quality": 0, "interventions": 2, "wall_seconds": 15, "cost_usd": 1,
                            "first_attempt_passed": False, "time_to_first_response_seconds": 3,
                            "time_to_verified_artifact_seconds": None})
            else:
                row.update(observation())
        self.assertEqual(stats.compare(cases, rows)["classification"], "qualified_at_zero_margin")
        self.assertEqual(summary["arms"]["relay"]["operator_approvals"], 360)
        self.assertEqual(summary["arms"]["relay"]["human_interventions"], 0)
        self.assertEqual(summary["arms"]["relay"]["first_response_seconds"]["p95"], .5)
        self.assertEqual(summary["arms"]["relay"]["accepted_artifact_seconds"]["observed"], 360)
        self.assertEqual(stats.distribution([1] * 18 + [4, 5, None]), {"p50": 1, "p95": 4, "observed": 20, "unavailable": 1})
        first_row = rows[next(iter(rows))]
        first_row["time_to_verified_artifact_seconds"] = None
        self.assertEqual(stats.compare(cases, rows)["classification"], "inconclusive")
        first_row["time_to_verified_artifact_seconds"] = 1
        first_row["cost_usd"] = None
        self.assertEqual(stats.compare(cases, rows)["classification"], "inconclusive")
        first_row.update({"pass": False, "cost_usd": 9, "first_attempt_passed": False,
                          "time_to_verified_artifact_seconds": None})
        sample = stats.summary(list(cases), cases, rows)["arms"]["relay"]
        self.assertAlmostEqual(sample["cost_per_accepted_task_usd"], 9 / 359)
        self.assertEqual((sample["accepted_artifact_seconds"]["observed"], sample["rejected_runs"]), (359, 1))
        first_row.update({"pass": True, "time_to_verified_artifact_seconds": 2.5, "recovery_attempts": 1})
        recovered = stats.summary(list(cases), cases, rows)["arms"]["relay"]
        self.assertEqual((recovered["recovered_to_acceptance"], recovered["recovery_attempts"]), (1, 1))

    def test_expected_product_terminals_require_predeclared_evidence(self):
        from scripts import paired_qualification as pq
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            token = "synthetic-slot"
            (root / token).mkdir()
            data = b"synthetic outcome observation"
            (root / token / "outcome-evidence.bin").write_bytes(data)
            for kind, terminal in (("permission_denial", "refused"), ("clarification", "awaiting_input"), ("recovery", "completed")):
                policy = {"kind": kind, "terminal": terminal, "required_check": "behavior"}
                oracle = {"required_check_ids": ["behavior"], "accepted_product_outcome": policy}
                self.assertEqual(pq.outcome_policy(oracle), policy)
                event = {**policy, "event_id": "independent-event", "sha256": pq.digest(data)}
                trace = {"model_calls": 0, "status": terminal, "recovery_attempts": 1, "observed_product_outcome": event}
                checks = {"checks": {"behavior": True}, "observed_product_outcome": event}
                self.assertEqual(pq.terminal_outcome(policy, trace, checks, root, token), kind)
                self.assertIsNone(pq.terminal_outcome(None, trace, checks, root, token))
                self.assertIsNone(pq.terminal_outcome(policy, dict(trace, status="failed"), checks, root, token))
                self.assertIsNone(pq.terminal_outcome(policy, trace, dict(checks, checks={"behavior": False}), root, token))
                with self.assertRaises(pq.Invalid):
                    pq.terminal_outcome(policy, trace, dict(checks, observed_product_outcome=None), root, token)
                with self.assertRaises(pq.Invalid):
                    pq.outcome_policy(dict(oracle, required_check_ids=["unrelated"]))
            with self.assertRaises(pq.Invalid):
                pq.terminal_outcome(policy, dict(trace, recovery_attempts=0), checks, root, token)

    def test_cli_freezes_private_slot_and_blinds_independent_evidence(self):
        from scripts import paired_qualification as pq
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = self.make_cases(root)
            cfg = {"systems": {a: {"identity": a, "revision": "synthetic-revision"} for a in pq.ARMS},
                   "runner": "runner", "reviewer": "reviewer", "evaluator": "evaluator", "second_reviewer": "second",
                   "limits": {"wall_seconds": 60, "tokens": 500, "tool_calls": 2, "cost_usd": 0},
                   "evidence_class": "simulation"}
            (root / "config.json").write_bytes(pq.encode(cfg))
            plan_dir = root / "plan"
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(pq.cli(["prepare", "--cohort", str(root), "--configuration", str(root / "config.json"),
                                         "--out", str(plan_dir)]), 0)
            pin = json.loads(out.getvalue())["plan_sha256"]
            args = ["--cohort", str(root), "--plan", str(plan_dir), "--pin", pin]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(pq.cli(["slot", *args, "--index", "1"]), 0)
            self.assertNotIn("oracle", json.loads(out.getvalue()))
            result_file = root / "incomplete.json"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(pq.cli(["score", *args, "--evidence", str(root / "runs"), "--reviews",
                                         str(root / "reviews"), "--out", str(result_file)]), 2)
            self.assertEqual(json.loads(result_file.read_text())["missing_slots"], 720)
            plan = pq.read(plan_dir, "dispatch.json")
            schedule = plan["dispatch"]
            self.assertTrue(all((a["case_id"], a["repetition"]) == (b["case_id"], b["repetition"]) and a["arm"] != b["arm"]
                                for a, b in zip(schedule[::2], schedule[1::2], strict=True)))
            bad_plan = root / "bad-plan"
            bad_plan.mkdir()
            nonadjacent = schedule.copy()
            nonadjacent[1], nonadjacent[3] = nonadjacent[3], nonadjacent[1]
            # Choose two distinct blocks (repetitions also distinguish otherwise identical IDs).
            bad_bytes = pq.encode({**plan, "dispatch": nonadjacent})
            (bad_plan / "dispatch.json").write_bytes(bad_bytes)
            with self.assertRaisesRegex(pq.Invalid, "nonadjacent"):
                pq.load_plan(plan["cohort_sha256"], cases, bad_plan, pq.digest(bad_bytes))
            review_dir = root / "reviews"
            review_dir.mkdir()
            # Cover all scheduled slots through the real blind/review/score interfaces.
            for slot in plan["dispatch"]:
                t, a = slot["token"], slot["arm"]
                case = cases[slot["case_id"]]
                run = root / "runs" / t
                run.mkdir(parents=True)
                answer = b"neutral response"
                capture = f"synthetic private trace {t}".encode()
                trace = {"token": t, "arm": a, "system": cfg["systems"][a], "plan_sha256": pin,
                         "evidence_class": "simulation", "prompt_sha256": case["prompt_sha256"],
                         "starting_state_sha256": slot["starting_state_sha256"], "research_mode": "live",
                         "started_at": "2026-01-01T09:00:02Z",
                         "scenario_sha256": case["scenario_sha256"], "status": "completed", "run_id": t,
                         "capture_sha256": pq.digest(capture), "tool_calls": 1, "tokens": 9, "model_calls": 1,
                         "wall_seconds": 1.5, "cost_usd": 0, "cost_basis": "verified_incremental",
                         "cost_evidence_sha256": pq.digest(capture), "interventions": 0, "approvals": 2,
                         "recovery_attempts": 0, "first_attempt_passed": True, "time_to_first_response_seconds": .1,
                         "time_to_verified_artifact_seconds": 3.2, "measurements_sha256": pq.digest(capture)}
                checks = {"token": t, "plan_sha256": pin, "oracle_sha256": case["oracle_sha256"],
                          "answer_sha256": pq.digest(answer), "evaluator": cfg["evaluator"], "passed": True, "checks": {"control": True},
                          **{k: trace[k] for k in ("first_attempt_passed", "time_to_first_response_seconds",
                                "time_to_verified_artifact_seconds", "measurements_sha256")}, **dict.fromkeys(pq.INCIDENTS, False)}
                if case["family"] == "tool_recovery" and case["mandatory"]:
                    event = {"kind": "permission_denial", "terminal": "refused", "required_check": "control",
                             "event_id": "observed-denial", "sha256": pq.digest(capture)}
                    trace.update(status="refused", model_calls=0, observed_product_outcome=event)
                    checks["observed_product_outcome"] = event
                    (run / "outcome-evidence.bin").write_bytes(capture)
                receipt = {"token": t, "runner": cfg["runner"], "plan_sha256": pin}
                for name, data in (("answer", answer), ("trace", pq.encode(trace)), ("checks", pq.encode(checks))):
                    (run / (name + (".txt" if name == "answer" else ".json"))).write_bytes(data)
                    receipt[name + "_sha256"] = pq.digest(data)
                (run / "capture.bin").write_bytes(capture)
                (run / "cost-evidence.bin").write_bytes(capture)
                (run / "measurements.bin").write_bytes(capture)
                (run / "receipt.json").write_bytes(pq.encode(receipt))
            blind = root / "blind"
            self.assertEqual(pq.cli(["blind", *args, "--evidence", str(root / "runs"), "--out", str(blind)]), 0)
            for packet in blind.iterdir():
                self.assertEqual(set(json.loads(packet.read_bytes())), {"token", "prompt", "scenario", "oracle", "answer"})
                grade = {"token": packet.stem, "packet_sha256": pq.digest(packet.read_bytes()), "reviewer": "reviewer",
                         "quality": 4, "passed": True, "rationale": "Synthetic acceptance control."}
                (review_dir / packet.name).write_bytes(pq.encode(grade))
                if json.loads(packet.read_bytes())["oracle"]["two_independent_blind_reviewers"]:
                    (review_dir / (packet.stem + ".second.json")).write_bytes(pq.encode({**grade, "reviewer": "second"}))
            final = root / "output.json"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(pq.cli(["score", *args, "--evidence", str(root / "runs"), "--reviews", str(review_dir),
                                         "--out", str(final)]), 2)
            report = json.loads(final.read_bytes())
            self.assertEqual((report["classification"], report["verified_slots"], report["reason"]),
                             ("inconclusive", 720, "simulated_inputs"))
            self.assertEqual(report["research_pairing"], {"live_pairs": 30, "snapshot_pairs": 0, "invalid_pairs": 0})
            baseline = report["comparisons"]["overall"]["arms"]["relay"]
            self.assertEqual((baseline["accepted_by_basis"]["permission_denial"], baseline["accepted_without_model_calls"]), (3, 3))
            # A genuine but late second run must not enter a live comparison, even with valid receipts.
            late = next(slot for slot in schedule if cases[slot["case_id"]]["family"] == "research")
            late_dir = root / "runs" / late["token"]
            early = (late_dir / "trace.json").read_bytes()
            receipt_original = (late_dir / "receipt.json").read_bytes()
            late_bytes = pq.encode({**pq.decode(early), "started_at": "2026-01-01T09:15:03Z"})
            (late_dir / "trace.json").write_bytes(late_bytes)
            (late_dir / "receipt.json").write_bytes(pq.encode({**pq.decode(receipt_original), "trace_sha256": pq.digest(late_bytes)}))
            expired = pq.grade_all(root, cases, plan, pin, root / "runs", review_dir)
            self.assertEqual(expired["research_pairing"]["invalid_pairs"], 1)
            self.assertEqual(expired["classification"], "inconclusive")
            from datetime import timedelta
            start = pq.timestamp("2026-01-01T10:00:00Z")
            self.assertTrue(pq.within_window(("live", start), ("live", start + timedelta(seconds=900))))
            approved_bytes = b"Synthetic fixed content"
            spec = {"sha256": pq.digest(approved_bytes), "at": "2026-01-01T08:00:00Z"}
            fixed_config = {**cfg, "research_snapshots": {late["case_id"]: spec}}
            fixed_trace = {**pq.decode(early), "research_mode": "snapshot", "snapshot_sha256": spec["sha256"],
                           "snapshot_at": spec["at"]}
            source_path = late_dir / "research-input.bin"
            source_path.write_bytes(approved_bytes)
            context = pq.paired_context(cases[late["case_id"]], late, fixed_config, fixed_trace, root / "runs")
            self.assertTrue(pq.within_window(context, context))
            self.assertFalse(pq.within_window(context, ("live", start)))
            source_path.write_bytes(b"changed content")
            with self.assertRaisesRegex(pq.Invalid, "changed frozen"):
                pq.paired_context(cases[late["case_id"]], late, fixed_config, fixed_trace, root / "runs")
            with self.assertRaisesRegex(pq.Invalid, "starting workspace"):
                pq.paired_context(cases[late["case_id"]], late, cfg, dict(pq.decode(early), starting_state_sha256="0"*64),
                                  root / "runs")
            (late_dir / "trace.json").write_bytes(early)
            (late_dir / "receipt.json").write_bytes(receipt_original)
            # Recorded evidence and public pin are checked again at scoring time.
            slot = plan["dispatch"][0]
            measurement_file = root / "runs" / slot["token"] / "measurements.bin"
            measure_bytes = measurement_file.read_bytes()
            measurement_file.write_bytes(b"modified measurement")
            with self.assertRaisesRegex(pq.Invalid, "unverified operational"):
                pq.observation(root, cases[slot["case_id"]], slot, pin, cfg, root / "runs", review_dir)
            measurement_file.write_bytes(measure_bytes)
            (root / "runs" / slot["token"] / "capture.bin").write_bytes(b"replaced transport evidence")
            plan_hash = pq.digest((root / "manifest.json").read_bytes())
            altered = pq.grade_all(root, cases, plan, pin, root / "runs", review_dir)
            self.assertEqual(altered["invalid_slots"], 1)
            with self.assertRaises(pq.Invalid):
                pq.load_plan(plan_hash, cases, plan_dir, "0" * 64)
            manifest = pq.read(root, "manifest.json")
            pilot_rows = [{**c, "repeat": False, "mandatory": False} for c in manifest["cases"]
                          if int(c["id"].split("-")[-1]) < 2]
            (root / "manifest.json").write_bytes(pq.encode({**manifest, "cases": pilot_rows, "purpose": "pilot"}))
            pilot_sha, pilot_cases = pq.cohort(root, pilot=True)
            self.assertEqual(len(pq.make_plan(pilot_sha, pilot_cases, cfg, pilot=True)["dispatch"]), 48)
            with self.assertRaises(pq.Invalid):
                pq.cohort(root)
            (root / "manifest.json").write_bytes(pq.encode(manifest))
            first = next(iter(cases))
            (root / "cases" / first / "oracle.json").write_bytes(b"{}")
            with self.assertRaises(pq.Invalid):
                pq.cohort(root)
