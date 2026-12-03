import asyncio
import hmac
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Request
from starlette.responses import HTMLResponse, JSONResponse

from security.ingress import Access, Ingress
from security import mac_login


class IngressTests(unittest.IsolatedAsyncioTestCase):
    async def test_annotation_styles_are_limited_to_the_direct_loopback_console(self):
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}

        async def endpoint(scope, receive, send):
            if scope["query_string"] == b"response=json":
                response = JSONResponse({"ok": True})
            else:
                status = 404 if scope["query_string"] == b"response=missing" else 200
                response = HTMLResponse("<h1>Console</h1>", status_code=status)
            await response(scope, receive, send)

        app = Ingress(endpoint, Access(keys))
        local = mac_login.ORIGIN
        for url, peer, headers, path, allowed in (
            (local, "127.0.0.1", {"sec-fetch-site": "none", "sec-fetch-dest": "document"}, "/", True),
            (local, "127.0.0.1", {"sec-fetch-site": "same-origin"}, "/index.html", True),
            (local, "127.0.0.1", {}, "/", True),
            (local, "127.0.0.1", {}, "/?response=json", False),
            (local, "127.0.0.1", {}, "/?response=missing", False),
            (local, "127.0.0.1", {}, "/other.html", False),
            (local, "127.0.0.1", {}, "/api/test", False),
            (local, "127.0.0.1", {"sec-fetch-dest": "iframe"}, "/", False),
            (local, "127.0.0.1", {"sec-fetch-site": "cross-site"}, "/", False),
            (local, "127.0.0.1", {"x-forwarded-host": "relay.test"}, "/", False),
            (local, "192.0.2.1", {}, "/", False),
            (local, "127.0.0.1", [("host", "127.0.0.1:8780"), ("host", "relay.test")], "/", False),
            ("http://relay.test", "127.0.0.1", {}, "/", False),
            ("https://127.0.0.1:8780", "127.0.0.1", {}, "/", False),
        ):
            with self.subTest(url=url, peer=peer, headers=headers, path=path):
                transport = httpx.ASGITransport(app=app, client=(peer, 54321))
                async with httpx.AsyncClient(transport=transport, base_url=url) as client:
                    response = await client.get(path, headers=headers)
                csp = response.headers["content-security-policy"].split("; ")
                self.assertIn("script-src 'self'", csp)
                self.assertIn("frame-ancestors 'none'", csp)
                self.assertIn("style-src 'self' 'unsafe-inline'" if allowed else "style-src 'self'", csp)
                self.assertEqual("style-src-attr 'none'" in csp, allowed)

    async def test_authentication_follows_the_router_through_a_mount(self):
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        mounted = FastAPI()
        mounted.add_middleware(Ingress, access=Access(keys))

        @mounted.get("/healthz")
        def health():
            return {"ok": True}

        @mounted.get("/api/test")
        def endpoint(request: Request):
            return {"role": request.state.role}

        app = FastAPI()
        app.mount("/workbench", mounted)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://console.test") as client:
            health_response = await client.get("/workbench/healthz")
            self.assertEqual(health_response.status_code, 200)
            anonymous = await client.get("/workbench/api/test")
            self.assertEqual(anonymous.status_code, 401)
            authorized = await client.get("/workbench/api/test", headers={
                "Authorization": "Bearer " + keys["VIEWER_TOKEN"],
            })
            self.assertEqual(authorized.json(), {"role": "viewer"})

    async def test_browser_origins_authentication_and_denial_headers(self):
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}

        async def endpoint(scope, receive, send):
            await JSONResponse({"role": scope["state"]["role"]})(scope, receive, send)

        transport = httpx.ASGITransport(app=Ingress(endpoint, Access(keys)))
        async with httpx.AsyncClient(transport=transport, base_url="http://console.test") as client:
            auth = {"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}
            for browser_headers, status in (
                ({}, 200),
                ({"Origin": "http://console.test"}, 200),
                ({"Origin": "https://console.test", "Sec-Fetch-Site": "same-origin"}, 200),
                ({"Origin": "https://console.test"}, 403),
                ({"Origin": "http://other.test"}, 403),
                ({"Sec-Fetch-Site": "same-site"}, 403),
            ):
                with self.subTest(headers=browser_headers):
                    response = await client.post("/api/test", headers={**auth, **browser_headers})
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.headers["cache-control"], "no-store")
            ambiguous = list(auth.items()) * 2
            response = await client.post("/api/test", headers=ambiguous)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["x-frame-options"], "DENY")


class MacLoginTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / ".env.mac-login.sqlite3"
        self.keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.pair_headers = {"origin": mac_login.ORIGIN, "x-relay-pair": "1",
                             "content-type": "text/plain;charset=UTF-8", "sec-fetch-site": "same-origin"}

    def client(self, peer="127.0.0.1", enabled=True):
        async def endpoint(scope, receive, send):
            await JSONResponse({"role": scope["state"]["role"]})(scope, receive, send)
        app = Ingress(endpoint, Access(self.keys), self.path if enabled else None)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 54321)),
                                 base_url=mac_login.ORIGIN)

    @staticmethod
    def auth(secret, issued=None):
        timestamp = str(int(time.time()) if issued is None else issued)
        signature = hmac.digest(bytes.fromhex(secret), ("relay-mac-login-v1:" + timestamp).encode(), "sha256").hex()
        return {"authorization": f"Bearer mac.{timestamp}.{signature}"}

    async def pair(self, client, code):
        return await client.post("/mac-login/pair", content=code, headers=self.pair_headers)

    async def test_pairing_replacement_and_revocation(self):
        async with self.client() as client:
            self.assertEqual((await self.pair(client, "x" * 43)).status_code, 403)
            self.assertFalse(self.path.exists())
            code = mac_login.begin_pairing(self.path)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertFalse(mac_login.pairing_completed(self.path, code))
            responses = await asyncio.gather(self.pair(client, code), self.pair(client, code))
            self.assertEqual(sorted(r.status_code for r in responses), [200, 403])
            self.assertTrue(mac_login.pairing_completed(self.path, code))
            response = next(r for r in responses if r.is_success)
            self.assertEqual(response.headers["cache-control"], "no-store")
            secret = response.json()["secret"]
            self.assertRegex(secret, "^[a-f0-9]{64}$")
            self.assertNotIn(secret, self.keys.values())
            auth = self.auth(secret)
            self.assertEqual((await client.get("/api/test", headers=auth)).json(), {"role":"operator"})
            for headers in ({"host": "remote.test"}, {"origin": "https://remote.test"},
                            {"sec-fetch-site": "cross-site"}, {"forwarded": "for=192.0.2.1"},
                            {"x-forwarded-host": "remote.test"}, {"via": "1.1 proxy"}):
                self.assertEqual((await client.get("/api/test", headers={**auth, **headers})).status_code, 401)
            for issued in (int(time.time()) + 60, int(time.time()) - mac_login.SESSION_SECONDS):
                self.assertEqual((await client.get("/api/test", headers=self.auth(secret, issued))).status_code, 401)
            self.assertEqual((await client.get("/api/test", headers=self.auth("0" * 64))).status_code, 401)
            self.path.chmod(0o644)
            self.assertEqual((await client.get("/api/test", headers=auth)).status_code, 401)
            self.path.chmod(0o600)
            for other_client in (self.client("192.0.2.9"), self.client(enabled=False)):
                async with other_client:
                    self.assertEqual((await other_client.get("/api/test", headers=auth)).status_code, 401)
            rotated = {**self.keys, "OPERATOR_TOKEN": secrets.token_urlsafe(32)}
            with patch.dict(self.keys, rotated), self.subTest("operator rotation"):
                async with self.client() as changed:
                    self.assertEqual((await changed.get("/api/test", headers=auth)).status_code, 401)
            next_code = mac_login.begin_pairing(self.path)
            self.assertEqual((await client.get("/api/test", headers=auth)).status_code, 200)
            next_secret = (await self.pair(client, next_code)).json()["secret"]
            self.assertFalse(mac_login.pairing_completed(self.path, code))
            self.assertEqual((await client.get("/api/test", headers=auth)).status_code, 401)
            self.assertEqual((await client.get("/api/test", headers=self.auth(next_secret))).status_code, 200)
            mac_login.revoke(self.path)
            self.assertEqual((await client.get("/api/test", headers=self.auth(next_secret))).status_code, 401)

    async def test_deny_invalid_pairing_requests(self):
        code = mac_login.begin_pairing(self.path)
        async with self.client() as client:
            for changes, status in (({"host":"localhost:8780"}, 404), ({"origin":None}, 404),
                                    ({"origin":"https://relay.test"}, 404), ({"via":"proxy"}, 404),
                                    ({"sec-fetch-site":"cross-site"}, 404), ({"x-relay-pair":None}, 403),
                                    ({"content-type":"application/json"}, 415)):
                headers = {k:v for k,v in (self.pair_headers | changes).items() if v is not None}
                response = await client.post("/mac-login/pair", content=code, headers=headers)
                self.assertEqual(response.status_code, status)
            self.assertEqual((await self.pair(client, code + "x")).status_code, 413)
            for denial_client in (self.client("192.0.2.10"), self.client(enabled=False)):
                async with denial_client:
                    self.assertEqual((await self.pair(denial_client, code)).status_code, 404)
            with patch("security.mac_login.time.time", return_value=time.time() + mac_login.PAIR_SECONDS):
                self.assertEqual((await self.pair(client, code)).status_code, 403)
            self.assertFalse(mac_login.pairing_completed(self.path, code))
            for _ in range(10):
                self.assertEqual((await self.pair(client, "!" * 43)).status_code, 403)
            self.assertEqual((await self.pair(client, code)).status_code, 429)
