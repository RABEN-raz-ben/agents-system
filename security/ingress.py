"""Single-tenant role keys and bounded, same-origin browser ingress."""

import asyncio
from collections import OrderedDict
import ipaddress
import re
import time

from fastapi import HTTPException, Request
from starlette._utils import get_route_path
from starlette.responses import JSONResponse
from .credentials import Access


def _content_security_policy(request, path, response, *, hosted):
    styles = b"style-src 'self'; "
    if not hosted and path in {"/", "/index.html"} and request.method in {"GET", "HEAD"}:
        from . import mac_login
    else:
        mac_login = None
    if (mac_login is not None
            and response["status"] == 200
            and mac_login.canonical_loopback_request(request)
            and request.headers.getlist("sec-fetch-site") in ([], ["none"], ["same-origin"])
            and request.headers.getlist("sec-fetch-dest") in ([], ["document"])
            and any(name == b"content-type" and value.split(b";", 1)[0] == b"text/html"
                    for name, value in response["headers"])):
        # Codex injects its annotation stylesheet into the local document.
        styles = b"style-src 'self' 'unsafe-inline'; style-src-attr 'none'; "
    return (b"default-src 'self'; script-src 'self'; " + styles
            + b"connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


async def _bounded_body(receive, reject, limit):
    chunks = bytearray()
    deadline = asyncio.get_running_loop().time() + 15
    while True:
        try:
            async with asyncio.timeout_at(deadline):
                message = await receive()
        except TimeoutError:
            await reject(408, "Request body deadline exceeded")
            return None
        if message["type"] == "http.disconnect":
            return None
        piece = message.get("body", b"")
        if len(chunks) + len(piece) > limit:
            await reject(413, "Request is too large")
            return None
        chunks.extend(piece)
        if not message.get("more_body"):
            return bytes(chunks)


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


_WORKER_PATHS = frozenset(
    "/api/cluster/worker/" + action for action in ("heartbeat", "claim", "renew", "checkpoint", "finish", "personal-learning-control")
)
_JOIN_ENDPOINTS = {("GET", "/api/cluster/join/state"), ("POST", "/api/cluster/join/exchange")}
_MEMBER_PATH = re.compile(r"/api/cluster/member/(?:state|projects/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+){1,3})")
_CLUSTER_ID = re.compile(r"[a-f0-9]{32}")
_WORKER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_WORKER_AUTH = re.compile(r"Bearer [A-Za-z0-9_-]{32,160}")
_HOSTED_AUTH = re.compile(r"Bearer web_[A-Za-z0-9_-]{43}")


def _secure_worker_transport(request):
    if request.url.scheme == "https":
        return True
    if request.url.scheme != "http" or request.client is None:
        return False
    try:
        return (ipaddress.ip_address(request.client.host).is_loopback
                and ipaddress.ip_address(request.url.hostname).is_loopback)
    except ValueError:
        return False


class Ingress:
    limit = 384 * 1024

    def __init__(self, app, access, mac_login_path=None, *, worker_api=False, hosted=False):
        self.worker_api = worker_api
        self.hosted = hosted
        self.app = app
        self.access = access
        self.windows = Windows()
        self.mac_login_path = mac_login_path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        # Use the same root_path handling as the router for ASGI mounts and proxies.
        path = get_route_path(scope)

        async def headers(message):
            if message["type"] == "http.response.start":
                message["headers"] += [
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"content-security-policy", _content_security_policy(request, path, message, hosted=self.hosted)),
                ]
            await send(message)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(
                scope, receive, headers
            )

        if path == "/mac-login/pair":
            from . import mac_login

            if self.mac_login_path is None or not mac_login.local_request(request, pairing=True):
                return await reject(404, "Unavailable")
            if request.method != "POST" or request.headers.getlist("x-relay-pair") != ["1"]:
                return await reject(403, "Pairing denied")
            types = request.headers.getlist("content-type")
            if len(types) != 1 or types[0].partition(";")[0].strip().lower() != "text/plain":
                return await reject(415, "Plain text required")
            if not self.windows.allowed(("mac-pair", request.client.host), 12):
                return await reject(429, "Request limit reached. Retry in one minute.")
            body = await _bounded_body(receive, reject, 43)
            if body is None:
                return
            secret = mac_login.redeem(self.mac_login_path, body, self.access.keys["operator"])
            if secret is None:
                return await reject(403, "Pairing denied")
            return await JSONResponse({"secret": secret})(scope, receive, headers)
        if path.startswith("/api/"):
            if self.hosted and not _secure_worker_transport(request):
                return await reject(403, "Secure coordinator connection required")
            peer = request.client.host if request.client else "local"
            auth = request.headers.getlist("authorization")
            worker_request = self.worker_api and path in _WORKER_PATHS
            joining = self.worker_api and (request.method, path) in _JOIN_ENDPOINTS
            member = self.worker_api and _MEMBER_PATH.fullmatch(path)
            hosted_member = self.hosted and (member or path == "/api/session") and len(auth) == 1 and _HOSTED_AUTH.fullmatch(auth[0])
            if hosted_member:
                role = "hosted_member"
            elif joining or member:
                if not _secure_worker_transport(request):
                    return await reject(403, "Secure coordinator connection required")
                identities = request.headers.getlist("x-relay-member")
                clusters = request.headers.getlist("x-relay-cluster-id")
                role = ("join" if joining and (request.method == "GET" or not auth) else
                        "member" if member and len(auth) == len(identities) == len(clusters) == 1
                        and _WORKER_AUTH.fullmatch(auth[0]) and _WORKER_ID.fullmatch(identities[0])
                        and _CLUSTER_ID.fullmatch(clusters[0]) else None)
            elif worker_request:
                if not _secure_worker_transport(request):
                    return await reject(403, "Secure worker connection required")
                identities = request.headers.getlist("x-relay-worker")
                # The route authenticates this candidate identity against PostgreSQL.
                role = ("worker" if len(auth) == len(identities) == 1
                        and _WORKER_AUTH.fullmatch(auth[0]) and _WORKER_ID.fullmatch(identities[0]) else None)
            else:
                role = self.access.identify(auth[0]) if len(auth) == 1 else None
                if self.mac_login_path is not None:
                    from . import mac_login

                if (not role and self.mac_login_path is not None and len(auth) == 1
                        and auth[0].startswith("Bearer mac.") and mac_login.local_request(request)
                        and mac_login.valid_session(self.mac_login_path, auth[0], self.access.keys["operator"])):
                    role = "operator"
            maximum = 20 if not role or role == "join" else 360
            if not self.windows.allowed((peer, role), maximum):
                return await reject(429, "Request limit reached. Retry in one minute.")
            if not role:
                return await reject(401, "A valid access key is required")
            scope.setdefault("state", {})["role"] = role
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                if not _same_origin(request):
                    return await reject(403, "Cross-origin request denied")
                body = await _bounded_body(receive, reject, min(self.limit, 128 * 1024) if worker_request or member or joining else self.limit)
                if body is None:
                    return
                original_receive = receive

                async def replay():
                    nonlocal body
                    if body is None:
                        return await original_receive()
                    data, body = body, None
                    return {"type": "http.request", "body": data, "more_body": False}

                receive = replay

        await self.app(scope, receive, headers)


