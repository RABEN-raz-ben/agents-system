from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx

from backend.compose_readiness import model_status, shared_status
from models.settings import Settings
from scripts.compose_setup import configure
from scripts.config import ROOT, ROLES, read_env


class ComposeSetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / ".env.example").write_text((ROOT / ".env.example").read_text())

    def test_profiles_preserve_existing_keys_and_choice(self):
        configure(self.root, "mock", None)
        old = read_env(self.root / ".env")
        configure(self.root, "cpu", "fixture:2",
                  "https://coordinator.example.invalid", "c" * 32)
        configure(self.root, "cpu", None)
        saved = read_env(self.root / ".env")
        self.assertEqual([old[key] for key in ROLES], [saved[key] for key in ROLES])
        self.assertEqual(saved["MODEL_LOCAL_NAME"], "fixture:2")
        self.assertEqual(saved["COMPOSE_PROFILES"], "cpu")
        self.assertEqual(saved["MODEL_FALLBACK"], "")
        self.assertEqual(saved["RELAY_SHARED_CLUSTER_ID"], "c" * 32)
        self.assertEqual((self.root / ".env").stat().st_mode & 0o777, 0o600)

    def test_invalid_config_does_not_replace_profile(self):
        configure(self.root, "mock", None)
        original = (self.root / ".env").read_bytes()
        for url, pin in [("http://127.0.0.1", "a" * 32), ("https://fixture.invalid", None)]:
            with self.assertRaises(ValueError):
                configure(self.root, "cpu", "fixture", url, pin)
            self.assertEqual((self.root / ".env").read_bytes(), original)

    def test_docker_desktop_local_provider_is_exact(self):
        configure(self.root, "mac", "fixture")
        saved = read_env(self.root / ".env")
        self.assertEqual(saved["COMPOSE_PROFILES"], "")
        self.assertEqual(saved["COMPOSE_MODEL_URL"], "http://host.docker.internal:11434/v1")
        for url in ("http://host.docker.internal:80/v1", "http://example.invalid:11434/v1"):
            with self.assertRaises(ValueError):
                Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_SERVICE": "docker-desktop",
                                   "MODEL_LOCAL_URL": url})


class ComposeReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_is_read_only_and_not_inference(self):
        settings = Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture"})
        for listing, expected in [([{"id": "fixture:latest"}], "listed"), ([{"id": "other"}], "missing")]:
            def respond(request):
                self.assertEqual((request.method, request.url.path), ("GET", "/v1/models"))
                self.assertNotIn("authorization", request.headers)
                return httpx.Response(200, stream=httpx.ByteStream(httpx.Response(200, json={"data": listing}).content))

            self.assertEqual(await model_status(settings, httpx.MockTransport(respond)),
                             {"status": expected, "name": "fixture"})

    async def test_does_not_follow_redirect_or_call_fallback(self):
        settings = Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": "fixture"})
        def respond(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            return httpx.Response(302, headers={"Location": "https://fixture.invalid"})
        self.assertEqual((await model_status(settings, httpx.MockTransport(respond)))["status"], "unreachable")
        config = Settings.from_env({"MODEL_PROVIDER": "local", "MODEL_FALLBACK": "mock"})
        self.assertEqual((await model_status(config, httpx.MockTransport(respond)))["status"], "invalid_routing")


    async def test_shared_health_distinguishes_down_from_local_and_does_not_probe_for_viewers(self):
        from unittest.mock import Mock
        from relay_cluster.peer import PeerError

        peer = Mock()
        self.assertEqual(await shared_status(None, "admin"), "not_configured")
        self.assertEqual(await shared_status(peer, "viewer"), "see_admin")
        peer.state.assert_not_called()
        for state, expected in (("unpaired", "not_connected"), ("offline", "not_connected"),
                                ("connected", "connected")):
            peer.state.return_value = {"status": state}
            self.assertEqual(await shared_status(peer, "admin"), expected)
        peer.state.side_effect = PeerError("synthetic", 503)
        self.assertEqual(await shared_status(peer, "admin"), "not_connected")
