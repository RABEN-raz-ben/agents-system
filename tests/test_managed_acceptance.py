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

    def test_only_confirmed_refusal_distinguished_from_unknown_or_nonlocal_inventory(self):
        cases = [(ConnectionRefusedError, "loopback_connection_refused"),
                 (TimeoutError, "local_inventory_unverified"), (ValueError, "local_inventory_unverified")]
        for failure, expected in cases:
            with self.subTest(expected=expected, error=failure), patch.object(gate, "installed_model_digest", side_effect=failure):
                self.assertEqual(gate.inventory(), (None, expected))
        with patch.object(gate, "installed_model_digest", return_value=None):
            self.assertEqual(gate.inventory(), (None, "local_identity_unconfirmed"))

    def test_preflight_and_unconfirmed_identity_never_invoke_inference(self):
        with TemporaryDirectory() as temp, patch.object(gate, "attempt") as attempt:
            for enabled, state in ((False, "installed"), (True, "local_identity_unconfirmed"), (True, "local_inventory_unverified")):
                with self.subTest(state=state), patch.object(gate, "inventory", return_value=(None, state)):
                    measured = gate.measure(enabled=enabled, attempts=2, cli="playwright-cli", artifacts=Path(temp))
                    self.assertEqual(measured["status"], "BLOCKED")
                    self.assertEqual(measured["attempts"], [])
            attempt.assert_not_called()

    def test_blocked_creation_records_followup_as_unsubmitted(self):
        async def absent(_root, receipt, _pin, _cli, _artifacts):
            receipt["turns"][0].update(submitted=True, run_error="model_unavailable")
            raise gate.Blocked("installed_loopback_model_unavailable")

        with TemporaryDirectory() as tmp, patch.object(gate, "inventory", return_value=(None, "loopback_connection_refused")), \
                patch.object(gate, "attempt", side_effect=absent):
            measured = gate.measure(enabled=True, attempts=2, cli="playwright-cli", artifacts=Path(tmp))
        self.assertEqual(measured["status"], "BLOCKED")
        self.assertEqual(len(measured["attempts"]), 2)
        for receipt in measured["attempts"]:
            first, second = receipt["turns"]
            self.assertEqual((first["submitted"], first["status"], first["reason"]),
                             (True, "BLOCKED", "installed_loopback_model_unavailable"))
            self.assertEqual(second, {"goal": "follow_up", "submitted": False,
                                      "status": "BLOCKED", "reason": "initial_acceptance_incomplete"})

    def test_local_identity_changes_and_missing_prerequisites_are_distinguished(self):
        pinned = ("sha256:" + "1" * 64, "installed")
        with patch.object(gate, "inventory", return_value=(None, "loopback_connection_refused")), self.assertRaises(gate.Blocked):
            gate.confirm_inventory(pinned)
        with patch.object(gate, "inventory", return_value=("sha256:" + "0" * 64, "installed")):
            for before in ((None, "loopback_connection_refused"), pinned):
                with self.subTest(before=before), self.assertRaisesRegex(gate.Failed, "local_model_identity_changed"):
                    gate.confirm_inventory(before)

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
