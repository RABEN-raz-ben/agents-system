"""Exercise the website grader's provenance, immutable delivered bytes, policies and deny paths."""

import asyncio
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution.delivery import DeliveryService
from scripts import accept_website as gate
from tests.website_fixture import SOURCE, fixture_bytes


def real_result():
    row = {"status": "completed", "usage": {"calls": 2, "uncertain_calls": 0, "input_tokens": 100, "output_tokens": 100, "cost_usd": 0},
           "result": {"simulated": False}}
    calls = [{"kind": "model.call", "detail": {"provider": "local", "transport": "local", "simulated": False,
              "input_tokens": 50, "output_tokens": 50, "cost_usd": 0, "model": gate.MODEL, "node_id": s}}
             for s in ("design", "implementation")]
    return row, calls


def rendered():
    checks = [{"type": kind, "passed": True} for kind in ("http_status", *gate.CHECKS, "responsive")]
    return {"passed": True, "error": None, "viewports": [
        {"width": w, "status": 200, "document_width": w, "checks": deepcopy(checks)} for w in (390, 1280)]}


class WebsiteAcceptanceTests(unittest.TestCase):
    def test_model_stage_proof_rejects_simulated_wrong_and_unsettled_calls(self):
        row, events = real_result()
        self.assertEqual(gate.model_proof(row, events, gate.MODEL)["model_calls"], 2)
        for mutate in (lambda r, e:e.pop(), lambda r, e:e[1]["detail"].update(node_id="design"),
                       lambda r, e:e[1]["detail"].update(model="other"), lambda r, e:e[0]["detail"].update(simulated=True),
                       lambda r, e:r["usage"].update(uncertain_calls=1), lambda r, e:r["usage"].update(cost_usd=1),
                       lambda r, e:e[1]["detail"].update(provider="external"), lambda r, e:e[0]["detail"].update(transport="injected"),
                       lambda r, e:e[1]["detail"].update(input_tokens=0), lambda r, e:r["usage"].update(output_tokens=99),
                       lambda r, e:e[0]["detail"].update(cost_usd=False)):
            changed, calls = real_result()
            mutate(changed, calls)
            with self.assertRaises(gate.Failed):
                gate.model_proof(changed, calls, gate.MODEL)

    def test_independent_grade_requires_every_action_at_both_sizes(self):
        gate.grade_views(rendered())
        for mutate in (lambda r:r["viewports"].pop(), lambda r:r["viewports"][0]["checks"].pop(3),
                       lambda r:r["viewports"][0].update(document_width=1000),
                       lambda r:r["viewports"][1]["checks"][3].update(passed=False)):
            data = rendered()
            mutate(data)
            with self.assertRaises(gate.Failed):
                gate.grade_views(data)
        first, second = gate.challenge(), gate.challenge()
        self.assertNotEqual(first.actions[1].text, second.actions[1].text)
        self.assertNotIn(first.actions[1].text, gate.GOAL)

    def test_real_http_export_assets_and_delivery_policy_share_identity(self):
        service = DeliveryService()
        self.addCleanup(service.close)
        files = {name: data.encode() for name, data in SOURCE.items()}
        artifact = {**service.publish("website", files), "source_sha256": gate.fingerprint(files)}
        actual, headers = asyncio.run(gate.fetch_delivery(artifact, artifact["download_url"]))
        self.assertEqual(actual, files)
        self.assertIn("sandbox allow-scripts;", headers["index.html"]["content-security-policy"])
        self.assertIn("http://127.0.0.1:4173/", headers["app.js"]["content-security-policy"])
        self.assertNotIn(artifact["preview_url"], str(headers))
        for change in ({"source_sha256": "0"*64}, {"sha256": "0"*64}, {"preview_url": "http://example.invalid/"}):
            with self.assertRaises(gate.Failed):
                asyncio.run(gate.fetch_delivery({**artifact, **change}, artifact["download_url"]))
        with self.assertRaises(gate.Failed):
            fixture_bytes({**files, "app.js": b"unexpected"})
        expanded = {**files, "other.txt": b"unrequested"}
        extra = {**service.publish("website", expanded), "source_sha256": gate.fingerprint(expanded)}
        with self.assertRaisesRegex(gate.Failed, "standalone_source_inventory"):
            asyncio.run(gate.fetch_delivery(extra, extra["download_url"]))

    def test_independent_grade_also_requires_separate_delivery_policy_browser(self):
        exam = gate.challenge()
        files = {name: data.encode() for name, data in SOURCE.items()}
        headers = {name: {"content-type": "text/plain"} for name in files}
        protected = {**rendered(), "isolated_backend": True}
        with patch.object(gate, "check_browser", side_effect=[(rendered(), None), (protected, None)]) as invoke:
            gate.grade_export(object(), files, exam, headers)
        self.assertEqual(invoke.call_args_list[0].args[1], files)
        self.assertIn("site_grade.py", invoke.call_args_list[1].args[1])
        self.assertEqual(invoke.call_args_list[1].args[2].server, "python")
        with patch.object(gate, "check_browser", side_effect=[(rendered(), None), (rendered(), None)]):
            with self.assertRaisesRegex(gate.Failed, "isolated_delivery_policy_check"):
                gate.grade_export(object(), files, exam, headers)

    def test_blocked_preflight_never_submits_and_refuses_unpinned_images(self):
        with patch.object(gate.AcceptanceProfile, "inventory", return_value=(None, "model_missing")), patch.object(gate, "attempt") as submit:
            receipt = gate.measure(enabled=True)
            self.assertEqual(receipt["status"], "BLOCKED")
            self.assertEqual(receipt["attempts"], [])
            self.assertIn("pinned_loopback_model_unavailable", receipt["blockers"])
            submit.assert_not_called()
            with self.assertRaises(ValueError):
                gate.measure("relay:latest", True)

    def test_probe_cli_returns_blocked_receipt_without_opt_in(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"result.json"
            result = subprocess.run([sys.executable, "-m", "scripts.accept_website", "--output", str(path)],
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(path.is_file())
            import json
            receipt = json.loads(path.read_bytes())
            self.assertEqual((receipt["status"], receipt["attempts"]), ("BLOCKED", []))
            self.assertIn("inference_not_requested", receipt["blockers"])
