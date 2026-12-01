import asyncio
import json
import unittest

import httpx

from models import Gateway, ModelError, RunBudget


def frame(delta, finish=None, **fields):
    data = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **fields}
    return ("data: " + json.dumps(data, ensure_ascii=False) + "\r\n\r\n").encode()


class Body(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    def __aiter__(self):
        return self.chunks()


class ModelStreamTests(unittest.IsolatedAsyncioTestCase):
    def run_model(self, chunks, publish, env=None):
        def transport(request):
            self.assertTrue(json.loads(request.content)["stream"])
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=Body(chunks))

        gateway = Gateway.from_env({"MODEL_PROVIDER": "local", **(env or {})},
                                   transport=httpx.MockTransport(transport))
        return gateway.generate(agent="manager", system="", prompt="hello", budget=RunBudget(), on_delta=publish)

    async def test_first_delta_arrives_before_provider_can_finish(self):
        seen = []
        first = asyncio.Event()

        async def chunks():
            yield frame({"reasoning_content": "private", "role": "assistant"})
            hebrew = frame({"content": "של"})
            split = hebrew.index("ש".encode()) + 1
            yield hebrew[:split]
            yield hebrew[split:]
            await asyncio.wait_for(first.wait(), 1)
            yield frame({"content": "ום"}, "stop")
            yield b'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\ndata: [DONE]\n\n'

        async def publish(fragment):
            seen.append(fragment)
            first.set()

        result = await self.run_model(chunks, publish)
        self.assertEqual(seen, ["של", "ום"])
        self.assertEqual((result.text, result.input_tokens, result.output_tokens), ("שלום", 3, 2))

    async def test_partial_failure_does_not_append_fallback(self):
        seen = []

        async def chunks():
            yield frame({"content": "partial"})

        async def publish(fragment):
            seen.append(fragment)

        with self.assertRaisesRegex(ModelError, "interrupted"):
            await self.run_model(chunks, publish, {"MODEL_FALLBACK": "mock"})
        self.assertEqual(seen, ["partial"])

    async def test_wrong_model_cannot_publish(self):
        seen = []

        async def chunks():
            yield frame({"content": "private"}, "stop", model="wrong:1b")

        async def publish(fragment):
            seen.append(fragment)

        with self.assertRaisesRegex(ModelError, "identity"):
            await self.run_model(chunks, publish, {"MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1"})
        self.assertEqual(seen, [])

    async def test_oversized_frame_never_publishes(self):
        seen = []

        async def chunks():
            yield frame({"content": "x" * (512 * 1024)})

        async def publish(fragment):
            seen.append(fragment)

        with self.assertRaisesRegex(ModelError, "byte limit"):
            await self.run_model(chunks, publish)
        self.assertEqual(seen, [])

    async def test_finish_without_done_does_not_silently_lose_usage(self):
        seen = []

        async def chunks():
            yield frame({"content": "last text"}, "stop")

        async def publish(fragment):
            seen.append(fragment)

        with self.assertRaisesRegex(ModelError, "interrupted"):
            await self.run_model(chunks, publish)
        self.assertEqual(seen, ["last text"])
