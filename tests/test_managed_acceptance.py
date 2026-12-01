"""Verify the independent evaluator against transport metadata and an unrelated observatory release."""

import asyncio
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx

from execution.app_package import package_files
from execution.app_schema import revision, validate_spec
from execution.delivery import DeliveryService
from models import Gateway, ModelError, RunBudget
from scripts import accept_managed_crm as gate
from tests.browser.run import check_application_download
from tests.test_app_package import inventory as observatory


def bundle(files):
    with BytesIO() as buf:
        with ZipFile(buf, "w") as archive:
            for path, data in files.items():
                archive.writestr(path, data)
        return buf.getvalue()


def observations():
    return {"status": "completed", "usage": {"calls": 1, "cost_usd": 0, "uncertain_calls": 0},
            "result": {"simulated": False, "application": {"candidate_revision": "a" * 64,
                       "tests": {"total": 3, "passed": 3, "failed": 0},
                       "provenance": [{"provider": "local", "role": "software_engineer",
                                       "model": gate.MODEL, "simulated": False}]}}}


class ManagedAcceptanceTests(unittest.TestCase):
    def test_browser_download_rejects_wrong_digest_size_or_origin(self):
        spec = validate_spec(observatory())
        files = package_files(spec)
        schema = revision(spec)
        delivery = DeliveryService()
        self.addCleanup(delivery.close)
        exported = delivery.publish("offline-check", files, entry=None)
        receipt = {"marker": "RELAY_APP_MANAGEMENT_PASS", "revision": schema, "link": exported["download_url"],
                   "release": json.loads(files["release.json"])["release_id"], "digest": exported["sha256"],
                   "bytes": exported["bytes"]}
        for changed, error in (({"digest": "0" * 64}, "differs from its receipt"),
                               ({"bytes": exported["bytes"] - 1}, "exceeds its declared size"),
                               ({"link": "https://example.invalid/project.zip"}, "Invalid application export receipt")):
            with self.subTest(error=error), self.assertRaisesRegex(RuntimeError, error):
                check_application_download("### Result\n" + json.dumps({**receipt, **changed}),
                                           {"spec": spec, "revision": schema}, {"revision": schema}, "unused")

    def test_preflight_and_unconfirmed_identity_never_invoke_inference(self):
        pin = "sha256:" + "1" * 64
        with TemporaryDirectory() as temp, patch.object(gate, "attempt") as attempt:
            for state in ("endpoint_unavailable", "model_missing", "identity_unverified", "digest_mismatch", "installed"):
                for authorized in (False, True):
                    if state == "installed" and authorized:
                        continue
                    observed = pin if state in {"installed", "digest_mismatch"} else None
                    with self.subTest(state=state, authorized=authorized), \
                            patch.object(gate.AcceptanceProfile, "inventory", return_value=(observed, state)), \
                            patch.object(gate, "managed_acceptance_host", return_value={"blockers": []}):
                        receipt = gate.measure(enabled=authorized, attempts=2, cli="playwright-cli", artifacts=Path(temp))
                        self.assertEqual(receipt["status"], "BLOCKED")
                        self.assertEqual(receipt["reason"], state if state != "installed" else "local_run_requires_opt_in")
                        self.assertEqual(receipt["attempts"], [])
                        self.assertEqual(receipt["model"]["digest"], observed)
                        self.assertEqual(receipt["readiness"]["ready_for_approved_attempt"], state == "installed")
            attempt.assert_not_called()

    def test_host_denials_precede_dispatch_with_an_installed_model(self):
        pin = "sha256:" + "1" * 64
        with TemporaryDirectory() as temp, patch.object(gate, "attempt") as attempt, \
                patch.object(gate.AcceptanceProfile, "inventory", return_value=(pin, "installed")):
            for code in ("unsupported_platform", "managed_isolation_unavailable", "browser_tools_unavailable"):
                with self.subTest(code=code), patch.object(gate, "managed_acceptance_host", return_value={"blockers": [code]}):
                    receipt = gate.measure(enabled=True, attempts=1, cli="playwright-cli", artifacts=Path(temp))
                    self.assertEqual((receipt["status"], receipt["attempts"], receipt["reason"]), ("BLOCKED", [], code))
            attempt.assert_not_called()

    def test_blocked_creation_records_followup_as_unsubmitted(self):
        async def unavailable(_root, receipt, _pin, _cli, _artifacts, _profile):
            receipt["turns"][0].update(submitted=True, run_error="model_unavailable")
            raise gate.Blocked("endpoint_unavailable")

        with TemporaryDirectory() as tmp, patch.object(gate.AcceptanceProfile, "inventory",
                return_value=("sha256:" + "1" * 64, "installed")), \
                patch.object(gate, "managed_acceptance_host", return_value={"blockers": []}), \
                patch.object(gate, "attempt", side_effect=unavailable):
            measured = gate.measure(enabled=True, attempts=2, cli="playwright-cli", artifacts=Path(tmp))
        self.assertEqual(measured["status"], "BLOCKED")
        self.assertEqual(len(measured["attempts"]), 1)
        first, second = measured["attempts"][0]["turns"]
        self.assertEqual((first["submitted"], first["status"], first["reason"]), (True, "BLOCKED", "endpoint_unavailable"))
        self.assertEqual(second, {"goal": "follow_up", "submitted": False,
                                  "status": "BLOCKED", "reason": "initial_acceptance_incomplete"})

    def test_local_identity_changes_and_missing_prerequisites_are_distinguished(self):
        pinned = ("sha256:" + "1" * 64, "installed")
        profile = gate.AcceptanceProfile("alternate:3b", expected_digest=pinned[0])
        with patch.object(gate.AcceptanceProfile, "inventory", return_value=(None, "endpoint_unavailable")), self.assertRaises(gate.Blocked):
            gate.confirm_inventory(pinned, profile)
        for state in ("installed", "digest_mismatch"):
            with self.subTest(state=state), patch.object(gate.AcceptanceProfile, "inventory", return_value=("sha256:" + "0" * 64, state)), \
                    self.assertRaisesRegex(gate.Failed, "local_model_identity_changed"):
                gate.confirm_inventory(pinned, profile)

    def test_opt_in_verifies_response_model_on_the_normal_local_gateway(self):
        settings = {"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": gate.MODEL, "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1"}
        for reported in (None, "other", gate.MODEL):
            with self.subTest(reported=reported):
                def reply(request):
                    self.assertEqual(json.loads(request.content)["model"], gate.MODEL)
                    body = {"choices": [{"message": {"content": "hello"}}]}
                    if reported is not None:
                        body["model"] = reported
                    return httpx.Response(200, json=body)
                gateway = Gateway.from_env(settings, transport=httpx.MockTransport(reply))
                call = gateway.generate(agent="research", system="Answer briefly", prompt="Say hello", budget=RunBudget())
                if reported == gate.MODEL:
                    self.assertEqual(asyncio.run(call).model, gate.MODEL)
                else:
                    with self.assertRaisesRegex(ModelError, "did not confirm"):
                        asyncio.run(call)

    def test_artifact_tree_is_private_including_parent_directories(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "private"
            target = gate.artifact_destination(root, 1, "initial")
            for path in (root, target.parent, target):
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            target.parent.chmod(0o755)
            with self.assertRaisesRegex(gate.Failed, "private_artifact_directory_required"):
                gate.artifact_destination(root, 1, "follow_up")

    def test_strict_local_provider_refuses_ambiguous_identity_before_reporting_output(self):
        settings = gate.DEFAULT_PROFILE.settings()
        model = settings["MODEL_LOCAL_NAME"]
        for stream in (False, True):
            def reply(request):
                body = ('{"model":"different","model":' + json.dumps(model) +
                        ',"choices":[{"message":{"content":"x"},"delta":{"content":"x"}}]}')
                if stream:
                    return httpx.Response(200, text="data: " + body + "\n\ndata: [DONE]\n\n",
                                          headers={"content-type": "text/event-stream"})
                return httpx.Response(200, text=body, headers={"content-type": "application/json"})
            gateway = Gateway.from_env(settings, transport=httpx.MockTransport(reply))
            async def unexpected_delta(*_):
                self.fail("Ambiguous identity must stop before publishing a chunk")
            with self.subTest(stream=stream), self.assertRaisesRegex(ModelError, "ambiguous fields"):
                asyncio.run(gateway.generate(agent="research", system="Answer briefly", prompt="Test",
                                             budget=RunBudget(), on_delta=unexpected_delta if stream else None))

    def test_provenance_requires_no_simulation_uncertain_calls_or_external_charges(self):
        self.assertEqual(gate.model_proof(observations())["candidate_revision"], "a" * 64)
        for part, key, value in (("usage", "cost_usd", 0.1), ("usage", "uncertain_calls", 1),
                                 ("usage", "calls", 2), ("result", "simulated", True),
                                 ("call", "provider", "mock"), ("call", "simulated", True),
                                 ("call", "model", "different-local")):
            with self.subTest(key=key, value=value), self.assertRaises(gate.Failed):
                row = observations()
                target = row["result"]["application"]["provenance"][0] if part == "call" else row[part]
                target[key] = value
                gate.model_proof(row)

    def test_independent_schema_and_portable_release_identities_and_privacy(self):
        spec = validate_spec(observatory())
        files = package_files(spec)
        data = bundle(files)
        manifest = json.loads(files["release.json"])
        schema, release = revision(spec), manifest["release_id"]
        self.assertNotEqual(schema, release)
        self.assertEqual(gate.archive_grade(data, spec, schema, release, []), files)
        for candidate, expected_release, private, error in (
            (release, release, [], "release_revision_mismatch"),
            (schema, schema, [], "release_identity_mismatch"),
            (schema, release, ["Transit instrument canary"], "release_contains_private_data"),
        ):
            augmented = validate_spec(dict(spec, title="Transit instrument canary")) if private else spec
            payload = package_files(augmented)
            if private:
                candidate, expected_release = revision(augmented), json.loads(payload["release.json"])["release_id"]
            with self.subTest(error=error), self.assertRaisesRegex(gate.Failed, error):
                gate.archive_grade(bundle(payload), augmented, candidate, expected_release, private)

    def test_self_consistent_archive_still_must_contain_only_trusted_executables(self):
        spec = validate_spec(observatory())
        files = package_files(spec)
        files["run.py"] += b"\n"
        core = {"version": 1, "schema_revision": revision(spec),
                "files": {p: sha256(data).hexdigest() for p, data in files.items() if p != "release.json"}}
        release = sha256(gate.canonical(core) + b"\n").hexdigest()
        files["release.json"] = gate.canonical({**core, "release_id": release})
        with self.assertRaisesRegex(gate.Failed, "untrusted_release_executable"):
            gate.archive_grade(bundle(files), spec, revision(spec), release, [])

    def test_independent_install_and_migration_probe_uses_actual_portable_observatory(self):
        old = validate_spec(observatory())
        new = deepcopy(old)
        new["fields"].append({"key": "bin", "type": "text", "required": True, "label": "Bin", "default": "A"})
        sample = {"name": "Survey dial", "state": "stored"}
        with TemporaryDirectory() as temp:
            old_revision = record_id = None
            for application in (old, validate_spec(new)):
                files = package_files(application)
                release = json.loads(files["release.json"])["release_id"]
                candidate = revision(application)
                reviewed = gate.archive_grade(bundle(files), application, candidate, release, [])
                found = asyncio.run(gate.portable_grade(reviewed, Path(temp), {
                    "base_revision": old_revision, "candidate_revision": candidate}, release, record_id,
                    sample=sample, migrated_defaults={"bin": "A"}))
                self.assertIs(type(found), int)
                if record_id is not None:
                    self.assertEqual(found, record_id)
                old_revision, record_id = candidate, found


class ManagedCliTransportTests(unittest.TestCase):
    @staticmethod
    def invoke_confined_cli():
        """Child process entry point. Keep the socket audit hook confined to this invocation."""
        import logging
        import sys

        nonlocal_attempts = []

        def guard(event, arguments):
            if event == "socket.connect":
                address = arguments[1]
                if not isinstance(address, tuple):  # Private Unix broker socket.
                    return
                host = address[0]
            elif event == "socket.getaddrinfo":
                host = arguments[0]
            else:
                return
            if host not in ("127.0.0.1", "::1", b"127.0.0.1", b"::1"):
                nonlocal_attempts.append(event)
                raise PermissionError("Synthetic CRM check requires literal loopback")

        sys.addaudithook(guard)
        logging.basicConfig(format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.INFO)
        # The exercised paths end before any browser or private app worker is needed.
        with patch.object(gate, "managed_acceptance_host", return_value={"blockers": []}):
            status = gate.main()
        print("NONLOCAL_ATTEMPTS", len(nonlocal_attempts))
        raise SystemExit(status)

    def test_preflight_and_wrong_response_identity_through_cli_and_private_broker(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import os
        import subprocess
        import sys
        from threading import Thread

        name = "synthetic-cli-model:8b"
        digest = "sha256:" + "b" * 64
        requests = []

        class WrongModelService(BaseHTTPRequestHandler):
            def reply(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                requests.append(("GET", self.path, self.headers.get("Authorization"), None))
                self.reply({"models": [{"name": name, "digest": digest}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(("POST", self.path, self.headers.get("Authorization"), body["model"]))
                self.reply({"model": "wrong-test-name", "choices": [{"message": {"content": "PRIVATE_TEST_REPLY"}}]})

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), WrongModelService) as server, TemporaryDirectory() as tmp:
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/v1"
                for mode, exit_code in (("--preflight", 0), ("--run-local-model", 1)):
                    target = Path(tmp) / (mode[2:] + ".json")
                    requests.clear()
                    child = subprocess.run([
                        sys.executable, "-c", "from tests.test_managed_acceptance import ManagedCliTransportTests as T; "
                        "T.invoke_confined_cli()", mode, "--attempts", "2", "--model", name,
                        "--endpoint", url, "--expected-digest", digest, "--output", str(target),
                    ], cwd=Path(gate.__file__).resolve().parents[1], capture_output=True, text=True, timeout=35,
                        env={k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR") if k in os.environ})
                    self.assertEqual(child.returncode, exit_code, child.stderr)
                    self.assertIn("NONLOCAL_ATTEMPTS 0", child.stdout)
                    self.assertFalse(target.with_suffix(".artifacts").exists())
                    raw = target.read_text()
                    self.assertNotIn("PRIVATE_TEST_REPLY", raw)
                    receipt = json.loads(raw)
                    self.assertEqual((receipt["model"]["endpoint"], receipt["model"]["name"], receipt["model"]["digest"]),
                                     (url, name, digest))
                    inventory_read = ("GET", "/api/tags", None, None)
                    if mode == "--preflight":
                        self.assertEqual((receipt["status"], receipt["evidence_class"], receipt["attempts"]),
                                         ("READY", "preflight_only", []))
                        self.assertEqual(requests, [inventory_read])
                        continue
                    self.assertEqual(requests, [inventory_read] * 3 + [("POST", "/v1/chat/completions", None, name)])
                    self.assertEqual((receipt["status"], receipt["attempt_limit"]), ("FAILED", 2))
                    attempt, = receipt["attempts"]
                    first, second = attempt["turns"]
                    self.assertEqual((first["submitted"], first["run_error"], first["accounted_calls"],
                                      first["uncertain_calls"], first["model_replies"], first["cost_usd"]),
                                     (True, "model_identity_unconfirmed", 1, 1, 0, 0))
                    self.assertEqual((second["submitted"], second["status"]), (False, "BLOCKED"))
                    self.assertNotIn("candidate_revision", first)
                    self.assertNotIn("/engineering/approval", child.stderr)
                    self.assertNotIn("/engineering/actions", child.stderr)
                    self.assertIn("/messages", child.stderr)
            finally:
                server.shutdown()
                worker.join()
