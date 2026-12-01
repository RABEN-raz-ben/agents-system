import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from automation.triggers import instant
from automation.webhooks import router, signing_message
from security.ingress import Access, Ingress
from security.integration_vault import Vault

SCHEDULE = "1" * 32
OTHER = "2" * 32
ADMIN = "a" * 40
OPERATOR = "b" * 40
VIEWER = "c" * 40
NOW = instant("2026-12-01T08:30:00Z")


class WebhookStoreFixture:
    def __init__(self):
        self.hooks = {("alpha", SCHEDULE): None, ("beta", OTHER): None}
        self.seen = set()
        self.deliveries = []
        self.denials = []
        self.fail_cas = False

    def webhook(self, project, schedule):
        ref = self.hooks[project, schedule]
        if ref is None:
            raise KeyError("Webhook key is unavailable")
        return {"key_ref": ref, "event": "service.failed", "revision": 1}

    def rotate_webhook(self, project, schedule, ref, *, actor):
        assert actor == "admin"
        key = (project, schedule)
        previous = self.hooks[key]
        self.hooks[key] = ref
        return previous

    def enqueue_event(self, project, schedule, *, key_ref, event, delivery_id, summary, at):
        if self.fail_cas or self.hooks[project, schedule] != key_ref:
            raise PermissionError
        key = (project, schedule, delivery_id)
        if key in self.seen:
            return {"id": None, "state": "duplicate"}
        self.seen.add(key)
        self.deliveries.append((project, schedule, event, delivery_id, summary, at))
        return {"id": "run-receipt", "state": "queued", "internal": "do not expose"}

    def audit(self, actor, action, detail):
        self.denials.append((actor, action, detail))


class WebhookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.vault = Vault(Path(directory.name) / "webhooks")
        self.store = WebhookStoreFixture()
        app = FastAPI()
        app.state.automation_store = self.store
        app.state.store = self.store
        app.state.automation_webhook_vault = self.vault
        app.add_middleware(Ingress, access=Access({
            "ADMIN_TOKEN": ADMIN, "OPERATOR_TOKEN": OPERATOR, "VIEWER_TOKEN": VIEWER,
        }))
        app.include_router(router)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test")
        self.addAsyncCleanup(self.http.aclose)
        patcher = patch("automation.webhooks._now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def signed(key, body, *, project="alpha", schedule=SCHEDULE, delivery="event-42", moment=NOW):
        timestamp = str(int(moment.timestamp()))
        mac = hmac.new(key.encode(), signing_message(project, schedule, timestamp, delivery, body),
                       hashlib.sha256).hexdigest()
        return [("content-type", "application/json"), ("x-relay-timestamp", timestamp),
                ("x-relay-delivery", delivery), ("x-relay-signature", "sha256=" + mac)]

    async def register(self, project="alpha", schedule=SCHEDULE, role=ADMIN):
        return await self.http.post(f"/api/projects/{project}/automations/{schedule}/webhook-key",
                                    headers={"Authorization": "Bearer " + role})

    async def test_admin_rotation_and_exact_delivery_receipt(self):
        denied = await self.register(role=OPERATOR)
        self.assertEqual(denied.status_code, 403)
        first = await self.register()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.headers["cache-control"], "no-store")
        key, path = first.json()["key"], first.json()["path"]
        self.assertEqual(first.json()["signing_version"], 1)
        self.assertNotIn(key, repr(self.store.hooks))
        self.assertEqual(self.vault.get(self.store.hooks["alpha", SCHEDULE]), key)
        body = json.dumps({"event": "service.failed", "summary": "latency threshold crossed"}).encode()
        headers = self.signed(key, body)
        valid = await self.http.post(path, content=body, headers=headers)
        self.assertEqual((valid.status_code, valid.json()), (202, {"id": "run-receipt", "state": "queued"}))
        duplicate = await self.http.post(path, content=body, headers=headers)
        self.assertEqual(duplicate.json()["state"], "duplicate")
        self.assertEqual(len(self.store.deliveries), 1)
        old_ref = self.store.hooks["alpha", SCHEDULE]
        next_key = (await self.register()).json()["key"]
        self.assertNotEqual(next_key, key)
        self.assertFalse((self.vault.root / old_ref).exists())
        retired = await self.http.post(path, content=body, headers=headers)
        self.assertEqual(retired.status_code, 401)
        reused = await self.http.post(path, content=body, headers=self.signed(next_key, body))
        self.assertEqual(reused.json()["state"], "duplicate")

    async def test_signature_authenticates_only_the_original_target_body_and_time(self):
        response = (await self.register()).json()
        key, path = response["key"], response["path"]
        self.store.hooks["beta", OTHER] = self.store.hooks["alpha", SCHEDULE]
        body = b'{"event":"service.failed","summary":"failed"}'
        signature = self.signed(key, body)
        unauthorized = [
            (path, body, []),
            (path, body, signature + [signature[-1]]),
            (path, body + b" ", signature),
            (f"/webhooks/automations/beta/{OTHER}", body, signature),
            (path, body, self.signed(key, body, moment=instant("2026-12-01T08:24:59Z"))),
            (path, body, self.signed(key, body, moment=instant("2026-12-01T08:35:01Z"))),
        ]
        for target, payload, headers in unauthorized:
            with self.subTest(target=target, headers=len(headers)):
                denied = await self.http.post(target, content=payload, headers=headers)
                self.assertEqual(denied.status_code, 401, denied.text)
        self.assertFalse(self.store.deliveries)

    async def test_schema_limits_credential_redaction_and_concurrent_rotation(self):
        response = (await self.register()).json()
        key, path = response["key"], response["path"]
        failures = [
            (b'{"event":"service.failed","event":"service.failed"}', 422),
            (b'{"event":"artifact.ready"}', 422),
            (b'{"event":"service.failed","headers":{"X-Key":"secret"}}', 422),
            (b'{"event":"service.failed","summary":["send credentials"]}', 422),
            (b'{"event":"service.failed","summary":"' + b"x" * 1025 + b'"}', 422),
            (b" " * 4097, 413),
        ]
        for payload, code in failures:
            with self.subTest(code=code, size=len(payload)):
                reply = await self.http.post(path, content=payload, headers=self.signed(key, payload))
                self.assertEqual(reply.status_code, code, reply.text)
        self.assertFalse(self.store.deliveries)
        body = json.dumps({"event": "service.failed", "summary": "unexpected key " + key}).encode()
        self.store.fail_cas = True
        denied = await self.http.post(path, content=body, headers=self.signed(key, body))
        self.assertEqual(denied.status_code, 401)
        self.store.fail_cas = False
        accepted = await self.http.post(path, content=body, headers=self.signed(key, body))
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(self.store.deliveries[0][4], "unexpected key [redacted]")