def _same_origin(request):
    site = request.headers.getlist("sec-fetch-site")
    if site and site != ["same-origin"]:
        return False
    origin = request.headers.getlist("origin")
    if not origin:
        return True
    host = request.headers.getlist("host")
    if len(origin) != 1 or len(host) != 1 or not host[0]:
        return False
    if origin[0] == request.scope["scheme"] + "://" + host[0]:
        return True
    # Tailscale Serve terminates TLS and forwards plain HTTP. Modern browsers
    # attest the original page origin without relying on proxy-provided headers.
    return (site == ["same-origin"] and request.scope["scheme"] == "http"
            and origin[0] == "https://" + host[0])


def writer(request: Request):
    role = request.state.role
    if role not in {"admin", "operator"}:
        request.app.state.store.audit(role, "access.denied", {"capability": "operator"})
        raise HTTPException(403, "An operator key is required")
    return role


def administrator(request: Request):
    if request.state.role != "admin":
        if not getattr(request.app.state, "control_plane", False):
            request.app.state.store.audit(request.state.role, "access.denied", {"capability": "admin"})
        raise HTTPException(403, "An administrator key is required")
    if getattr(request.app.state, "control_plane", False) and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        database = request.app.state.cluster_db
        with database.transaction() as conn:
            database.limit_requests(conn, "admin", 90)
    return "admin"
