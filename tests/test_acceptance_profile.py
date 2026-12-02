from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from lab.local_inventory import installed_identities
from models import Gateway
from scripts.acceptance_profile import AcceptanceProfile


@contextmanager
def inventory_server():
    """Disposable loopback transport. Its request log also detects redirects and inference."""
    requests = []
    reply = {"status": 200, "body": b'{"models":[]}'}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(reply["status"])
            if reply["status"] == 302:
                self.send_header("Location", "/redirected")
            self.end_headers()
            self.wfile.write(reply["body"])

        def do_POST(self):
            requests.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_error(405)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", reply, requests
        finally:
            server.shutdown()
            worker.join()


class AcceptanceProfileTests(unittest.TestCase):
    def test_combined_delivery_readiness_is_bound_to_the_same_model_and_clean_revision(self):
        from scripts import qualify_delivery as gate

        pin = "sha256:" + "a" * 64
        profile = AcceptanceProfile("selected:7b", expected_digest=pin)
        with (TemporaryDirectory() as temp,
              patch.object(gate, "revision", return_value=("b" * 40, False)),
              patch.object(AcceptanceProfile, "inventory", return_value=(pin, "installed")) as inventory,
              patch.object(gate.accept_repository_model, "measure", return_value={
                  "status": "BLOCKED", "blockers": ["local_model_run_requires_opt_in"]}) as repository,
              patch.object(gate.accept_website, "measure", return_value={
                  "status": "BLOCKED", "blockers": ["inference_not_requested"]}) as website,
              patch.object(gate.accept_managed_crm, "measure", return_value={"status": "READY"}) as crm):
            out = Path(temp) / "first"
            result = gate.qualify(out, profile, image=pin, cli="fixture", run=False)
            self.assertEqual(result["status"], "READY")
            self.assertEqual(set(result["lanes"].values()), {"READY"})
            repository.assert_called_once_with(pin, False, profile)
            website.assert_called_once_with(pin, False, 1, profile)
            self.assertFalse(crm.call_args.kwargs["enabled"])
            self.assertEqual(inventory.call_count, 2)
            with self.assertRaises(FileExistsError):
                gate.qualify(out, profile, image=pin, cli="fixture", run=False)
            model = {"name": profile.model, "provider": "local", "endpoint": profile.endpoint,
                     "digest": pin, "inventory": "installed"}
            good = {"status": "VERIFIED", "commit_sha": "b" * 40, "end_commit_sha": "b" * 40,
                    "dirty_before": False, "dirty_after": False, "model": model, "image_id": pin}
            for lane in (repository, website, crm):
                lane.return_value = good
            self.assertEqual(gate.qualify(Path(temp) / "qualified", profile, image=pin,
                                          cli="fixture", run=True)["status"], "VERIFIED")
            for i, change in enumerate(({"dirty_before": True}, {"end_commit_sha": "a" * 40},
                                        {"model": {**model, "digest": "sha256:" + "1" * 64}},
                                        {"image_id": "sha256:" + "3" * 64})):
                repository.return_value = {**good, **change}
                result = gate.qualify(Path(temp) / f"mismatch-{i}", profile, image=pin, cli="fixture", run=True)
                self.assertEqual(result["lanes"]["repository"], "FAILED")
            repository.return_value = good
            inventory.side_effect = [(pin, "installed"), (None, "endpoint_unavailable")]
            result = gate.qualify(Path(temp) / "second", profile, image=pin, cli="fixture", run=True)
            self.assertEqual(result["status"], "FAILED")
            with self.assertRaisesRegex(ValueError, "expected-digest"):
                gate.qualify(Path(temp) / "unreviewed", AcceptanceProfile(), image=pin, cli="fixture", run=True)

    def test_delivery_gates_do_not_dispatch_under_a_different_digest(self):
        from scripts import accept_repository_model, accept_website

        actual = "1" * 64
        expected = "sha256:" + "2" * 64
        with inventory_server() as (endpoint, reply, requests):
            reply["body"] = json.dumps({"models": [{"name": "selected:7b", "digest": actual}]}).encode()
            profile = AcceptanceProfile("selected:7b", endpoint, expected)
            with (patch.object(accept_repository_model.ContainerSandbox, "check_available"),
                  patch.object(accept_repository_model, "exercise") as repair,
                  patch.object(accept_website, "attempt") as build):
                repo = accept_repository_model.measure("sha256:" + "3" * 64, True, profile)
                site = accept_website.measure(enabled=True, profile=profile)
                repair.assert_not_called()
                build.assert_not_called()
            for result in (repo, site):
                self.assertEqual(result["status"], "BLOCKED")
                self.assertIn("digest_mismatch", result["blockers"])
                self.assertEqual(result["model"]["name"], "selected:7b")
                self.assertEqual(result["model"]["digest"], "sha256:" + actual)
                self.assertEqual(result["model"]["expected_digest"], expected)
            self.assertEqual(requests, [("GET", "/api/tags", None)] * 2)

    def test_default_and_explicit_settings_pin_one_local_route(self):
        self.assertEqual(AcceptanceProfile(), AcceptanceProfile("qwen2.5:7b", "http://127.0.0.1:11434/v1"))
        profile = AcceptanceProfile("alternative:8b", "http://[::1]:65535/v1", "sha256:" + "1" * 64)
        with self.assertRaises(FrozenInstanceError):
            profile.model = "switched"
        with patch.dict(os.environ, {"MODEL_FALLBACK": "external", "MODEL_EXTERNAL_KEY": "synthetic-canary"}):
            gateway = Gateway.from_env(profile.settings())
        self.assertEqual((gateway.settings.provider, gateway.settings.local_model, gateway.settings.local_url),
                         ("local", profile.model, profile.endpoint))
        self.assertEqual((gateway.settings.routes, gateway.settings.fallback, gateway.settings.external_key),
                         ({}, None, ""))
        self.assertTrue(gateway.settings.require_local_response_model)

    def test_invalid_profiles_are_rejected_before_connecting(self):
        invalid = {
            "endpoint": [None, True, "https://127.0.0.1/v1", "http://localhost/v1", "http://example.invalid/v1",
                         "http://user@127.0.0.1/v1", "http://127.0.0.1:0/v1", "http://[::1]:65536/v1",
                         "http://127.0.0.1/v1?key=secret", "http://127.0.0.1/v1#x", "http://127.0.0.1/%76%31"],
            "model": [None, False, [], "", "qwen:cloud", "cloud-model", "qwen: unit", "m" * 121],
            "expected_digest": [False, "", "a" * 64, "sha256:" + "A" * 64, "sha256:" + "a" * 63],
        }
        with patch("lab.local_inventory.http.client.HTTPConnection") as connect:
            for key, values in invalid.items():
                for value in values:
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        AcceptanceProfile(**{key: value})
            connect.assert_not_called()

    def test_direct_inventory_only_scopes_identity_to_the_requested_name_and_digest(self):
        name = "alternative:8b"
        digest = "a" * 64
        other = {"name": "second:3b", "digest": "b" * 64}
        selected = {"name": name, "digest": digest}
        pin = "sha256:" + digest
        with inventory_server() as (url, response, requests), patch.dict(os.environ, {
            "HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": "", "MODEL_EXTERNAL_KEY": "synthetic-canary",
        }):
            profile = AcceptanceProfile(name, url, pin)
            for rows, expected in [([], (None, "model_missing")), ([other], (None, "model_missing")),
                    ([other, selected], (pin, "installed")),
                    ([{**selected, "digest": other["digest"]}], ("sha256:" + other["digest"], "digest_mismatch")),
                    ([selected, selected], (None, "identity_unverified")),
                    ([{**selected, "remote_host": "remote.invalid"}], (None, "identity_unverified")),
                    ([{**selected, "remote_model": False}], (None, "identity_unverified")),
                    ([{**selected, "digest": 1}], (None, "identity_unverified"))]:
                with self.subTest(expected=expected, rows=rows):
                    response["body"] = json.dumps({"models": rows}).encode()
                    self.assertEqual(profile.inventory(), expected)
            response["body"] = json.dumps({"models": [other, selected]}).encode()
            self.assertEqual(installed_identities(url, [name, other["name"]]),
                             {name: pin, other["name"]: "sha256:" + other["digest"]})
        self.assertEqual(requests, [("GET", "/api/tags", None)] * 9)

    def test_missing_service_differs_from_unverified_inventory(self):
        # Reserve a port without listening; a second process cannot claim it between checks.
        with socket.socket() as idle:
            idle.bind(("127.0.0.1", 0))
            profile = AcceptanceProfile(endpoint=f"http://127.0.0.1:{idle.getsockname()[1]}/v1")
            self.assertEqual(profile.inventory(), (None, "endpoint_unavailable"))
        with inventory_server() as (url, response, requests):
            for status, body in [(302, b""), (404, b""), (200, b"not-json"), (200, b" " * 65537),
                                 (200, b'{"models":[],"models":[]}'), (200, b'{"models":[{}]}')]:
                with self.subTest(status=status, body_length=len(body)):
                    response.update(status=status, body=body)
                    self.assertEqual(AcceptanceProfile(endpoint=url).inventory(), (None, "identity_unverified"))
        self.assertEqual(requests, [("GET", "/api/tags", None)] * 6)
