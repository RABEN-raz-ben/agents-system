"""Check Cloud gate opt-in, independent downloaded bytes and full-stack browser criteria."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution.development_lock import resolve
from scripts import accept_development as gate


class DevelopmentAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    def test_preflight_requires_opt_in_and_pinned_runtime_before_exercising_service(self):
        with patch.object(gate, "exercise") as exercise:
            receipt = gate.measure("acquisition", False, None)
            self.assertEqual(receipt["status"], "BLOCKED")
            self.assertEqual(receipt["blockers"], ["explicit_wheel_download_opt_in_required"])
            self.assertFalse(receipt["executed"])
            receipt = gate.measure("runtime", True, None)
            self.assertEqual(receipt["blockers"], ["immutable_local_image_id_required"])
            self.assertEqual(receipt["model"]["calls"], 0)
            with patch.dict(gate.os.environ, {"HTTPS_PROXY": ""}):
                missing = gate.measure("acquisition", True, None, cloud_registry_proxy=True)
            self.assertEqual(missing["status"], "BLOCKED")
            self.assertEqual(missing["blockers"], ["cloud_registry_proxy_unavailable"])
            exercise.assert_not_called()

    async def test_download_verifies_actual_loopback_zip_contents_and_digest(self):
        delivery = gate.ObservedDelivery()
        files = {p: s.encode() for p, s in gate.FILES.items()}
        try:
            for expected, snapshot in ((True, files), (False, dict(files, **{"app.js": b"changed"}))):
                published = delivery.publish("test", snapshot, entry=None)
                artifact = {k: published[k] for k in ("sha256", "bytes", "files")}
                result = {"artifact": {**artifact, "kind": "source-zip"}, "delivery": published}
                if expected:
                    self.assertEqual(await gate.verify_archive(result, delivery.last_url), published["sha256"])
                    with self.assertRaisesRegex(gate.CriterionFailed, "unexpected_delivery_origin"):
                        await gate.verify_archive(result, "http://127.0.0.1:1/")
                    bad = dict(result, artifact=dict(result["artifact"], sha256="a"*64))
                    with self.assertRaisesRegex(gate.CriterionFailed, "download_digest_mismatch"):
                        await gate.verify_archive(bad, delivery.last_url)
                else:
                    with self.assertRaisesRegex(gate.CriterionFailed, "archive_contents_mismatch"):
                        await gate.verify_archive(result, delivery.last_url)
        finally:
            await asyncio.to_thread(delivery.close)

    def test_build_requires_python_javascript_and_html_checks(self):
        compile_step = {"argv": ["python", "-m", "compileall", "-q", "."], "exit_code": 0}
        js_step = {"argv": ["node", "--check", "app.js"], "exit_code": 0}
        html_step = {"argv": ["dev-check-html", "index.html"], "exit_code": 0}
        gate.check_commands("build", [compile_step, js_step, html_step])
        for incomplete in ([js_step, html_step], [compile_step, js_step, dict(html_step, exit_code=1)]):
            with self.subTest(steps=incomplete), self.assertRaisesRegex(gate.CriterionFailed, "required_commands"):
                gate.check_commands("build", incomplete)

    def test_render_gate_requires_backend_and_dynamic_assertion_at_both_widths(self):
        views = [{"width": width, "status": 200,
                  "checks": [{"type": "http_status", "passed": True}, {"type": "expect_text", "passed": True}]}
                 for width in (390, 1280)]
        receipt = {"browser": {"isolated_backend": True, "passed": True, "viewports": views}}
        gate.check_serve(receipt)
        views[1]["checks"].pop()
        with self.assertRaisesRegex(gate.CriterionFailed, "browser_assertion_missing"):
            gate.check_serve(receipt)
        self.assertNotIn(gate.MARKER, gate.FILES["index.html"] + gate.FILES["app.js"])

    async def test_live_http_fixture_import_and_manifest_resolution_without_download(self):
        with TemporaryDirectory(prefix="development-test-", dir="/tmp") as tmp:
            async with gate.services(Path(tmp), None) as (client, _):
                (await client.post("/api/projects", json={"id": gate.PROJECT, "title": "Offline fixture"})).raise_for_status()
                await gate.action(client, "files.import", {"files": gate.FILES}, approved=True)
                plan = await gate.action(client, "environment.inspect", {})
                self.assertEqual(plan["profile"], "bottle-web")
                expected = resolve({p: text.encode() for p, text in gate.FILES.items()})
                self.assertEqual(len(plan["packages"]), 1)
                gate.check_package(plan["packages"][0])
                self.assertEqual(plan["packages"][0]["url"], expected[0]["url"])
