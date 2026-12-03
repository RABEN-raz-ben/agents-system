import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from memory.store import Store
from models import BudgetExceeded, Gateway, ModelError, ProviderUnavailable, RunBudget
from scripts.external import review


OWNER_CONFIG = {
    "MODEL_PROVIDER": "mock", "MODEL_ROUTES": '{"owner":"local"}', "MODEL_FALLBACK": "mock",
    "MODEL_EXTERNAL_URL": "https://external.example.invalid/v1", "MODEL_EXTERNAL_NAME": "example",
    "MODEL_EXTERNAL_KEY": "unit-test-key",
    "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "2", "MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK": "5",
}

FREE_CONFIG = {
    "MODEL_CLOUD_MODE": "hybrid-free",
    "MODEL_CLOUD_ENDPOINTS": json.dumps([
        {"id": "free-router", "url": "https://openrouter.ai/api/v1", "model": "openrouter/free",
         "key_env": "OPENROUTER_API_KEY", "input_usd_per_mtok": 0, "output_usd_per_mtok": 0},
        {"id": "free-model", "url": "https://openrouter.ai/api/v1", "model": "org/model:free",
         "key_env": "OPENROUTER_API_KEY", "input_usd_per_mtok": 0, "output_usd_per_mtok": 0},
    ]),
    "OPENROUTER_API_KEY": "free-route-test-secret",
}


class Terminal(io.StringIO):
    def isatty(self):
        return True


class ExternalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.screen = Terminal()
        self.requests = []
        self.receipt = "0123456789abcdef"
        nonce = patch("scripts.external.secrets.token_hex", return_value=self.receipt)
        nonce.start()
        self.addCleanup(nonce.stop)

    def server(self, request):
        self.requests.append(request)
        # The durable approval must exist before a single byte is dispatched.
        observer = Store(self.path)
        try:
            self.assertEqual(observer.audits()[0]["action"], "external.approved")
        finally:
            observer.close()
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "sensitive-reply\x1b[31m"}}],
            "usage": {"prompt_tokens": 6, "completion_tokens": 5},
        })

    async def confirm(self, lines, cap="0.01", server=None, env=OWNER_CONFIG, cloud_route=None, local_first=False):
        return await review(env, self.store, lines, self.screen, cap=cap, max_output=32,
                            transport=httpx.MockTransport(server or self.server), cloud_route=cloud_route,
                            local_first=local_first)

    async def test_exact_visible_payload_and_redacted_durable_audit(self):
        prompt = "sensitive-prompt\u202e שלום"
        code = await self.confirm(Terminal(f"{prompt}\nSEND {self.receipt}\n"))
        self.assertEqual(code, 0)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://external.example.invalid/v1/chat/completions")
        printed = self.screen.getvalue()
        shown, _ = json.JSONDecoder().raw_decode(printed.split("Exact JSON request ", 1)[1])
        self.assertEqual(json.loads(request.content), shown)
        self.assertEqual(shown["messages"][1]["content"], prompt)
        self.assertNotIn("\u202e", printed)
        self.assertNotIn("\x1b", printed)
        self.assertNotIn("unit-test-key", printed)
        audits = self.store.audits()
        self.assertEqual([r["action"] for r in audits], ["external.completed", "external.approved"])
        raw = json.dumps(audits)
        for private in ("sensitive-prompt", "sensitive-reply", "unit-test-key"):
            self.assertNotIn(private, raw)
        self.assertEqual(audits[0]["detail"]["usage"]["total_tokens"], 11)

    async def test_decline_and_piped_input_do_not_send(self):
        self.assertEqual(await self.confirm(Terminal("private\nyes\n")), 1)
        self.assertEqual(self.store.audits()[0]["action"], "external.declined")
        with self.assertRaisesRegex(ValueError, "interactive"):
            await self.confirm(io.StringIO(f"private\nSEND {self.receipt}\n"))
        self.assertEqual(self.requests, [])

    async def test_cap_must_cover_charge_and_response_failure_is_terminal(self):
        with self.assertRaises(BudgetExceeded):
            await self.confirm(Terminal(f"private\nSEND {self.receipt}\n"), cap="0.000001")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.store.audits()[0]["action"], "external.failed")

        def fail(request):
            self.requests.append(request)
            return httpx.Response(503)

        with self.assertRaises(ProviderUnavailable):
            await self.confirm(Terminal(f"private\nSEND {self.receipt}\n"), server=fail)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.store.audits()[0]["detail"]["usage"]["uncertain_calls"], 1)

    async def test_disabled_without_owner_configuration(self):
        with self.assertRaisesRegex(ValueError, "requires"):
            await self.confirm(Terminal("private\n"), env={})
        self.assertEqual(self.requests, [])

    async def test_free_owner_review_uses_an_exact_zero_budget_route(self):
        lines = Terminal(f"public question\nSEND {self.receipt}\n")
        code = await self.confirm(lines, cap="0", env=FREE_CONFIG, cloud_route="free-model")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://openrouter.ai/api/v1/chat/completions")
        printed = self.screen.getvalue()
        shown, _ = json.JSONDecoder().raw_decode(printed.split("Exact JSON request ", 1)[1])
        self.assertEqual(json.loads(request.content), shown)
        self.assertEqual(shown["model"], "org/model:free")
        self.assertEqual(shown["max_tokens"], 32)
        self.assertNotIn(FREE_CONFIG["OPENROUTER_API_KEY"], printed)
        self.assertEqual(self.store.audits()[0]["detail"]["usage"]["cost_usd"], 0)
        self.assertEqual(self.store.audits()[1]["detail"]["route"], "free-model")

    async def test_free_review_failure_cannot_transfer_to_unreviewed_route(self):
        def fail(request):
            self.requests.append(request)
            return httpx.Response(503)

        lines = Terminal(f"public question\nSEND {self.receipt}\n")
        with self.assertRaises(ProviderUnavailable):
            await self.confirm(lines, cap="0", env=FREE_CONFIG, server=fail, cloud_route="free-model")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(json.loads(self.requests[0].content)["model"], "org/model:free")

    async def test_local_first_cli_sends_only_reviewed_request_after_local_failure(self):
        def route(request):
            if request.url.host == "127.0.0.1":
                self.requests.append(request)
                return httpx.Response(503)
            return self.server(request)

        outcome = await self.confirm(Terminal(f"public fixture\nSEND {self.receipt}\n"), cap="0",
                                     server=route, env=FREE_CONFIG | {"MODEL_PROVIDER": "local"},
                                     cloud_route="free-model", local_first=True)
        self.assertEqual(outcome, 0)
        self.assertEqual([request.url.host for request in self.requests], ["127.0.0.1", "openrouter.ai"])
        shown, _ = json.JSONDecoder().raw_decode(self.screen.getvalue().split("Exact JSON request ", 1)[1])
        self.assertEqual(json.loads(self.requests[1].content), shown)

    async def test_offline_denies_review_and_paid_route_requires_budget(self):
        lines = Terminal(f"public question\nSEND {self.receipt}\n")
        with self.assertRaisesRegex(ValueError, "available configured route"):
            await self.confirm(lines, env={**FREE_CONFIG, "MODEL_CLOUD_MODE": "offline"})
        with self.assertRaisesRegex(ValueError, "positive USD ceiling"):
            await self.confirm(lines, cap="0")
        self.assertEqual(self.requests, [])

    async def test_hybrid_failure_requires_approval_and_respects_rate_limit(self):
        def fail(request):
            self.requests.append(request)
            if request.url.host == "openrouter.ai":
                return httpx.Response(429, headers={"Retry-After": "60"})
            return httpx.Response(503)

        gateway = Gateway.from_env({**FREE_CONFIG, "MODEL_PROVIDER": "local"},
                                   transport=httpx.MockTransport(fail))
        args = {"agent": "owner", "system": "Answer the question.", "prompt": "public question"}
        with self.assertRaises(ProviderUnavailable):
            await gateway.generate(**args, budget=RunBudget())
        self.assertEqual([request.url.host for request in self.requests], ["127.0.0.1"])
        with self.assertRaisesRegex(ModelError, "requires approval"):
            await gateway.generate(**args, budget=RunBudget(), cloud_route="free-router")
        with self.assertRaises(ProviderUnavailable) as failed:
            await gateway.generate(**args, budget=RunBudget(), allow_external=True, cloud_route="free-router")
        self.assertEqual(failed.exception.reason, "rate_limit")
        self.assertEqual([request.url.host for request in self.requests],
                         ["127.0.0.1", "127.0.0.1", "openrouter.ai"])
        with self.assertRaises(ProviderUnavailable) as blocked:
            await gateway.generate(**args, budget=RunBudget(), allow_external=True,
                                   cloud_route="free-model", cloud_only=True)
        self.assertEqual(blocked.exception.reason, "cloud_admission")
        self.assertEqual(len(self.requests), 3)

    async def test_handoff_transfers_only_displayed_summary_after_consent(self):
        key = "a" * 32
        def local(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            return httpx.Response(200, json={"id": key, "status": "completed",
                "result": "Summary line\nprivate worker transcript", "prompt": "private prompt"})

        async def send(answer):
            return await review(dict(OWNER_CONFIG, OPERATOR_TOKEN="fixture"), self.store,
                Terminal("Review the conclusion\n" + answer + "\n"), self.screen, cap="0.01",
                max_output=32, task_id=key, local_transport=httpx.MockTransport(local),
                transport=httpx.MockTransport(self.server))
        self.assertEqual(await send("skip"), 1)
        self.assertEqual(self.requests, [])
        self.assertEqual(await send("SEND " + self.receipt), 0)
        payload = json.loads(self.requests[0].content)
        self.assertEqual(json.loads(payload["messages"][1]["content"]),
                         {"owner_instruction": "Review the conclusion", "local_summary": "Summary line"})
        self.assertNotIn("private", str(payload))
