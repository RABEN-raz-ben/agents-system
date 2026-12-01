import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from lab.evaluation import evaluate_models, load_dataset
from lab.model_policy import derive_policies, input_class, validate_policy
from lab.model_study import _assess_candidate, run_model_study
from lab.state import LabLedger


class ModelStudyTests(unittest.IsolatedAsyncioTestCase):
    def test_only_consistently_observed_visible_failures_can_generate_policies(self):
        dataset = load_dataset()
        cases = [c for c in dataset.cases if c.split == "visible" and c.category in {"answer", "research"}]
        def repeat(extra):
            return {"split": "visible", "dataset_digest": dataset.digest, "evidence": "local_model",
                    "config": {"model": "fast"}, "simulated": False,
                    "cases": [{"id": c.id, "status": "completed", "checks": {
                        "exact_answer": c.category != "answer", "required_claims": extra}} for c in cases]}
        results = [repeat(True), repeat(False)]
        issues, candidates = derive_policies(dataset, results, "careful")
        self.assertEqual(issues, {"exact_answer": 1})
        self.assertEqual(dict(candidates)["prompt"]["checklist"], ["exact_answer"])
        self.assertEqual(dict(candidates)["model-routing"]["routes"], {"plain": "careful"})
        results[0]["split"] = "heldout"
        self.assertEqual(derive_policies(dataset, results, "careful"), ({}, []))
        for invalid in ({"checklist": ["unknown"], "routes": {}}, {"checklist": [], "routes": {"plain": "other"}},
                        {"checklist": [], "routes": {}, "max_cost_usd": 1}):
            with self.assertRaises(ValueError):
                validate_policy(invalid, {"fast"})

    async def test_transport_runs_conditional_model_and_instruction_without_qualifying(self):
        dataset = load_dataset()
        calls = []
        def handler(request):
            row = json.loads(request.content)
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("expected", row)
            calls.append(row)
            return httpx.Response(200, json={"model": row["model"], "choices": [{"message": {"content": "19"}}],
                                            "usage": {"prompt_tokens": 12, "completion_tokens": 1}})
        transport = httpx.MockTransport(handler)
        incumbent = {"checklist": [], "routes": {}}
        challenger = {"checklist": ["supporting_citations"], "routes": {"referenced": "careful"}}
        options = {"allowed_models": {"fast", "careful"}, "max_tokens": 6000, "timeout": 10, "transport": transport}
        report = await evaluate_models(dataset, [{"model": "fast"}]*2, policies=[incumbent, challenger], **options)
        self.assertFalse(report["comparison"]["improved"])
        for trial, submitted in zip(report["reports"], [calls[:4], calls[4:]]):
            self.assertEqual([row["confirmed_model"] for row in trial["cases"]], [c["model"] for c in submitted])
            self.assertEqual(trial["evidence"], "transport_fixture")
        first, second = calls[:4], calls[4:]
        self.assertEqual({c["model"] for c in first}, {"fast"})
        self.assertEqual({c["model"] for c in second}, {"fast", "careful"})
        for c in second:
            expected = "careful" if input_class(c["messages"][1]["content"]) == "referenced" else "fast"
            self.assertEqual(c["model"], expected)
            self.assertIn("source identifiers", c["messages"][0]["content"])
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger:
            result = await run_model_study(ledger, model="fast", alternate="careful", url="http://127.0.0.1:63001/v1",
                                           max_tokens=12000, timeout=10, transport=transport)
            self.assertEqual((result["verdict"],result["candidates"],result["evidence"]),
                             ("inconclusive", [], "transport_fixture"))

    def test_route_credit_requires_gain_on_different_confirmed_model_bytes(self):
        # Synthetic comparator inputs isolate attribution from any model or network.
        fast, other = "f" * 64, "a" * 64
        pins = {"fast": fast, "careful": other, "alias": fast}
        def arm(first, second):
            return {"metrics": {"completed": 2, "cases": 2}, "cases": [
                {"id": key, "confirmed_model": model, "status": "completed"}
                for key, model in (("plain", first), ("referenced", second))]}
        def grade(alternate, gained):
            return _assess_candidate("model-routing", {"routes": {"referenced": alternate}, "checklist": []},
                                     {"reports": [arm("fast", "fast"), arm("fast", alternate)],
                                      "comparison": {"measured": True, "improved": True,
                                                     "gains": [gained], "regressions": []}}, pins)
        for alternate, gained in (("careful", "plain"), ("alias", "referenced"), ("fast", "referenced")):
            with self.subTest(alternate=alternate, gained=gained):
                result = grade(alternate, gained)
                self.assertEqual(result["verdict"], "inconclusive")
                self.assertEqual(result["comparison"]["changed_model_gains"], [])
                self.assertFalse(result["comparison"]["improved"])
        result = grade("careful", "referenced")
        self.assertEqual(result["verdict"], "qualified_for_review")
        self.assertEqual(result["arms"][1]["counts"], {"fast": 1, "careful": 1})
        self.assertEqual(result["comparison"]["changed_model_gains"], ["referenced"])
        for unconfirmed in (None, "not-in-inventory"):
            self.assertEqual(grade(unconfirmed, "referenced")["verdict"], "blocked")

    async def test_missing_identity_is_not_counted_or_used_to_generate_candidates(self):
        def wrong_identity(request):
            return httpx.Response(200, json={"model": "different", "choices": [{"message": {"content": "19"}}]})
        transport = httpx.MockTransport(wrong_identity)
        study = await evaluate_models(load_dataset(), [{"model": "fast"}], allowed_models={"fast"},
                                      policies=[{"checklist": [], "routes": {}}], transport=transport)
        self.assertTrue(all(r["status"] == "failed" and r["confirmed_model"] is None
                            for r in study["reports"][0]["cases"]))
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger:
            with patch("lab.model_study.derive_policies") as derive:
                result = await run_model_study(ledger, model="fast", alternate="careful",
                                               url="http://127.0.0.1:63001/v1", transport=transport,
                                               max_tokens=12000, timeout=10)
            derive.assert_not_called()
            self.assertEqual((result["verdict"], result["reason"]), ("blocked", "visible_reproduction_incomplete"))

    async def test_incomplete_candidate_does_not_mask_other_arm_results(self):
        policy = {"routes": {}, "checklist": []}
        async def measure(dataset, configs, *, policies, split, **kwargs):
            if split == "visible":
                return {"reports": [{"metrics": {"completed": 1, "cases": 1}, "evidence": "local_model"}]}
            if policies[1]["routes"]:
                raise TimeoutError
            case = {"id": "plain", "confirmed_model": "fast", "status": "completed"}
            return {"reports": [{"cases": [case], "metrics": {"completed": 1, "cases": 1}}] * 2,
                    "comparison": {"measured": True, "improved": True, "regressions": [], "gains": ["plain"]}}
        # Synthetic reports and inventory isolate bookkeeping. No real inference or provider calls are made.
        proposals = [("prompt", policy), ("model-routing", {"routes": {"plain": "careful"}, "checklist": []})]
        with TemporaryDirectory() as home, LabLedger(Path(home)) as ledger, patch(
                "lab.model_study.derive_policies", return_value=({}, proposals)), patch(
                "lab.model_study.evaluate_models", side_effect=measure), patch(
                "lab.model_study.installed_identities", return_value={"fast": "f" * 64, "careful": "a" * 64}):
            result = await run_model_study(ledger, model="fast", alternate="careful", max_tokens=12000, timeout=10,
                                           url="http://127.0.0.1:63001/v1")
        self.assertEqual((result["verdict"], result["reason"]), ("blocked", "incomplete_candidate_arms"))
        first, second = result["candidates"]
        self.assertEqual((first["verdict"], second["verdict"]), ("qualified_for_review", "blocked"))
        self.assertEqual(second["reason"], "study_deadline")
        self.assertTrue(first["comparison"]["measured"])
        self.assertIsNone(second["comparison"])
