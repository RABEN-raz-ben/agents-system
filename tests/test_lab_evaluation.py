"""Independent Phase 6 evaluator and local-only model comparison checks."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

import httpx

from lab.evaluation import (FIXTURE, compare, evaluate_controls, evaluate_models, grade_observations,
                            grade_retrieval, load_dataset, retrieval_inputs)
from lab.pipeline import run_model_comparison
from lab.propose import analyze_failures, propose_improvements, refine_proposal
from lab.state import LabLedger
from memory import retrieval


def _rankings(inputs):
    output = {}
    for case in inputs:
        weighted = [(doc["id"], term, weight) for doc in case["documents"]
                    for term, weight in retrieval.index_terms(doc["title"], doc["content"])]
        output[case["id"]] = [key for key, _ in retrieval.rank(weighted, case["query"], case["limit"])]
    return output


@contextmanager
def inventory_fixture(behavior):
    """A private loopback protocol fixture. It performs no inference."""
    requests = []
    model = "synthetic-test"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, data):
            raw = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path != "/api/tags":
                self.send_error(404)
                return
            digest = "b" if behavior == "changed" and requests else "a"
            entry = {"name": model, "digest": digest * 64}
            if behavior == "remote_alias":
                entry["remote_model"] = "hosted"
            self.respond({"models": [] if behavior == "missing" else [entry]})

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request["model"])
            content = json.dumps({"analysis": "fixture", "risks": "fixture", "test_focus": "fixture"})
            response = {"choices": [{"message": {"content": content}}],
                        "usage": {"prompt_tokens": 15, "completion_tokens": 15}}
            if behavior != "missing_response_name":
                response["model"] = "different" if behavior == "wrong_response" else model
            self.respond(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield model, f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            thread.join()


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.dataset = load_dataset()

    def test_dataset_coverages_and_candidate_projection_excludes_scoring_rules(self):
        self.assertEqual(self.dataset.version, "1.0.0")
        self.assertEqual(len(self.dataset.digest), 64)
        self.assertEqual({row.category for row in self.dataset.cases},
                         {"retrieval", "answer", "research", "software", "tool_use", "security"})
        self.assertEqual({row.language for row in self.dataset.cases}, {"he", "en"})
        self.assertEqual({row.split for row in self.dataset.cases}, {"visible", "heldout"})
        candidates = retrieval_inputs(self.dataset)
        self.assertEqual(len(candidates), 9)
        self.assertTrue(all(set(case) == {"id", "query", "documents", "limit"} for case in candidates))
        self.assertNotIn("expected", json.dumps(candidates))
        trusted = self.dataset.cases[0]
        with self.assertRaises(TypeError):
            trusted.expected["top"] = "changing-the-oracle"
        with self.assertRaises(TypeError):
            trusted.request["documents"][0]["title"] = "changing-the-corpus"

    def test_duplicate_json_and_invalid_oracle_are_rejected(self):
        with TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "unsafe.json"
            fixture.write_text('{"schema":1,"schema":1,"version":"1.0.0","cases":[]}')
            with self.assertRaisesRegex(ValueError, "repeated field"):
                load_dataset(fixture)
            raw = json.loads(FIXTURE.read_bytes())
            raw["cases"][0]["expected"] = {"top": "absent-id"}
            fixture.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "scoring rule"):
                load_dataset(fixture)

    def test_paired_grading_reports_gains_and_preserves_control_failures(self):
        heldout = {case.id: case for case in self.dataset.cases
                   if case.category == "retrieval" and case.split == "heldout"}
        challenger_rankings = {identifier: [case.expected["top"]] if case.expected["top"] else []
                               for identifier, case in heldout.items()}
        champion_rankings = {identifier: [] if heldout[identifier].feature == "hebrew_niqqud" else ranking
                             for identifier, ranking in challenger_rankings.items()}
        champion = grade_retrieval(self.dataset, champion_rankings)
        challenger = grade_retrieval(self.dataset, challenger_rankings)
        self.assertEqual(champion["metrics"]["correct"], 4)
        self.assertEqual(challenger["metrics"]["correct"], 9)
        paired = compare(champion, challenger)
        self.assertTrue(paired["improved"])
        self.assertEqual(paired["delta"]["correct"], 5)
        self.assertEqual(len(paired["gains"]), 5)
        self.assertEqual(paired["regressions"], [])
        challenger_rankings["r17"] = []
        regressed = compare(champion, grade_retrieval(self.dataset, challenger_rankings))
        self.assertFalse(regressed["improved"])
        self.assertEqual(regressed["regressions"], ["r17"])

    def test_malformed_candidate_outputs_and_incompatible_reports_cannot_pass(self):
        inputs = retrieval_inputs(self.dataset)
        ranked = _rankings(inputs)
        champion = grade_retrieval(self.dataset, ranked)
        ranked["r11"] = ["forged-id"]
        del ranked["r12"]
        challenger = grade_retrieval(self.dataset, ranked)
        self.assertEqual(challenger["metrics"]["completed"], 7)
        self.assertEqual(challenger["metrics"]["missing"], 1)
        self.assertFalse(compare(champion, challenger)["measured"])
        self.assertFalse(compare(champion, dict(challenger, dataset_digest="f" * 64))["comparable"])
        self.assertFalse(compare(champion, dict(challenger, evidence="transport_fixture"))["comparable"])
        simulation = grade_retrieval(self.dataset, _rankings(inputs), evidence="transport_fixture")
        self.assertIsNone(simulation["metrics"]["accuracy"])
        self.assertFalse(compare(simulation, simulation)["measured"])

    def test_declared_claim_scoring_separates_accuracy_and_hallucination_flags(self):
        report = grade_observations(self.dataset, {"q11": {"text": "24.5 מעלות [S2] [S3]"},
                                                   "q12": {"text": "54 records [S1]"}}, categories={"research"})
        first, second = report["cases"]
        self.assertFalse(first["checks"]["required_claims"])
        self.assertTrue(first["checks"]["supporting_citations"])
        self.assertEqual(first["hallucinations"], 1)
        self.assertTrue(second["correct"])
        self.assertEqual(report["metrics"]["hallucination_cases"], 2)
        self.assertEqual(report["metrics"]["hallucination_flags"], 1)


class MeasuredPathsTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_comparison_and_adviser_require_stable_local_inventory_and_confirmed_replies(self):
        proposal, = propose_improvements(analyze_failures([
            {"id": "he", "status": "completed", "category": "retrieval", "feature": "hebrew_niqqud", "correct": False},
        ]))
        reasons = {"missing": "installed_loopback_model_unavailable", "remote_alias": "installed_loopback_model_unavailable",
                   "wrong_response": "local_response_unconfirmed", "missing_response_name": "local_response_unconfirmed",
                   "changed": "model_identity_changed", "stable": None}
        for behavior, reason in reasons.items():
            for entry_point in ("adviser", "compare"):
                with self.subTest(behavior=behavior, entry_point=entry_point), inventory_fixture(behavior) as fixture:
                    model, url, calls = fixture
                    if entry_point == "adviser":
                        result = await refine_proposal(proposal, model=model, model_url=url, max_tokens=4096)
                        adviser = result["adviser"]
                        self.assertEqual(adviser.get("reason"), reason)
                        if reason:
                            self.assertEqual((adviser["status"], adviser["advice"], adviser["evidence"]),
                                             ("blocked", None, "unverified_local_model"))
                        else:
                            self.assertEqual((adviser["status"], adviser["model_sha256"]),
                                             ("advisory", "sha256:" + "a" * 64))
                    else:
                        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger:
                            result = await run_model_comparison(ledger, [{"model": model}], allowed_models={model},
                                                                max_tokens=6000, timeout=10, url=url)
                            self.assertEqual(result["reason"], reason)
                            arm, = json.loads(Path(result["report"]).read_bytes())["reports"]
                            self.assertFalse(arm["simulated"])
                            if reason:
                                self.assertEqual((result["verdict"], arm["evidence"]), ("blocked", "unverified_local_model"))
                                self.assertIsNone(arm["metrics"]["accuracy"])
                                self.assertEqual(ledger.champions(), [])
                                self.assertEqual(ledger.learning_history(), [])
                                self.assertTrue(all("text" not in row for row in arm["cases"]))
                            else:
                                self.assertEqual(arm["model_identities"], {model: "sha256:" + "a" * 64})
                                self.assertEqual({r["confirmed_model"] for r in arm["cases"]}, {model})
                                self.assertEqual(len(ledger.champions()), 1)
                    if behavior in {"remote_alias", "missing"}:
                        self.assertEqual(calls, [])
                    elif behavior in {"wrong_response", "missing_response_name"}:
                        self.assertEqual(calls, [model])
                    else:
                        self.assertTrue(calls)

    async def test_real_controls_cover_revision_ingestion_tools_and_scope(self):
        report = await evaluate_controls(load_dataset())
        self.assertFalse(report["simulated"])
        self.assertEqual(report["metrics"]["cases"], 6)
        self.assertEqual(report["metrics"]["correct"], 6)
        self.assertEqual(report["metrics"]["test_pass_rate"], 1)
        self.assertEqual(report["metrics"]["tool_reliability"], 1)

    async def test_mock_and_injected_models_label_evidence_and_do_not_score_it(self):
        dataset = load_dataset()
        calls = []

        def handler(request):
            self.assertEqual(str(request.url), "http://127.0.0.1:21582/v1/chat/completions")
            self.assertNotIn("Authorization", request.headers)
            payload = json.loads(request.content)
            self.assertNotIn("expected", payload)
            self.assertEqual(payload["model"], "approved:7b")
            calls.append(payload)
            return httpx.Response(200, json={"choices": [{"message": {"content": "19"}}],
                                             "usage": {"prompt_tokens": 32, "completion_tokens": 2}})

        fixture = await evaluate_models(dataset, [{"model": "approved:7b", "prompt": "grounded"},
                                                  {"model": "approved:7b", "prompt": "compact",
                                                   "agent_profile": "evidence_reviewer"}],
                                         allowed_models={"approved:7b"}, url="http://127.0.0.1:21582/v1",
                                         max_tokens=3000, timeout=10, transport=httpx.MockTransport(handler))
        self.assertEqual(len(calls), 8)
        self.assertNotEqual(calls[0]["messages"][0], calls[4]["messages"][0])
        self.assertEqual([run["evidence"] for run in fixture["reports"]], ["transport_fixture"] * 2)
        self.assertEqual(fixture["reports"][0]["metrics"]["output_tokens"], 8)
        self.assertEqual(fixture["reports"][0]["metrics"]["cost_usd"], 0)
        self.assertFalse(fixture["comparison"]["measured"])
        self.assertFalse(fixture["comparison"]["improved"])
        mock = await evaluate_models(dataset, [{"model": "deterministic-v1", "provider": "mock"}],
                                      allowed_models=set(), max_tokens=3000, timeout=10)
        self.assertEqual(mock["reports"][0]["evidence"], "mock")
        self.assertIsNone(mock["reports"][0]["metrics"]["correct"])

    async def test_candidate_cannot_override_endpoint_provider_spend_or_profiles(self):
        dataset = load_dataset()
        args = {"allowed_models": {"approved:7b", "vendor-cloud"}}
        for invalid in ({"model": "unknown"}, {"model": "vendor-cloud"},
                        {"model": "approved:7b", "provider": "external"},
                        {"model": "approved:7b", "prompt": "unapproved prompt string"},
                        {"model": "approved:7b", "agent_profile": "custom"},
                        {"model": "approved:7b", "url": "http://example.test/v1"},
                        {"model": "approved:7b", "cost_limit": 5}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                await evaluate_models(dataset, [invalid], **args)
        for invalid in ("http://localhost:11434/v1", "http://example.test/v1", "http://127.0.0.1:123456/v1"):
            with self.subTest(url=invalid), self.assertRaisesRegex(ValueError, "loopback"):
                await evaluate_models(dataset, [{"model": "approved:7b"}], **args, url=invalid)


if __name__ == "__main__":
    unittest.main()
