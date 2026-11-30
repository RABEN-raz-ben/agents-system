import secrets
import unittest

import httpx
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse

from security.ingress import Access, Ingress


class IngressTests(unittest.IsolatedAsyncioTestCase):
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
