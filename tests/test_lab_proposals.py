"""The lab planner uses graded evidence and preserves the approval boundary."""

import json
import unittest

import httpx

from lab.propose import analyze_failures, propose_improvements, refine_proposal


class FailureAnalysisTests(unittest.TestCase):
    def test_retrieval_attempts_are_counted_without_retaining_payload(self):
        measured = [
            {"id": "he-query-new", "status": "completed", "category": "retrieval",
             "feature": "hebrew_niqqud", "correct": False, "answer": "private answer"},
            {"id": "he-query-new", "status": "completed", "category": "retrieval",
             "feature": "hebrew_niqqud", "correct": False, "prompt": "private question"},
            {"id": "simulated", "status": "failed", "simulated": True, "correct": False},
            {"id": "en-control", "status": "completed", "category": "retrieval", "correct": True, "elapsed_ms": 2},
        ]
        result = analyze_failures(measured)
        self.assertEqual(result["considered"], 3)
        self.assertEqual(result["excluded"], 1)
        bottleneck, = result["bottlenecks"]
        self.assertEqual(bottleneck["category"], "hebrew_niqqud")
        self.assertEqual(bottleneck["count"], 2)
        self.assertEqual(bottleneck["case_ids"], ["he-query-new"])
        self.assertTrue(bottleneck["recurring"])
        self.assertNotIn("private", json.dumps(result))
        proposal, = propose_improvements(result)
        self.assertEqual(proposal["recipe"], "hebrew-niqqud-normalization")
        self.assertEqual(proposal["state"], "proposed")
        self.assertTrue(any("note_terms" in risk for risk in proposal["risks"]))
        self.assertTrue(any("unicode.org/" in ref["url"] for ref in proposal["references"]))

    def test_proposals_are_typed_and_trace_unsupported_claims_separately(self):
        result = analyze_failures([
            {"id": "english", "status": "completed", "category": "answer", "correct": False, "hallucinations": 1},
            {"id": "tool", "status": "completed", "category": "tool_use", "correct": False},
            {"id": "workflow", "status": "completed", "category": "security", "correct": False},
            {"id": "code", "status": "failed", "category": "software", "correct": False},
            {"id": "backend", "status": "failed", "error": "model_unavailable", "correct": False},
            {"id": "slow", "status": "completed", "elapsed_ms": 15_000, "correct": True},
        ])
        kinds = {item["category"] for item in result["bottlenecks"]}
        self.assertTrue({"unsupported_claim", "infrastructure", "latency", "software_correctness"} <= kinds)
        proposals = propose_improvements(result)
        self.assertTrue({"prompts", "tools", "workflows", "application_code", "routing"}
                        <= {item["area"] for item in proposals})
        self.assertTrue(all(item["recipe"] is None for item in proposals))

    def test_operational_triage_neither_supplies_grades_nor_authorizes_a_recipe(self):
        analysis = analyze_failures([], operational_counts={"budget_exhausted": 7, "denied": 2, "unrecognized": 1})
        self.assertEqual(analysis["bottlenecks"], [])
        self.assertEqual([entry["code"] for entry in analysis["operational_triage"]], ["budget_exhausted", "denied"])
        proposals = propose_improvements(analysis)
        self.assertEqual({item["area"] for item in proposals}, {"routing", "workflows"})
        self.assertTrue(all(item["evidence"] == "operational_triage" and item["recipe"] is None for item in proposals))
        with self.assertRaises(ValueError):
            analyze_failures([], operational_counts={"deadline": 101})


class LocalAdviserTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_advice_cannot_replace_immutable_recipe(self):
        proposal, = propose_improvements(analyze_failures([
            {"id": "he", "status": "completed", "category": "retrieval", "feature": "hebrew_niqqud", "correct": False},
        ]))
        requests = []

        def local(request):
            requests.append(request)
            return httpx.Response(200, json={
                "choices": [{"message": {"content": '{"recipe":"unreviewed","analysis":"apply"}'}}],
                "usage": {"prompt_tokens": 86, "completion_tokens": 23},
            })

        result = await refine_proposal(proposal, model="qwen-test", model_url="http://127.0.0.1:11434/v1",
                                       max_tokens=4096, transport=httpx.MockTransport(local))
        self.assertEqual(result["recipe"], proposal["recipe"])
        self.assertEqual(result["adviser"]["status"], "ungraded")
        self.assertIsNone(result["adviser"]["advice"])
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.host, "127.0.0.1")
        with self.assertRaises(ValueError):
            await refine_proposal(proposal, model="qwen-test", model_url="http://localhost.example.org/v1",
                                  max_tokens=4096, transport=httpx.MockTransport(local))
        with self.assertRaises(ValueError):
            await refine_proposal(dict(proposal, recipe="publish"), model="qwen-test",
                                  model_url="http://127.0.0.1:11434/v1", max_tokens=4096)
        self.assertEqual(len(requests), 1)
