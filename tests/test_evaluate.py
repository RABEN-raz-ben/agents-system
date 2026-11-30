import json
import unittest

import httpx

from models import Gateway
from scripts.evaluate import DIMENSIONS, FIXTURES, checks_for, compare, evaluate


class EvaluationTest(unittest.IsolatedAsyncioTestCase):
    async def test_mock_exercises_manager_and_direct_paths_without_quality_scores(self):
        gateway = Gateway.from_env({"MODEL_PROVIDER": "mock"})
        report = await compare([gateway], ("model", "tasks"), 4, False)
        for run in report["runs"]:
            self.assertEqual(run["completed"], 6)
            self.assertEqual(run["anchor_total"], 0)
            self.assertIsNone(run["anchor_hits"])
            self.assertEqual({row["language"] for row in run["cases"]}, {"en", "he"})
            for row in run["cases"]:
                self.assertEqual(row["human_review"], dict.fromkeys(DIMENSIONS))
        self.assertIn("Simulated manager report", report["runs"][1]["cases"][0]["answer"])
        self.assertGreater(report["runs"][1]["cases"][0]["usage"]["calls"], 1)

    async def test_local_failures_keep_denominator_and_answer_key_stays_private(self):
        case = json.loads(FIXTURES.read_bytes())[0]
        def handler(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertNotIn(case["reference"], request.content.decode())
            return httpx.Response(503)
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=httpx.MockTransport(handler))
        run = await evaluate(gateway, [case], "model", 2)
        self.assertEqual((run["completed"], run["anchor_total"], run["anchor_hits"]), (0, 2, 0))
        self.assertEqual(run["cases"][0]["usage"]["uncertain_calls"], 1)
        self.assertEqual(run["completed_output_tokens"], 0)

    async def test_manager_checks_exclude_correct_worker_text(self):
        case = json.loads(FIXTURES.read_bytes())[0]
        def handler(request):
            data = json.loads(request.content)
            manager = "worker_reports" in json.loads(data["messages"][1]["content"])
            text = "insufficient" if manager else "15% and 10%"
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "summary": text, "findings": [], "limitations": []})}}], "usage": {
                    "prompt_tokens": 8, "completion_tokens": 7}})
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=httpx.MockTransport(handler))
        run = await evaluate(gateway, [case], "tasks", 2)
        self.assertEqual((run["completed"], run["anchor_hits"], run["anchor_total"]), (1, 0, 2))
        self.assertEqual(run["cases"][0]["answer"], "insufficient")

    def test_anchors_and_refs_cover_all_fixture_pairs(self):
        cases = json.loads(FIXTURES.read_bytes())
        for case in cases:
            self.assertTrue(all(checks_for(case, case["reference"]).values()), case["id"])
        self.assertFalse(any(checks_for(cases[0], "115% vs 110%").values()))
