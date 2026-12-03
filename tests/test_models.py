import asyncio
import json
import unittest

import httpx

from models import BudgetExceeded, Gateway, ModelError, ProviderUnavailable, RunBudget
from models.routing import LocalModelProfile, load_builtin_profiles, load_profiles
from models.settings import _local_model


EXTERNAL = {
    "MODEL_EXTERNAL_URL": "https://text.example.invalid/v1", "MODEL_EXTERNAL_NAME": "text-a",
    "MODEL_EXTERNAL_KEY": "synthetic-test-value",
    "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "2", "MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK": "4",
}


def response(text="receipt"):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 4, "completion_tokens": 2},
    })


def generate(gateway, budget=None, **kwargs):
    return gateway.generate(agent="research", system="Respond briefly.", prompt="שלום",
                            budget=budget or RunBudget(), **kwargs)


class LocalCatalogTests(unittest.TestCase):
    def setUp(self):
        self.row = {"name": "custom:v1", "capabilities": ["analysis"], "context_tokens": 4096,
                    "quality": 75, "latency_ms": 300, "memory_mib": 900, "available": True}

    def test_legacy_catalog_and_operator_estimate(self):
        legacy, = load_profiles(json.dumps([self.row]), _local_model)
        self.assertEqual(legacy, LocalModelProfile("custom:v1", frozenset({"analysis"}), 4096, 75, 300, 900, True))
        updated = dict(self.row, engine="vllm", evidence="estimate", version="snapshot-v2",
                       quality=None, latency_ms=None, kv_mib_per_ktoken=256, priority=20)
        profile, = load_profiles(json.dumps({"version": 1, "models": [updated]}), _local_model)
        self.assertEqual((profile.engine, profile.quality, profile.latency_ms), ("vllm", None, None))
        self.assertEqual((profile.kv_mib_per_ktoken, profile.priority), (256, 20))

    def test_bundled_catalog_is_reference_only(self):
        profiles = load_builtin_profiles(_local_model)
        self.assertEqual({profile.recommendation_tier for profile in profiles}, set(range(6)))
        names = {profile.name for profile in profiles}
        self.assertTrue({"qwen2.5:7b", "gemma4:31b-it-qat", "qwen3.6:27b"} <= names)
        self.assertTrue(all(not profile.available and profile.quality is None and profile.latency_ms is None
                            and profile.source for profile in profiles))

    def test_catalog_rejects_invalid_metadata_and_local_cloud_names(self):
        for changes in ({"execution": "automatic"}, {"kv_mib_per_ktoken": True},
                        {"evidence": "measured"}, {"name": "custom:cloud"}, {"invented_field": True}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                load_profiles(json.dumps([self.row | changes]), _local_model)


class ModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_is_deterministic_and_unicode_preserving(self):
        gateway = Gateway.from_env({})
        budget = RunBudget()
        first = await generate(gateway, budget)
        second = await generate(gateway, budget)
        self.assertEqual(first.text, second.text)
        self.assertIn("שלום", first.text)
        self.assertTrue(first.simulated)
        self.assertTrue(first.estimated)
        self.assertEqual(budget.snapshot()["calls"], 2)
        self.assertEqual(budget.snapshot()["cost_usd"], 0)
        bounded = await generate(gateway, max_output_tokens=1)
        self.assertLessEqual(bounded.output_tokens, 1)

    async def test_agent_report_fixture_is_valid_without_llm(self):
        result = await Gateway.from_env({}).generate(
            agent="manager", system="Response schema: agent-report-v1",
            prompt=json.dumps({"task": "משימה"}), budget=RunBudget())
        report = json.loads(result.text)
        self.assertEqual(set(report), {"summary", "findings", "limitations"})
        self.assertIn("משימה", report["findings"][0])

    async def test_local_route_and_response_usage(self):
        def server(request):
            self.assertEqual(str(request.url), "http://127.0.0.1:11434/v1/chat/completions")
            self.assertNotIn("authorization", request.headers)
            body = json.loads(request.content)
            self.assertEqual(body["messages"][1], {"role": "user", "content": "שלום"})
            self.assertEqual(body["max_tokens"], 256)
            return response()

        gateway = Gateway.from_env({"MODEL_ROUTES": '{"research":"local"}', **EXTERNAL},
                                   transport=httpx.MockTransport(server))
        result = await generate(gateway)
        self.assertEqual((result.text, result.provider, result.input_tokens, result.output_tokens),
                         ("receipt", "local", 4, 2))
        self.assertFalse(result.simulated)
        self.assertFalse(result.estimated)

    async def test_per_role_weights_and_provider_selection(self):
        seen = []
        def server(request):
            seen.append(json.loads(request.content)["model"])
            return response()

        gateway = Gateway.from_env({
            "MODEL_PROVIDER": "local", "MODEL_ROUTES": '{"qa":"mock"}',
            "MODEL_LOCAL_NAME": "default:7b",
            "MODEL_LOCAL_MODELS": '{"research":"qwen2.5:7b","manager":"org/leader:latest"}',
        }, transport=httpx.MockTransport(server))
        for role in ("manager", "research", "software_engineer", "qa"):
            result = await gateway.generate(agent=role, system="Summarize.", prompt="Hello", budget=RunBudget())
            if role == "qa":
                self.assertTrue(result.simulated)
            else:
                self.assertEqual(result.model, seen[-1])
        self.assertEqual(seen, ["org/leader:latest", "qwen2.5:7b", "default:7b"])
        self.assertEqual(gateway.describe()["local_models"], {
            "manager": "org/leader:latest", "research": "qwen2.5:7b",
        })

    async def test_external_approval_and_cost_before_dispatch(self):
        requests = []

        def server(request):
            requests.append(request)
            return response()

        gateway = Gateway.from_env({**EXTERNAL, "MODEL_PROVIDER": "external"},
                                   transport=httpx.MockTransport(server))
        with self.assertRaisesRegex(ModelError, "approval"):
            await generate(gateway, RunBudget(max_cost_usd=1))
        with self.assertRaises(BudgetExceeded):
            await generate(gateway, RunBudget(), allow_external=True)
        self.assertEqual(requests, [])
        budget = RunBudget(max_cost_usd=1)
        result = await generate(gateway, budget, allow_external=True)
        self.assertEqual(result.cost_usd, 0.000016)
        self.assertEqual(budget.snapshot()["cost_usd"], result.cost_usd)
        self.assertEqual(requests[0].headers["authorization"], "Bearer synthetic-test-value")
        self.assertEqual(json.loads(requests[0].content)["max_completion_tokens"], 256)
        self.assertNotIn(EXTERNAL["MODEL_EXTERNAL_KEY"], json.dumps(gateway.describe()))
        self.assertNotIn(EXTERNAL["MODEL_EXTERNAL_KEY"], repr(gateway.settings))

    def test_external_configuration_description_omits_endpoint_path(self):
        endpoint = "https://text.example.invalid/gateway/tenant-marker/v1"
        gateway = Gateway.from_env({**EXTERNAL, "MODEL_EXTERNAL_URL": endpoint})
        self.assertEqual(gateway.settings.external_url, endpoint)
        self.assertEqual(gateway.describe()["external_url"], "https://text.example.invalid")
        self.assertNotIn("tenant-marker", repr(gateway.settings))

    async def test_redirect_does_not_forward_prompt_or_key(self):
        seen = []

        def server(request):
            seen.append(request.url.host)
            return httpx.Response(307, headers={"Location": "https://other.invalid/v1/chat/completions"})

        gateway = Gateway.from_env({**EXTERNAL, "MODEL_PROVIDER": "external"},
                                   transport=httpx.MockTransport(server))
        with self.assertRaisesRegex(ProviderUnavailable, "307"):
            await generate(gateway, RunBudget(max_cost_usd=1), allow_external=True)
        self.assertEqual(seen, ["text.example.invalid"])

    async def test_fallback_never_inherits_remote_approval(self):
        calls = []

        def unavailable(request):
            calls.append(request.url.host)
            return httpx.Response(503)

        gateway = Gateway.from_env({**EXTERNAL, "MODEL_PROVIDER": "local", "MODEL_FALLBACK": "external"},
                                   transport=httpx.MockTransport(unavailable))
        with self.assertRaisesRegex(ModelError, "approval"):
            await generate(gateway)
        self.assertEqual(calls, ["127.0.0.1"])

    async def test_explicit_fallback_and_failed_attempts_accounted(self):
        fail = httpx.MockTransport(lambda request: httpx.Response(503))
        budget = RunBudget()
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_FALLBACK": "mock"}, transport=fail)
        result = await generate(gateway, budget)
        self.assertEqual(result.provider, "mock")
        self.assertEqual(budget.snapshot()["calls"], 2)
        self.assertEqual(budget.snapshot()["uncertain_calls"], 1)
        with self.assertRaises(ProviderUnavailable):
            await generate(Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=fail))

    async def test_concurrent_reservations_and_cancellation(self):
        entered = asyncio.Event()

        async def blocked(request):
            entered.set()
            await asyncio.Event().wait()

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=httpx.MockTransport(blocked))
        budget = RunBudget(max_tokens=350)
        active = asyncio.create_task(generate(gateway, budget))
        await asyncio.wait_for(entered.wait(), timeout=1)
        self.assertGreater(budget.snapshot()["reserved_tokens"], 0)
        with self.assertRaises(BudgetExceeded):
            await generate(gateway, budget)
        active.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await active
        snapshot = budget.snapshot()
        self.assertEqual(snapshot["calls"], 1)
        self.assertEqual(snapshot["reserved_tokens"], 0)
        self.assertEqual(snapshot["uncertain_calls"], 1)
        self.assertGreater(snapshot["total_tokens"], 0)

    async def test_timeouts_and_task_deadline(self):
        gateway = Gateway.from_env({"MODEL_MOCK_DELAY_MS": "500", "MODEL_TIMEOUT_SECONDS": "0.01"})
        with self.assertRaisesRegex(ProviderUnavailable, "timed out"):
            await generate(gateway)
        with self.assertRaisesRegex(BudgetExceeded, "deadline"):
            await generate(gateway, RunBudget(timeout_seconds=0.002))

    async def test_provider_overrun_is_charged_and_does_not_fallback(self):
        def server(request):
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1500, "completion_tokens": 1},
            })
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_FALLBACK": "mock"},
                                   transport=httpx.MockTransport(server))
        budget = RunBudget()
        with self.assertRaisesRegex(BudgetExceeded, "reserved"):
            await generate(gateway, budget)
        self.assertEqual(budget.snapshot()["input_tokens"], 1500)
        self.assertEqual(budget.snapshot()["calls"], 1)

    async def test_oversized_response_and_invalid_input(self):
        server = httpx.MockTransport(lambda req: httpx.Response(200, content=b"x" * 524_289))
        gateway = Gateway.from_env({"MODEL_PROVIDER": "local"}, transport=server)
        with self.assertRaisesRegex(ProviderUnavailable, "byte limit"):
            await generate(gateway)
        with self.assertRaisesRegex(ModelError, "output limit"):
            await generate(gateway, max_output_tokens=9000)
        with self.assertRaisesRegex(ModelError, "encoding"):
            await gateway.generate(agent="qa", system="", prompt="\ud800", budget=RunBudget())

    def test_configuration_restrictions(self):
        for env in [
            {"MODEL_LOCAL_URL": "http://example.invalid/v1"},
            {"MODEL_LOCAL_URL": "http://ollama:11434/v1"},
            {"MODEL_LOCAL_URL": "http://example.invalid/v1", "MODEL_LOCAL_SERVICE": "example.invalid"},
            {"MODEL_LOCAL_URL": "http://127.0.0.1/v1?secret=yes"},
            {"MODEL_LOCAL_URL": "http://user:pwd@127.0.0.1/v1"},
            {"MODEL_PROVIDER": "external"},
            {**EXTERNAL, "MODEL_EXTERNAL_URL": "http://example.invalid/v1"},
            {**EXTERNAL, "MODEL_PROVIDER": "external", "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "NaN"},
            {**EXTERNAL, "MODEL_PROVIDER": "external", "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "1e-999999999"},
            {"MODEL_LOCAL_NAME": "a:cloud"}, {"MODEL_ROUTES": '{"qa":"unknown"}'},
            {"MODEL_LOCAL_MODELS": '[]'}, {"MODEL_LOCAL_MODELS": '{"qa":null}'},
            {"MODEL_LOCAL_MODELS": '{"qa":"a:7b-cloud"}'},
            {"MODEL_LOCAL_MODELS": '{"qa":"registry.CLOUD/weight"}'},
            {"MODEL_LOCAL_MODELS": '{"qa":"invalid name"}'},
            {"MODEL_LOCAL_MODELS": '{"../qa":"model"}'},
        ]:
            with self.subTest(env=list(env)), self.assertRaises(ValueError):
                Gateway.from_env(env)
        Gateway.from_env({"MODEL_LOCAL_URL": "http://ollama:11434/v1", "MODEL_LOCAL_SERVICE": "ollama"})
        self.assertEqual(Gateway.from_env({"MODEL_LOCAL_URL": "http://localhost:11434/v1/"}).settings.local_url,
                         "http://127.0.0.1:11434/v1")
