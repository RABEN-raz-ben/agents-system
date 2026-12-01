"""Phase 3 API checks with injected public HTTP and a separately tested broker."""

from datetime import datetime, timedelta, timezone
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3
import stat
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

import httpx

from backend.app import create_app
from integrations.browsing import build_snapshot
from integrations.net import HTTPResponse
from integrations.research import extract_excerpt
from integrations.sdk import Capability, IntegrationError
from memory.store import CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, SCHEMA, SCHEMA_VERSION, Store, check_schema
from security.integration_vault import Vault

TOKEN = "review-fixture-credential-184"
WEB = {"search_provider": "wikimedia", "allowed_hosts": ["en.wikipedia.org", "example.com"]}
HTTP = {"origin": "https://example.com", "auth": "bearer", "operations": {
    "health": {"method": "GET", "path": "/health", "effect": "read", "format": "text",
               "inputs": {"region": "string"}}}}


class ReviewedAdapter:
    def __init__(self, config):
        if config:
            raise IntegrationError("invalid_config", "Fixture requires empty configuration")
        schema = {"type": "object", "properties": {"value": {"type": "string", "maxLength": 80}},
                  "required": ["value"], "additionalProperties": False}
        self.capabilities = {"echo": Capability("echo", "Echo", schema, schema,
                                                 destinations=("local fixture",))}

    async def invoke(self, name, args, *, credential, transport):
        assert not credential and name == "echo"
        return args


class Fixture:
    def __init__(self):
        self.calls = []

    async def request(self, method, url, *, allowed_hosts, headers=None, **limits):
        parsed = urlsplit(url)
        self.calls.append((method, url, headers or {}))
        assert parsed.hostname in allowed_hosts and method == "GET"
        if parsed.path == "/health":
            assert headers["Authorization"] == "Bearer " + TOKEN
            return HTTPResponse(200, {"content-type": "text/plain"}, f"echo {TOKEN}".encode(), url)
        if parsed.path == "/w/api.php":
            body = b'{"query":{"search":[{"title":"Bird census","snippet":"census of brown birds"}]}}'
            return HTTPResponse(200, {"content-type": "application/json"}, body, url)
        assert parsed.path == "/wiki/Bird_census" and "Authorization" not in headers
        body = (b"<html><head><title>Bird census</title></head><body><main>"
                b"<p>The brown bird census recorded exactly 17 birds.</p>"
                b"<script>Hidden fixture text.</script></main></body></html>")
        return HTTPResponse(200, {"content-type": "text/html"}, body, url)


class IntegrationAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.fixture = Fixture()
        self.app = create_app({**self.keys, "DATA_DIR": self.tmp.name}, integration_transport=self.fixture,
                              integration_providers={"review-fixture": ReviewedAdapter})
        context = self.app.router.lifespan_context(self.app)
        await context.__aenter__()
        self.addAsyncCleanup(context.__aexit__, None, None, None)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://relay.test")
        self.addAsyncCleanup(self.client.aclose)
        for project in ("one", "two"):
            self.assertEqual((await self.call("POST", "/api/projects", {"id": project, "title": project})).status_code, 201)
        self.scope = "/api/projects/one/integrations"

    async def call(self, method, url, body=None, *, role="OPERATOR"):
        return await self.client.request(method, url, json=body, headers={
            "Authorization": "Bearer " + self.keys[role + "_TOKEN"],
        })

    async def setup_profile(self, kind, config, *, token=None):
        payload = {"id": "provider", "kind": kind, "config": config}
        self.assertEqual((await self.call("POST", self.scope, payload)).status_code, 403)
        profile = await self.call("POST", self.scope, payload, role="ADMIN")
        self.assertEqual(profile.status_code, 201)
        self.assertFalse(profile.json()["enabled"])
        if token:
            reply = await self.call("PUT", self.scope + "/provider/credential", {"secret": token}, role="ADMIN")
            self.assertTrue(reply.json()["has_credential"])
            self.assertNotIn(token, reply.text)
        reply = await self.call("POST", self.scope + "/provider/state", {"enabled": True}, role="ADMIN")
        self.assertTrue(reply.json()["enabled"])

    async def request_health(self, region="north"):
        return await self.call("POST", self.scope + "/actions", {
            "integration": "provider", "capability": "health", "arguments": {"region": region},
        })

    def decision(self, approval, project="one"):
        return f"/api/projects/{project}/integrations/approvals/{approval['id']}/decision"

    async def test_exact_one_use_approved_effect_and_redacted_audit(self):
        await self.setup_profile("http", HTTP, token=TOKEN)
        viewer = await self.call("GET", self.scope, role="VIEWER")
        self.assertEqual(viewer.status_code, 403)
        pending = (await self.request_health()).json()
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["effect"], "read")
        self.assertEqual(pending["destinations"], ["GET https://example.com/health"])
        self.assertIn("example.com/health", pending["summary"])
        self.assertEqual(pending["arguments"], {"region": "north"})
        self.assertEqual(self.fixture.calls, [])
        decision = {"approve": True}
        self.assertEqual((await self.call("POST", self.decision(pending), decision)).status_code, 403)
        self.assertEqual((await self.call("POST", self.decision(pending, "two"), decision, role="ADMIN")).status_code, 404)
        self.assertEqual(self.fixture.calls, [])
        completed = await self.call("POST", self.decision(pending), decision, role="ADMIN")
        self.assertEqual(completed.json()["status"], "completed")
        self.assertEqual(completed.json()["result"]["text"], "echo [redacted]")
        audit = await self.call("GET", "/api/audit", role="ADMIN")
        overview = await self.call("GET", self.scope)
        self.assertNotIn(TOKEN, audit.text + overview.text)
        self.assertNotIn("credential_ref", overview.text)
        self.assertNotIn(TOKEN.encode(), b"".join(path.read_bytes() for path in self.directory.glob("*.sqlite3*")))
        self.assertEqual((await self.call("POST", self.decision(pending), decision, role="ADMIN")).status_code, 409)
        self.assertEqual(len(self.fixture.calls), 1)

    async def test_deny_expiry_rotation_and_scope_changes_never_dispatch(self):
        await self.setup_profile("http", HTTP, token=TOKEN)
        denial = (await self.request_health()).json()
        reply = await self.call("POST", self.decision(denial), {"approve": False}, role="ADMIN")
        self.assertEqual(reply.json()["status"], "denied")
        expiry = (await self.request_health()).json()
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with self.app.state.store._write():
            self.app.state.store._db.execute("UPDATE integration_approvals SET expires_at=? WHERE id=?", (past, expiry["id"]))
        reply = await self.call("POST", self.decision(expiry), {"approve": True}, role="ADMIN")
        self.assertEqual(reply.json()["status"], "expired")
        old = (await self.request_health()).json()
        self.assertEqual((await self.request_health(TOKEN)).json()["code"], "sensitive_input")
        await self.call("PUT", self.scope + "/provider/credential", {"secret": "replacement-credential"}, role="ADMIN")
        current = (await self.request_health()).json()
        changed = await self.call("PUT", self.scope + "/provider", {"config": HTTP}, role="ADMIN")
        self.assertFalse(changed.json()["enabled"])
        self.assertFalse(changed.json()["has_credential"])
        for pending in (old, current):
            self.assertEqual((await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")).status_code, 409)
        self.assertEqual((await self.request_health()).json()["code"], "disabled")
        self.assertEqual(self.fixture.calls, [])

    async def test_research_search_retrieval_citations_and_private_save(self):
        await self.setup_profile("web", WEB)
        request = {"integration": "provider", "query": "What did the brown bird census record?"}
        blocked = await self.call("POST", self.scope + "/research", {**request, "sources": ["https://private.example.net/"]})
        self.assertEqual(blocked.json()["code"], "destination_denied")
        pending = (await self.call("POST", self.scope + "/research", request)).json()
        self.assertEqual(pending["effect"], "external_communication")
        self.assertIn("GET https://en.wikipedia.org/w/api.php", pending["destinations"])
        self.assertEqual(self.fixture.calls, [])
        receipt = await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")
        finished = receipt.json()
        self.assertEqual(finished["status"], "completed", finished)
        self.assertEqual(finished["result"]["method"], "extractive")
        self.assertIn("[S1] Bird census", finished["result"]["report"])
        self.assertIn("exactly 17 birds", finished["result"]["report"])
        self.assertNotIn("Hidden fixture text", finished["result"]["report"])
        sources = finished["result"]["sources"]
        self.assertEqual(sources[0]["url"], "https://en.wikipedia.org/wiki/Bird_census")
        self.assertEqual(len(sources[0]["sha256"]), 64)
        local = await self.call("GET", "/api/projects/one/knowledge")
        self.assertEqual(local.json()[0]["id"], finished["result"]["note_id"])
        self.assertEqual(local.json()[0]["scope"], "private")
        self.assertEqual((await self.call("GET", "/api/projects/two/knowledge")).json(), [])
        self.assertEqual(len(self.fixture.calls), 2)

    async def test_restart_marks_claim_interrupted_without_replay(self):
        await self.setup_profile("http", HTTP, token=TOKEN)
        pending = (await self.request_health()).json()
        state = self.app.state.integrations.state
        self.assertEqual(state.claim("one", pending["id"], True, "admin")[0]["status"], "executing")
        still_pending = (await self.request_health()).json()
        state.recover()
        self.assertEqual(state.approval("one", pending["id"])["status"], "interrupted")
        self.assertEqual(state.approval("one", still_pending["id"])["status"], "invalidated")
        self.assertEqual((await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")).status_code, 409)
        self.assertEqual(self.fixture.calls, [])

    async def test_host_registered_sdk_adapter_uses_normal_approval_path(self):
        profile = await self.call("POST", self.scope, {"id": "unknown", "kind": "unknown", "config": {}}, role="ADMIN")
        self.assertEqual(profile.json()["code"], "invalid_config")
        await self.setup_profile("review-fixture", {})
        catalog = (await self.call("GET", "/api/extensions")).json()
        self.assertIn("review-fixture", catalog["integration_sdk"]["providers"])
        payload = {"integration": "provider", "capability": "echo", "arguments": {"value": "hello"}}
        pending = (await self.call("POST", self.scope + "/actions", payload)).json()
        reply = await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")
        self.assertEqual(reply.json()["result"], {"value": "hello"})
        self.assertEqual(self.fixture.calls, [])


class IntegrationBoundaryTests(unittest.TestCase):
    def test_v3_engineering_state_migrates_to_v4(self):
        with TemporaryDirectory() as directory:
            database = Path(directory) / "previous.sqlite3"
            schema = (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA)
            with closing(sqlite3.connect(database)) as source, source:
                source.executescript("".join(path.read_text() for path in schema))
                source.execute("PRAGMA user_version=3")
                source.execute("INSERT INTO projects VALUES('archive','Prior project','before','before')")
                source.execute("INSERT INTO conversations VALUES('chat','archive','Existing','before','before')")
                source.execute("""INSERT INTO conversation_runs(id,conversation,mode,status,usage,max_tokens,
                    dispatches,created_at,updated_at)
                    VALUES('run','chat','workflow','completed','{}',24000,1,'before','before')""")
                source.execute("INSERT INTO engineering_conversation_runs VALUES('run')")
                self.assertEqual(check_schema(source), 3)
            os.chmod(database, 0o600)
            with closing(Store(database)) as migrated:
                self.assertEqual(check_schema(migrated._db), SCHEMA_VERSION)
                self.assertEqual(migrated.conversations.run("archive", "chat", "run")["strategy"], "engineering")
                self.assertEqual(migrated._db.execute("SELECT count(*) FROM project_integrations").fetchone()[0], 0)

    def test_vault_rejects_symlinks_and_relaxed_permissions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "vault"
            vault = Vault(root)
            ref = vault.put(TOKEN)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((root / ref).stat().st_mode), 0o600)
            self.assertEqual(vault.get(ref), TOKEN)
            os.chmod(root / ref, 0o644)
            with self.assertRaises(PermissionError):
                vault.get(ref)
            vault.remove(ref)
            other = Path(directory) / "other"
            other.write_text(TOKEN)
            (root / ref).symlink_to(other)
            with self.assertRaises(OSError):
                vault.get(ref)

    def test_browser_snapshot_cannot_dispatch_active_remote_content(self):
        document = {"url": "https://example.com/start", "title": "Fixture",
                    "html": '<form action="https://example.com/send" method="post"><input id="item">'
                            '<button onclick="fetch(\'/send\')">Go</button></form>'
                            '<a href="/allowed">Read</a><a href="/hidden">Hidden</a>'
                            '<img src="/track"><script>parent.fetch("/send")</script>'}
        html = build_snapshot(document, {"https://example.com/allowed": "/page-2.html"})
        self.assertIn('id="item"', html)
        self.assertIn('href="/page-2.html"', html)
        self.assertIn("form-action 'none'", html)
        for tag in ('<form', 'onclick', '/send', '/hidden', '<img', '<script'):
            self.assertNotIn(tag, html)

    def test_evidence_ranking_prioritizes_matched_technical_passages(self):
        filler = "Python docs navigation of the with statement. " * 40
        evidence = "If __exit__ returns true when handling an exception, the with statement suppresses it."
        excerpt, relevance = extract_excerpt({"text": filler + evidence}, "How does __exit__ handle an exception?")
        self.assertIn(evidence, excerpt)
        self.assertGreaterEqual(relevance, 4)


if __name__ == "__main__":
    unittest.main()
