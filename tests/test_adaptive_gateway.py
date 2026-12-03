import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from agents import AgentRegistry
from memory.store import Store
from models import Gateway, ProviderUnavailable, RunBudget
from models.hardware import GPU, Hardware, OllamaInventory
from models.resources import ResourceManager
from models.routing import RouteRequest
from orchestration.adaptive import AdaptiveRun
from orchestration.planning import EngineLimits
from tools.registry import ToolRegistry


LIGHT = "qwen2.5:7b"
STRONG = "qwen3.6:27b"
ENV = {"MODEL_PROVIDER": "local", "MODEL_HARDWARE_MODE": "balanced", "MODEL_CLOUD_MODE": "local-only",
       "MODEL_CONTEXT_TOKENS": "4096", "MODEL_LOCAL_MAX_PARALLEL": "1"}


def native(model, content="answer"):
    return dict(model=model, message={"content": content}, done=True, done_reason="stop",
                prompt_eval_count=5, eval_count=3)


def make_gateway(handler, *, available=45_000, env=None):
    def transport_handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [
                {"name": LIGHT, "size": 4_700_000_000}, {"name": STRONG, "size": 18_800_000_000},
            ]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path != "/api/chat":
            raise AssertionError(f"Unexpected dispatch {request.url.path}")
        return handler(json.loads(request.content))

    transport = httpx.MockTransport(transport_handler)
    manager = ResourceManager(
        mode="balanced", context_limit=4096, parallel_limit=1,
        probe=lambda: Hardware("Darwin", "arm64", logical_cores=16, unified_memory=True,
                               ram_total_mib=65536, ram_available_mib=available, thermal="nominal",
                               gpus=(GPU("fixture", "metal"),)),
        inventory=OllamaInventory("http://127.0.0.1:11434/v1", transport),
    )
    return Gateway.from_env(ENV | (env or {}), transport=transport, resources=manager)


class AdaptiveGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def generate(self, gateway, **kwargs):
        return await gateway.generate(agent="manager", system="Synthetic.", prompt="Fixture.",
                                      budget=RunBudget(), **kwargs)

    async def test_oom_and_low_memory_route_to_light_model(self):
        requests = []

        def handler(payload):
            requests.append(payload)
            if payload["model"] == STRONG:
                return httpx.Response(500, json={"error": "out of memory"})
            return httpx.Response(200, json=native(LIGHT))

        request = RouteRequest("analysis")
        result = await self.generate(make_gateway(handler), requirements=request, max_output_tokens=900)
        self.assertEqual([x["model"] for x in requests], [STRONG, LIGHT])
        self.assertEqual(result.routing, ("out_of_memory", "quality_fit"))
        self.assertIs(requests[0]["think"], True)
        self.assertEqual(requests[0]["options"], {"num_ctx": 4096, "num_predict": 900})
        requests.clear()
        result = await self.generate(make_gateway(handler, available=16_000), requirements=request)
        self.assertEqual([x["model"] for x in requests], [LIGHT])
        self.assertEqual(result.model, LIGHT)

    async def test_installed_override_can_disable_tag_and_context_refuses_dispatch(self):
        disable = dict(name=STRONG, capabilities=["analysis"], quality=100, latency_ms=1, memory_mib=19_000,
                       context_tokens=32768, available=False)
        seen = []

        def handler(payload):
            seen.append(payload["model"])
            return httpx.Response(200, json=native(LIGHT))

        gateway = make_gateway(handler, env={"MODEL_LOCAL_CATALOG": json.dumps([disable])})
        self.assertEqual((await self.generate(gateway, requirements=RouteRequest("analysis"))).model, LIGHT)
        with self.assertRaises(ProviderUnavailable):
            await self.generate(gateway, requirements=RouteRequest("analysis"), max_output_tokens=4096)
        self.assertEqual(seen, [LIGHT])

    async def test_invalid_structured_output_uses_one_alternate(self):
        seen = []

        def handler(payload):
            self.assertEqual(payload["format"], "json")
            model = payload["model"]
            seen.append(model)
            return httpx.Response(200, json=native(model, "[]" if model == STRONG else '{"ok": true}'))

        result = await self.generate(make_gateway(handler), requirements=RouteRequest("structured"), json_object=True)
        self.assertEqual(seen, [STRONG, LIGHT])
        self.assertEqual(result.routing, ("invalid_output", "quality_fit"))
        self.assertEqual(json.loads(result.text), {"ok": True})

    async def test_native_ndjson_stream_ignores_reasoning_trace(self):
        fragments = []

        def handler(payload):
            self.assertTrue(payload["stream"])
            self.assertEqual(payload["model"], STRONG)
            frames = [
                dict(model=STRONG, message={"thinking": "private reasoning", "content": ""}, done=False),
                dict(model=STRONG, message={"content": "שלום"}, done=False),
                native(STRONG, " עולם"),
            ]
            return httpx.Response(200, content="\n".join(map(json.dumps, frames)).encode())

        async def publish(text):
            fragments.append(text)

        result = await self.generate(make_gateway(handler), requirements=RouteRequest("analysis"), on_delta=publish)
        self.assertEqual(fragments, ["שלום", " עולם"])
        self.assertEqual(result.text, "שלום עולם")
        self.assertFalse(result.simulated)

    async def test_failed_exact_check_escalates_through_normal_conversation_path(self):
        seen = []

        def handler(payload):
            model = payload["model"]
            seen.append(model)
            return httpx.Response(200, json=native(model, "5" if model == LIGHT else "4"))

        gateway = make_gateway(handler)
        registry = AgentRegistry.load()
        events = []
        emit = lambda name, data: events.append((name, data))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(Store(root / "workbench.sqlite3")) as store:
                run = AdaptiveRun(registry, gateway, ToolRegistry(store, root / "files"), EngineLimits())
                budget = RunBudget()
                plan = await run.prepare("Calculate 2 + 2", [], "direct", budget, emit)
                result = await run.execute_step(plan.nodes[0], plan=plan, goal="Calculate 2 + 2", context=[],
                                                prior={}, budget=budget, project="test", run_id="fixture", emit=emit)
        self.assertEqual(result["answer"], "4")
        self.assertEqual(seen, [LIGHT, STRONG])
        self.assertTrue(any(data.get("routing") == ["verification_retry"] for _, data in events))

    async def test_hebrew_retry_fits_local_context_and_keeps_the_recent_turn(self):
        requests = []
        goal = "אפשר להמשיך?"
        history = [{"role": "assistant", "content": "דיברנו על ציפורים. " * 17}]
        drifted = "אפשר להמשיך. " + "鸟类" * 70 + " על ציפוrים."

        def handler(payload):
            requests.append(payload)
            return httpx.Response(200, json=native(payload["model"], drifted if len(requests) == 1
                                                   else "כן, אפשר להמשיך לדבר על ציפורים."))

        gateway = make_gateway(handler)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(Store(root / "workbench.sqlite3")) as store:
                run = AdaptiveRun(AgentRegistry.load(), gateway, ToolRegistry(store, root / "files"), EngineLimits())
                budget = RunBudget()
                emit = lambda name, detail: None
                plan = await run.prepare(goal, history, "direct", budget, emit)
                result = await run.execute_step(plan.nodes[0], plan=plan, goal=goal, context=history,
                                                prior={}, budget=budget, project="test", run_id="fixture", emit=emit)

        self.assertEqual(result["answer"], "כן, אפשר להמשיך לדבר על ציפורים.")
        self.assertEqual([request["model"] for request in requests], [LIGHT, STRONG])
        initial, retry = (request["messages"] for request in requests)
        self.assertEqual(retry[1]["content"], initial[1]["content"])
        self.assertIn(history[0]["content"], retry[1]["content"])
        self.assertNotIn(drifted, retry[1]["content"])
        self.assertIn("Rewrite in the requested language", retry[0]["content"])
