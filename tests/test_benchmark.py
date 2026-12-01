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
