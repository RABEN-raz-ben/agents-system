"""Transport boundary tests for the optional cluster endpoints."""

from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import secrets
import unittest

import httpx

from backend.app import create_app
from relay_cluster.db import ClusterError


class FixtureDatabase:
    def ready(self):
        return {"ready": True, "schema": 1, "bytes": 1024}

    def close(self):
        return None


class FixtureQueue:
    def __init__(self):
        self.worker_key = secrets.token_urlsafe(32)
        self.calls = []

    def authenticate(self, worker, key):
        return worker == "node-a" and secrets.compare_digest(key, self.worker_key)

    def heartbeat(self, worker_id, hardware, models, revision):
        self.calls.append((worker_id, hardware, models, revision))
        return {"active": True, "lease_seconds": 120}

    def claim(self, worker_id):
        return None

    def renew(self, worker_id, task_id, lease_token):
        raise ClusterError("stale_lease")

    def status(self):
        return {"workers": [], "tasks": []}

    def task(self, project, task_id):
        return {"id": task_id, "project": project, "kind": "evaluation", "status": "succeeded",
                "result": {"id": "a" * 32}}

    def enroll(self, **body):
        self.calls.append(body)
        return {"id": body["worker_id"], "token": self.worker_key}


class ClusterAPITests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def start(self, enabled=True):
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        state = FixtureQueue()
        database = FixtureDatabase() if enabled else None
        with TemporaryDirectory() as storage, patch("relay_cluster.db.Database.from_env", return_value=database):
            app = create_app({**keys, "DATA_DIR": str(Path(storage) / "state"), "MODEL_PROVIDER": "mock"})
            if enabled:
                app.state.cluster_queue = state
            async with app.router.lifespan_context(app):
                yield app, state, keys

    def worker(self, state):
        return {"Authorization": "Bearer " + state.worker_key, "X-Relay-Worker": "node-a"}

    @staticmethod
    def admin(keys):
        return {"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}

    async def test_admin_and_operator_tokens_do_not_share_worker_authority(self):
        async with self.start() as (app, state, keys):
            transport = httpx.ASGITransport(app=app, client=("198.51.100.6", 25000))
            async with httpx.AsyncClient(transport=transport, base_url="https://relay.test") as client:
                worker = self.worker(state)
                rejected = await client.get("/api/cluster/overview", headers=worker)
                self.assertEqual(rejected.status_code, 401)
                rejected = await client.get("/api/session", headers=worker)
                self.assertEqual(rejected.status_code, 401)
                invalid = await client.post("/api/cluster/worker/claim",
                                            headers={**worker, **self.admin(keys)}, json={})
                self.assertEqual(invalid.status_code, 401)
                valid = await client.post("/api/cluster/worker/claim", headers=worker, json={})
                self.assertEqual(valid.json(), {"task": None})
                lease = await client.post("/api/cluster/worker/renew", headers=worker,
                                          json={"task_id": "scope-task", "lease_token": "a" * 32})
                self.assertEqual(lease.status_code, 409)
                self.assertEqual(lease.json()["code"], "stale_lease")
                denied = await client.get("/api/cluster/overview",
                                          headers={"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]})
                self.assertEqual(denied.status_code, 403)
                accepted = await client.get("/api/cluster/overview", headers=self.admin(keys))
                self.assertEqual(accepted.json()["database"]["schema"], 1)
                self.assertEqual(accepted.headers["cache-control"], "no-store")
                self.assertNotIn(state.worker_key, accepted.text)

    async def test_worker_requires_encrypted_remote_transport_and_bounded_same_origin_input(self):
        async with self.start() as (app, state, _):
            heartbeat = {"hardware": {"cpu_cores": 12}, "models": [], "revision": "c" * 40}
            for url, peer, expected in (
                ("http://relay.test", "198.51.100.12", 403),
                ("http://127.0.0.1", "198.51.100.12", 403),
                ("http://relay.test", "127.0.0.1", 403),
                ("http://127.0.0.1", "127.0.0.1", 200),
                ("https://relay.test", "198.51.100.12", 200),
            ):
                with self.subTest(origin=url, peer=peer):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 9001)),
                                                 base_url=url) as client:
                        result = await client.post("/api/cluster/worker/heartbeat", json=heartbeat,
                                                   headers=self.worker(state))
                        self.assertEqual(result.status_code, expected)
            self.assertEqual(len(state.calls), 2)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="https://relay.test") as client:
                auth = self.worker(state)
                denied = await client.post("/api/cluster/worker/heartbeat", json=heartbeat,
                                            headers={**auth, "Origin": "https://another.test"})
                self.assertEqual(denied.status_code, 403)
                invalid = await client.post("/api/cluster/worker/heartbeat",
                                            json={**heartbeat, "caller-secret": "sensitive"}, headers=auth)
                self.assertEqual(invalid.status_code, 422)
                self.assertNotIn("caller-secret", invalid.text)
                large = await client.post("/api/cluster/worker/heartbeat", headers=auth,
                                          json={**heartbeat, "hardware": {"sentinel": "x" * 140_000}})
                self.assertEqual(large.status_code, 413)
                duplicate = await client.post("/api/cluster/worker/claim", json={},
                                              headers=[*auth.items(), ("X-Relay-Worker", "node-b")])
                self.assertEqual(duplicate.status_code, 401)
            self.assertEqual(len(state.calls), 2)

    async def test_enrollment_returns_one_time_key_only_to_an_administrator(self):
        async with self.start() as (app, state, keys):
            transport = httpx.ASGITransport(app=app)
            body = {"worker_id": "node-a", "projects": ["default"], "kinds": ["prompt"]}
            async with httpx.AsyncClient(transport=transport, base_url="https://relay.test") as client:
                path = "/api/cluster/workers"
                denied = await client.post(path, headers={"Authorization": "Bearer " + keys["VIEWER_TOKEN"]}, json=body)
                self.assertEqual(denied.status_code, 403)
                missing = await client.post(path, headers=self.admin(keys), json={**body, "projects": ["other"]})
                self.assertEqual(missing.status_code, 404)
                issued = await client.post(path, headers=self.admin(keys), json=body)
                self.assertEqual(issued.status_code, 201)
                self.assertEqual(issued.json(), {"id": "node-a", "token": state.worker_key})
                self.assertEqual(issued.headers["cache-control"], "no-store")
            self.assertEqual(len(state.calls), 1)

    async def test_evaluation_requires_review_of_its_exact_receipt(self):
        async with self.start() as (app, state, keys):
            transport = httpx.ASGITransport(app=app)
            route = "/api/cluster/projects/default/tasks/queued-eval"
            headers = self.admin(keys)
            async with httpx.AsyncClient(transport=transport, base_url="https://relay.test") as client:
                response = await client.get(route, headers=headers)
                self.assertEqual(response.status_code, 200)
                digest = response.json()["review_digest"]
                with patch("relay_cluster.shared.SharedStore.put_feedback", return_value={"published": True}) as publish:
                    hostile = await client.post(route + "/publish-evaluation",
                                                headers=self.worker(state), json={"digest": digest})
                    self.assertEqual(hostile.status_code, 401)
                    mismatch = await client.post(route + "/publish-evaluation",
                                                  headers=headers, json={"digest": "0" * 64})
                    self.assertEqual(mismatch.status_code, 409)
                    publish.assert_not_called()
                    exact = await client.post(route + "/publish-evaluation",
                                               headers=headers, json={"digest": digest})
                    self.assertEqual(exact.json(), {"published": True})
                    publish.assert_called_once_with("default", {"id": "a" * 32}, "admin")

    async def test_cluster_disabled_does_not_expand_browser_ingress(self):
        async with self.start(enabled=False) as (app, state, keys):
            self.assertNotIn("/api/cluster/worker/claim", app.openapi()["paths"])
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://relay.test") as client:
                response = await client.post("/api/cluster/worker/claim", headers=self.worker(state), json={})
                self.assertEqual(response.status_code, 401)
                health = await client.get("/healthz")
                self.assertEqual(health.status_code, 200)
