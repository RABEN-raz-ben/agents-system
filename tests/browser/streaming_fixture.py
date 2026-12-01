"""Deterministic provider whose second chunk waits for a browser assertion."""

import asyncio
import json
from unittest.mock import patch

import httpx
from fastapi import Header, HTTPException

from backend.app import create_app
from models import Gateway


def create_streaming_fixture(settings):
    release = asyncio.Event()
    config = dict(settings, MODEL_PROVIDER="local", MODEL_LOCAL_NAME="stream-fixture",
                  MODEL_LOCAL_URL="http://127.0.0.1:1/v1", RELAY_AUTOMATIONS_DISABLED="1")

    class HeldResponse(httpx.AsyncByteStream):
        async def __aiter__(self):
            for text, finish in (("### שלום\n\n* **יתרון** עם **", None), ("עולם**", "stop")):
                frame = {"model": "stream-fixture", "choices": [{"index": 0, "delta": {"content": text},
                                                                 "finish_reason": finish}]}
                yield ("data: " + json.dumps(frame) + "\n\n").encode()
                if finish is None:
                    await asyncio.wait_for(release.wait(), timeout=45)
            yield b"data: [DONE]\n\n"

    def respond(request):
        payload = json.loads(request.content)
        assert payload["stream"] is True
        release.clear()
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=HeldResponse())

    gateway = Gateway.from_env(config, transport=httpx.MockTransport(respond))
    with patch("backend.app.Gateway.from_env", return_value=gateway):
        app = create_app(config)

    @app.post("/fixture/release")
    async def release_chunk(authorization: str = Header()):
        if authorization != "Bearer " + settings["ADMIN_TOKEN"]:
            raise HTTPException(status_code=403)
        release.set()
        return {"released": True}

    # Match the test-only control before the static UI mounted at the root.
    app.router.routes.insert(0, app.router.routes.pop())
    return app
