from email.message import Message
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from zipfile import ZipFile
import json

from pydantic import ValidationError

from execution import delivery
from execution.browser import BrowserCheck, check_browser
from execution.browser_driver import BROWSER_DRIVER


class DeliveryTests(TestCase):
    def setUp(self):
        listener = Mock(server_port=45431)
        patcher = patch.object(delivery, "_Listener", return_value=listener)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = delivery.DeliveryService()
        self.addCleanup(self.service.close)

    def response(self, url, *, host="127.0.0.1:45431", dest=None):
        headers = Message()
        headers["Host"] = host
        if dest:
            headers["Sec-Fetch-Dest"] = dest
        return self.service.response(headers, urlsplit(url).path)

    def test_source_receipt_and_preview_have_separate_safe_responses(self):
        source = {"index.html": b"<h1>Notes</h1>", "app.js": b"void 0", "app.py": b"print(1)"}
        result = self.service.publish("project", source)
        self.assertEqual(result["files"], 3)
        status, body, headers = self.response(result["download_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn("attachment;", headers["Content-Disposition"])
        self.assertEqual(sha256(body).hexdigest(), result["sha256"])
        with ZipFile(BytesIO(body)) as archive:
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, source)

        base = result["preview_url"]
        status, body, headers = self.response(base)
        self.assertEqual(status, 200)
        self.assertIn(b'<iframe title="Generated project preview" sandbox="allow-scripts"', body)
        self.assertNotIn(b"<h1>Notes</h1>", body)
        self.assertIn("frame-src http://127.0.0.1:", headers["Content-Security-Policy"])
        self.assertEqual(self.response(base + "content/index.html")[0], 404)
        status, body, headers = self.response(base + "content/index.html", dest="iframe")
        self.assertEqual((status, body), (200, source["index.html"]))
        self.assertIn("sandbox allow-scripts", headers["Content-Security-Policy"])
        self.assertIn("connect-src 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", headers["Content-Security-Policy"])
        self.assertEqual(self.response(base + "content/app.js")[2]["Access-Control-Allow-Origin"], "null")
        self.assertEqual(self.response(base + "content/app.py")[0], 404)

    def test_denies_wrong_host_invalid_paths_and_expired_links(self):
        result = self.service.publish("project", {"index.html": b"test"})
        base = result["preview_url"]
        self.assertEqual(self.response(base, host="untrusted.local:45431")[0], 404)
        self.assertEqual(self.response(base + "content/%2e%2e/index.html", dest="iframe")[0], 404)
        self.assertEqual(self.response(base + "content/.env", dest="iframe")[0], 404)
        child_token = next(iter(self.service._publications))
        deadline = self.service._publications[child_token].expires
        with patch.object(delivery.time, "monotonic", return_value=deadline + 1):
            self.assertEqual(self.response(base)[0], 404)
            self.assertEqual(self.response(result["download_url"])[0], 404)

    def test_zip_refuses_unsafe_names_and_preview_stays_inside_build_directory(self):
        for path in ("../file", "/absolute.html", "nested/.env", ".git/config", "a\\b.html", "a/./b", "server.key"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.service.publish("project", {path: b"data"})
        result = self.service.publish("project", {"app.js": b"source", "dist/index.html": b"generated"},
                                      entry="dist/index.html")
        self.assertEqual(self.response(result["preview_url"] + "content/dist/index.html", dest="iframe")[0], 200)
        self.assertEqual(self.response(result["preview_url"] + "content/app.js")[0], 404)
        self.assertIsNone(self.service.publish("project", {"api.py": b"body"})["preview_url"])

    def test_screen_receipt_requires_png_and_stays_attachment_only(self):
        with self.assertRaises(ValueError):
            self.service.publish_screenshot("project", b"not a PNG")
        png = b"\x89PNG\r\n\x1a\nfixture"
        result = self.service.publish_screenshot("project", png)
        status, body, headers = self.response(result["screenshot_url"])
        self.assertEqual((status, body, headers["Content-Type"]), (200, png, "image/png"))
        self.assertIn("attachment;", headers["Content-Disposition"])
        self.assertEqual(result["sha256"], sha256(png).hexdigest())

    def test_project_and_screenshot_publish_together_or_leave_capacity_available(self):
        source = {"index.html": b"<h1>Notes</h1>"}
        png = b"\x89PNG\r\n\x1a\npaired fixture"
        with patch.object(delivery, "MAX_PUBLICATIONS", 1):
            with self.assertRaisesRegex(RuntimeError, "limit reached"):
                self.service.publish("project", source, screenshot=png)
            source_only = self.service.publish("project", source, entry=None)
            self.assertIsNone(source_only["preview_url"])
            self.assertEqual(self.response(source_only["download_url"])[0], 200)
        with self.assertRaises(ValueError):
            self.service.publish("project", source, screenshot=b"invalid")
        paired = self.service.publish("project", source, screenshot=png)
        self.assertEqual(self.response(paired["preview_url"])[0], 200)
        self.assertEqual(self.response(paired["download_url"])[0], 200)
        self.assertEqual(self.response(paired["screenshot"]["screenshot_url"])[1], png)


class BrowserProtocolTests(TestCase):
    def test_browser_denies_external_navigation_and_untyped_actions(self):
        for record in (
            {"path": "https://example.invalid/"}, {"path": "//example.invalid"},
            {"path": "/%5c%5cexample.invalid"}, {"path": "/%2e%2e/secret"},
            {"server": "python", "entry": "../../host.py"}, {"entry": "/tmp"},
            {"actions": [{"type": "evaluate", "script": "console.log(1)"}]},
            {"actions": [{"type": "click", "selector": "button", "text": "extra field"}]},
            {"actions": [{"type": "expect_text", "selector": "button", "text": " "}]},
            {"actions": [{"type": "navigate", "path": "file:///etc/passwd"}]},
            {"actions": [{"type": "expect_direction", "direction": "other"}]},
            {"actions": [{"type": "expect_label", "selector": "#name", "text": ""}]},
            {"viewports": [390, 390]}, {"viewports": [100000]},
        ):
            with self.subTest(record=record), self.assertRaises(ValidationError):
                BrowserCheck.model_validate(record)
        compile(BROWSER_DRIVER, "<sandbox browser driver>", "exec")

    def test_typed_click_fill_and_result_require_real_receipt_fields(self):
        check = BrowserCheck.model_validate({"viewports": [390], "actions": [
            {"type": "fill", "selector": "input", "text": "note"}, {"type": "click", "selector": "button"},
            {"type": "expect_text", "selector": "p", "text": "note"},
            {"type": "expect_label", "selector": "input", "text": "שם"},
            {"type": "expect_direction", "direction": "rtl"},
        ]})
        result = {"passed": True, "error": None, "screenshot": True, "isolated_backend": False, "viewports": [{
            "width": 390, "height": 800, "document_width": 390, "status": 200,
            "checks": [{"type": action, "passed": True} for action in
                       ("http_status", "fill", "click", "expect_text", "expect_label", "expect_direction", "responsive")],
        }]}
        bitmap = b"\x89PNG\r\n\x1a\nfixture"
        response = SimpleNamespace(exit_code=0, stdout=json.dumps(result), duration_ms=17,
                                   artifacts={"preview.png": bitmap})
        sandbox = Mock()
        sandbox.run.return_value = response
        receipt, screenshot = check_browser(sandbox, {"index.html": b"data"}, check)
        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["screenshot_sha256"], sha256(bitmap).hexdigest())
        self.assertEqual(screenshot, bitmap)
        self.assertEqual(sandbox.run.call_args.args[1][0], "browser")
        self.assertEqual(json.loads(sandbox.run.call_args.args[1][1])["actions"][0]["type"], "fill")

        result["diagnostics"] = {"console_errors": 0, "uncaught_exceptions": 1, "network_failures": 0, "http_errors": 0}
        response.stdout = json.dumps(result)
        receipt, _ = check_browser(sandbox, {}, check)
        self.assertFalse(receipt["passed"])
        result["diagnostics"]["uncaught_exceptions"] = 0
        result["viewports"][0]["checks"][1]["passed"] = False
        response.stdout = json.dumps(result)
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["error"], "invalid_browser_receipt")
        self.assertIsNone(screenshot)
        response.stdout = json.dumps({"passed": False, "error": "chromium_unavailable", "screenshot": False,
                                      "viewports": [], "isolated_backend": False})
        response.artifacts = {}
        receipt, screenshot = check_browser(sandbox, {}, check)
        self.assertEqual(receipt["error"], "chromium_unavailable")
        self.assertIsNone(screenshot)

    def test_dynamic_browser_requires_attested_backend_split(self):
        check = BrowserCheck(server="python", entry="app.py", viewports=[390])
        bitmap = b"\x89PNG\r\n\x1a\nfixture"
        report = {"passed": True, "error": None, "screenshot": True, "isolated_backend": False, "viewports": [{
            "width": 390, "height": 800, "document_width": 390, "status": 200,
            "checks": [{"type": "http_status", "passed": True}, {"type": "responsive", "passed": True}],
        }]}
        sandbox = Mock()
        outcome = SimpleNamespace(exit_code=0, stdout=json.dumps(report), duration_ms=10,
                                  artifacts={"preview.png": bitmap})
        sandbox.run.return_value = outcome
        receipt, png = check_browser(sandbox, {}, check)
        self.assertFalse(receipt["passed"])
        self.assertIsNone(png)

        report["isolated_backend"] = True
        outcome.stdout = json.dumps(report)
        receipt, png = check_browser(sandbox, {}, check, wheels={"example.whl": b"trusted fixture"})
        self.assertTrue(receipt["passed"])
        self.assertTrue(receipt["isolated_backend"])
        self.assertEqual(png, bitmap)
        self.assertEqual(sandbox.run.call_args.kwargs["wheels"], {"example.whl": b"trusted fixture"})
        with self.assertRaises(ValueError):
            check_browser(sandbox, {}, BrowserCheck(), wheels={"example.whl": b"trusted fixture"})
