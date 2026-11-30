"""Single-tenant role keys and bounded, same-origin browser ingress."""

import asyncio
from collections import OrderedDict
from hmac import compare_digest
import re
import time

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse


class Access:
    def __init__(self, env):
        self.keys = {
            role: env.get(role.upper() + "_TOKEN", "")
            for role in ("admin", "operator", "viewer")
        }
        if any(
            not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", key)
            for key in self.keys.values()
        ):
            raise ValueError(
                "Generate three role tokens using scripts/setup (32+ URL-safe characters each)"
            )
        if len(set(self.keys.values())) != 3:
            raise ValueError("Role tokens must be distinct")

    def identify(self, header):
        prefix, _, key = header.partition(" ")
        if prefix.lower() == "bearer" and key.isascii() and len(key) <= 256:
            for role, configured in self.keys.items():
                if compare_digest(key, configured):
                    return role
        return None


class Windows:
    def __init__(self):
        self.clients = OrderedDict()

    def allowed(self, key, maximum):
        now = time.monotonic()
        start, count = self.clients.get(key, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        self.clients[key] = (start, count + 1)
        self.clients.move_to_end(key)
        if len(self.clients) > 2048:
            self.clients.popitem(last=False)
        return count < maximum


class Ingress:
    limit = 384 * 1024

    def __init__(self, app, access):
        self.app = app
        self.access = access
        self.windows = Windows()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(
                scope, receive, send
            )

        if scope["path"].startswith("/api/"):
            peer = request.client.host if request.client else "local"
            role = self.access.identify(request.headers.get("authorization", ""))
            if not self.windows.allowed((peer, role), 360 if role else 20):
                return await reject(429, "Request limit reached. Retry in one minute.")
            if not role:
                return await reject(401, "A valid access key is required")
            scope.setdefault("state", {})["role"] = role
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                origin = request.headers.get("origin")
                if origin and origin not in (
                    "https://" + request.headers["host"],
                    "http://" + request.headers["host"],
                ):
                    return await reject(403, "Cross-origin request denied")
                chunks = bytearray()
                deadline = asyncio.get_running_loop().time() + 15
                while True:
                    try:
                        async with asyncio.timeout_at(deadline):
                            message = await receive()
                    except TimeoutError:
                        return await reject(408, "Request body deadline exceeded")
                    if message["type"] == "http.disconnect":
                        return
                    piece = message.get("body", b"")
                    if len(chunks) + len(piece) > self.limit:
                        return await reject(413, "Request is too large")
                    chunks.extend(piece)
                    if not message.get("more_body"):
                        break
                body = bytes(chunks)
                original_receive = receive

                async def replay():
                    nonlocal body
                    if body is None:
                        return await original_receive()
                    data, body = body, None
                    return {"type": "http.request", "body": data, "more_body": False}

                receive = replay

        async def headers(message):
            if message["type"] == "http.response.start":
                message["headers"] += [
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (
                        b"content-security-policy",
                        b"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                    ),
                ]
            await send(message)

        await self.app(scope, receive, headers)


def writer(request: Request):
    role = request.state.role
    if role not in {"admin", "operator"}:
        request.app.state.store.audit(role, "access.denied", {"capability": "operator"})
        raise HTTPException(403, "An operator key is required")
    return role


def administrator(request: Request):
    if request.state.role != "admin":
        request.app.state.store.audit(
            request.state.role, "access.denied", {"capability": "admin"}
        )
        raise HTTPException(403, "An administrator key is required")
    return "admin"
