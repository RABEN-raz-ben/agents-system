import json
import unittest

from models.cloud import CloudPolicy, retry_delay
from models.settings import Settings


def openrouter(route_id, model="openrouter/free", **overrides):
    return {
        "id": route_id,
        "url": "https://openrouter.ai/api/v1",
        "model": model,
        "key_env": "OPENROUTER_API_KEY",
        "input_usd_per_mtok": 0,
        "output_usd_per_mtok": 0,
        **overrides,
    }


def generic(route_id="generic", **overrides):
    return {
        "id": route_id,
        "url": "https://example.invalid/tenant-marker/v1",
        "model": "example",
        "key_env": "GENERIC_API_KEY",
        "input_usd_per_mtok": 1,
        "output_usd_per_mtok": 2,
        **overrides,
    }


def config(*routes, mode=None):
    env = {
        "MODEL_CLOUD_ENDPOINTS": json.dumps(routes),
        "OPENROUTER_API_KEY": "synthetic-canary",
        "GENERIC_API_KEY": "synthetic-generic",
    }
    if mode is not None:
        env["MODEL_CLOUD_MODE"] = mode
    return Settings.from_env(env)


class CloudPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0

    def policy(self, settings):
        return CloudPolicy(settings.cloud_mode, settings.cloud_endpoints, monotonic=lambda: self.now)

    def test_free_modes_exclude_paid_unknown_unverified_and_lookalike(self):
        settings = config(
            openrouter("zero"),
            openrouter("named-zero", "org/model:free"),
            openrouter("lookalike", url="https://openrouter.ai.example.invalid/api/v1"),
            openrouter("nondefault-port", url="https://openrouter.ai:8443/api/v1"),
            openrouter("unknown", "org/other:free", input_usd_per_mtok=None),
            generic("paid"),
        )
        policy = self.policy(settings)
        self.assertEqual(settings.cloud_mode, "hybrid-free")
        self.assertEqual([route.id for route in policy.candidates(True)], ["zero", "named-zero"])
        self.assertEqual(policy.candidates(False), ())
        self.assertEqual(policy.candidates("yes"), ())
        self.assertFalse(policy.reserve(settings.cloud_endpoints[-1]))
        status = json.dumps(policy.describe())
        self.assertNotIn("synthetic", status)
        self.assertNotIn("tenant-marker", status)
        self.assertNotIn("synthetic", repr(settings))

    def test_unknown_pricing_and_missing_credentials_are_distinct(self):
        settings = config(
            openrouter("missing", key_env="ABSENT_API_KEY"),
            generic("unknown", input_usd_per_mtok=None),
            generic("unverified", model="unverified", input_usd_per_mtok=0, output_usd_per_mtok=0),
            generic("priced", model="priced", input_usd_per_mtok=0),
            mode="hybrid-paid",
        )
        policy = self.policy(settings)
        self.assertEqual([route.id for route in policy.candidates(True)], ["priced"])
        self.assertEqual([(row["status"], row["pricing"]) for row in policy.describe()["routes"]], [
            ("credential-missing", "free-only-selector"), ("unknown", "unknown"),
            ("unverified-zero", "unverified-zero"), ("configured", "operator-configured"),
        ])

    def test_modes_and_legacy_zero_price(self):
        for mode in ("offline", "local-only", "legacy"):
            with self.subTest(mode=mode):
                policy = self.policy(config(openrouter("zero"), mode=mode))
                self.assertEqual(policy.candidates(True), ())
                self.assertTrue(policy.local_allowed)
        self.assertFalse(self.policy(config(openrouter("zero"), mode="free-cloud-only")).local_allowed)
        env = {
            "MODEL_PROVIDER": "external", "MODEL_EXTERNAL_URL": "https://openrouter.ai/api/v1",
            "MODEL_EXTERNAL_NAME": "openrouter/free", "MODEL_EXTERNAL_KEY": "owner-fixture",
            "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "0", "MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK": "0",
        }
        policy = self.policy(Settings.from_env(env))
        self.assertEqual(policy.candidates(True), ())
        self.assertTrue(policy.candidates(True, legacy=True)[0].free)
        self.assertEqual(self.policy(Settings.from_env({**env, "MODEL_CLOUD_MODE": "offline"}))
                         .candidates(True, legacy=True), ())
        with self.assertRaises(ValueError):
            Settings.from_env({**env, "MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK": ""})
        with self.assertRaises(ValueError):
            Settings.from_env({**env, "MODEL_EXTERNAL_NAME": "org/paid"})

    def test_shared_quota_across_models_and_exact_route_review(self):
        policy = self.policy(config(
            openrouter("first", requests_per_minute=1, requests_per_day=2),
            openrouter("second", "org/model:free"),
        ))
        first, second = policy.candidates(True)
        self.assertTrue(policy.reserve(first))
        self.assertFalse(policy.reserve(second))
        self.assertEqual(policy.candidates(True), ())
        self.assertEqual(policy.candidates(True, available_only=False), (first, second))
        self.assertEqual(policy.describe()["routes"][1]["status"], "minute-quota")
        self.now += 60
        self.assertTrue(policy.reserve(second))
        self.assertEqual(policy.describe()["routes"][0]["status"], "daily-quota")
        self.now += 86_400
        self.assertTrue(policy.reserve(first))

    def test_provider_retry_after_and_endpoint_circuit(self):
        policy = self.policy(config(openrouter("first"), openrouter("second", "org/model:free"),
                                    generic(), mode="hybrid-paid"))
        first, second, paid = policy.candidates(True)
        self.assertTrue(policy.reserve(first))
        policy.failure(first, 429, "110")
        self.assertEqual(policy.candidates(True), (paid,))
        self.now += 109
        self.assertFalse(policy.reserve(second))
        self.now += 1
        for _ in range(2):
            self.assertTrue(policy.reserve(first))
            policy.failure(first, 503)
        self.assertEqual(policy.candidates(True), (second, paid))
        self.now += 30
        self.assertTrue(policy.reserve(first))
        self.assertFalse(policy.reserve(first))
        policy.cancelled(first)
        self.assertTrue(policy.reserve(first))
        policy.success(first)
        self.assertTrue(policy.reserve(first))

    def test_vendor_compatibility_urls_and_safe_retry_after(self):
        settings = config(
            generic("gemini", url="https://generativelanguage.googleapis.com/v1beta/openai/"),
            generic("groq", url="https://api.groq.com/openai/v1"),
            generic("nvidia", url="https://integrate.api.nvidia.com/v1"),
        )
        gemini, groq, nvidia = settings.cloud_endpoints
        self.assertEqual(gemini.url, "https://generativelanguage.googleapis.com/v1beta/openai")
        self.assertEqual((gemini.token_parameter, groq.token_parameter, nvidia.token_parameter),
                         ("max_tokens", "max_completion_tokens", "max_tokens"))
        self.assertEqual(retry_delay("Thu, 01 Jan 1970 00:00:08 GMT", 5), 3)
        self.assertIsNone(retry_delay("garbage", 5))
