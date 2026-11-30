import argparse
import unittest

import httpx

from models import Gateway
from scripts.benchmark import benchmark, levels, make_gateway


class BenchmarkTest(unittest.IsolatedAsyncioTestCase):
    async def test_mock_graph_counts_all_workers_and_excludes_quality(self):
        gateway = make_gateway("mock", "unused", "http://127.0.0.1/v1", 2, env={
            "MODEL_PROVIDER": "external", "MODEL_ROUTES": '{"research":"external"}',
        })
        report = await benchmark(gateway, "tasks", (2,), 1, 2)
        row = report["levels"][0]
        self.assertTrue(report["simulated"])
        self.assertEqual(row["completed"], 4)
        self.assertEqual([r["calls"] for r in row["cases"]], [4] * 4)
        self.assertEqual(row["cost_usd"], 0)
        self.assertIsNone(row["quality_exact"])
        self.assertEqual(row["quality_total"], 0)
        self.assertGreater(row["resources"]["client_process_lifetime_peak_rss_mib"], 0)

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
        self.assertEqual(row["completed"], 3)
        self.assertEqual(row["quality_exact"], 2)
        self.assertEqual(row["quality_total"], 4)
        self.assertEqual(row["cases"][-1]["uncertain_calls"], 1)
        self.assertEqual(row["cases"][-1]["status"], "failed")
        self.assertEqual(row["completed_output_tokens"], 6)
