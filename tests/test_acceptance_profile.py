from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import socket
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
