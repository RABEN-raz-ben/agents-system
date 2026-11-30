import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from memory.store import Store
from models import BudgetExceeded, ProviderUnavailable
from scripts.external import review


OWNER_CONFIG = {
    "MODEL_PROVIDER": "mock", "MODEL_ROUTES": '{"owner":"local"}', "MODEL_FALLBACK": "mock",
    "MODEL_EXTERNAL_URL": "https://external.example.invalid/v1", "MODEL_EXTERNAL_NAME": "example",
    "MODEL_EXTERNAL_KEY": "unit-test-key",
    "MODEL_EXTERNAL_INPUT_USD_PER_MTOK": "2", "MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK": "5",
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

    async def confirm(self, lines, cap="0.01", server=None, env=OWNER_CONFIG):
        return await review(env, self.store, lines, self.screen, cap=cap, max_output=32,
                            transport=httpx.MockTransport(server or self.server))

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
