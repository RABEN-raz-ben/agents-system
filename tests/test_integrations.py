"""Phase 3 API checks with injected public HTTP and a separately tested broker."""

from datetime import datetime, timedelta, timezone
from contextlib import closing
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import stat
import subprocess
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote, urlsplit

import httpx

from backend.app import create_app
from integrations.browsing import build_snapshot
from integrations.net import HTTPResponse, NetworkUnavailable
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


class GitHubFixture:
    endpoint = "https://api.github.com/repos/owner/example"

    def __init__(self):
        self.calls = []
        self.writes = []
        self.head = "a" * 40
        self.base = "b" * 40
        self.post_head = self.head
        self.lose_response = False
        self.issue = {"number": 7, "title": "Fixture request", "state": "open", "body": "Synthetic details"}

    async def request(self, method, url, *, allowed_hosts, headers, body=None, **limits):
        assert tuple(allowed_hosts) == ("api.github.com",) and url.startswith(self.endpoint + "/")
        assert headers["Authorization"] == "Bearer " + TOKEN
        self.calls.append((method, url))
        route = url.removeprefix(self.endpoint)
        if method == "GET" and route == "/branches/relay%2Ffeature":
            data = {"name": "relay/feature", "commit": {"sha": self.head}}
        elif method == "GET" and route == "/branches/main":
            data = {"name": "main", "commit": {"sha": self.base}}
        elif method == "GET" and route == "/issues/7":
            data = self.issue
        elif method == "POST" and route == "/pulls":
            self.writes.append(json.loads(body))
            if self.lose_response:
                raise NetworkUnavailable("Simulated response loss")
            repo = {"full_name": "owner/example"}
            data = {"number": 18, "draft": True, "head": {"repo": repo, "ref": "relay/feature", "sha": self.post_head},
                    "base": {"repo": repo, "ref": "main", "sha": self.base}}
        else:
            raise AssertionError("Unreviewed fixture destination or method")
        return HTTPResponse(201 if method == "POST" else 200, {"content-type": "application/json"}, json.dumps(data).encode(), url)


class DeliveryFixture(GitHubFixture):
    """Synthetic remote Git data and isolated broker export for approved HTTP workflows."""

    pins = {"commit": "b" * 40, "candidate_id": "d" * 32, "base_revision": "0" * 64, "candidate_revision": "1" * 64}
    files = [{"path": "price.py", "before_blob": "9" * 40, "content": "value = 17\n", "mode": "100644"}]
    tree = "3" * 40
    source = "invoice"
    repository = "owner/example"
    suffix = "feature"

    def __init__(self):
        super().__init__()
        self.exists = False
        self.lose_ref = False
        self.pr = None
        self.remote_tree = self.tree
        self.exported_files = [dict(item) for item in self.files]
        self.draft_title_override = None

    async def call(self, project, operation, args):
        assert project == "one" and operation == "checkout.export_adopted" and args == self.pins
        return {**args, "tree": self.tree, "source": self.source, "files": self.exported_files}

    async def request(self, method, url, *, allowed_hosts, headers, body=None, **limits):
        assert tuple(allowed_hosts) == ("api.github.com",) and headers["Authorization"] == "Bearer " + TOKEN
        branch = "relay/" + self.suffix
        if url in ("https://api.github.com/user", self.endpoint) and method == "GET":
            actor = {"id": 10} if url.endswith("/user") else {
                "id": 20, "full_name": self.repository, "default_branch": "main", "permissions": {"push": True}}
            return HTTPResponse(200, {}, json.dumps(actor).encode(), url)
        assert url.startswith(self.endpoint + "/")
        path = url.removeprefix(self.endpoint)
        if path.startswith("/branches/main"):
            return await super().request(method, url, allowed_hosts=allowed_hosts, headers=headers, body=body, **limits)
        self.calls.append((method, url))
        status, record = 200, {}
        if method == "POST":
            status = 201
            payload = json.loads(body)
            self.writes.append((path, payload))
            if path == "/git/trees":
                assert payload["tree"] == [{"path": "price.py", "mode": "100644", "type": "blob", "content": "value = 17\n"}]
                assert payload["base_tree"] == "4" * 40
                record = {"sha": self.remote_tree}
            elif path == "/git/commits":
                assert payload["parents"] == [self.base] and payload["tree"] == self.tree
                self.commit = {"parents": [{"sha": self.base}], "tree": {"sha": self.tree}, "sha": self.head,
                               "message": payload["message"]}
                record = self.commit
            elif path == "/git/refs":
                assert payload == {"ref": "refs/heads/" + branch, "sha": self.head} and not self.exists
                self.exists = True
                record = {"ref": payload["ref"], "object": {"sha": self.head}}
                if self.lose_ref:
                    raise NetworkUnavailable("Fixture lost the response to fresh ref creation")
            elif path == "/pulls":
                assert self.pr is None and payload["draft"] and payload["base"] == "main" and payload["head"] == branch
                repo = {"id": 20, "full_name": self.repository}
                self.pr = record = {"number": 18, "state": "open", "draft": True, "merged": False, "merged_at": None,
                                    "user": {"id": 10}, "title": self.draft_title_override or payload["title"], "body": payload["body"],
                                    "head": {"repo": repo, "ref": branch, "sha": self.head},
                                    "base": {"repo": repo, "ref": "main", "sha": self.base}}
                if self.lose_response:
                    raise NetworkUnavailable("Fixture lost the draft response")
            else:
                raise AssertionError(path)
        elif method == "GET" and path == "/branches/" + quote(branch, safe=""):
            status = 200 if self.exists else 404
            record = {"name": branch, "commit": {"sha": self.head}} if self.exists else {}
        elif method == "GET" and path == "/git/commits/" + self.pins["commit"]:
            record = {"sha": self.pins["commit"], "tree": {"sha": "4" * 40}}
        elif method == "GET" and path == "/git/commits/" + self.head:
            record = self.commit
        elif method == "GET" and path.startswith("/pulls?"):
            assert "state=open" in path and "head=" + quote(self.repository.split("/")[0] + ":" + branch, safe="") in path
            record = [self.pr] if self.pr and self.pr["state"] == "open" else []
        elif path == "/pulls/18" and method in {"GET", "PATCH"}:
            assert self.pr and self.pr["number"] == 18
            if method == "PATCH":
                assert json.loads(body) == {"state": "closed"}
                self.writes.append((path, {"state": "closed"}))
                self.pr["state"] = "closed"
            record = self.pr
        else:
            raise AssertionError(path)
        return HTTPResponse(status, {"content-type": "application/json"}, json.dumps(record).encode(), url)


class IntegrationAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.fixture = Fixture()
        await self.start_app()
        self.addAsyncCleanup(self.stop_app)
        for project in ("one", "two"):
            self.assertEqual((await self.call("POST", "/api/projects", {"id": project, "title": project})).status_code, 201)
        self.scope = "/api/projects/one/integrations"

    async def start_app(self):
        self.app = create_app({**self.keys, "DATA_DIR": self.tmp.name}, integration_transport=self.fixture,
                              integration_providers={"review-fixture": ReviewedAdapter})
        self.context = self.app.router.lifespan_context(self.app)
        await self.context.__aenter__()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://relay.test")

    async def stop_app(self):
        await self.client.aclose()
        await self.context.__aexit__(None, None, None)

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

    async def github(self, *, write=True):
        self.fixture = GitHubFixture()
        self.app.state.integrations.transport = self.fixture
        await self.setup_profile("github", {"repository": "owner/example", "write": write}, token=TOKEN)
        return {"integration": "provider", "capability": "pull.create_pinned",
                "arguments": {"branch": "feature", "title": "Synthetic draft", "body": "Change summary",
                              "head_sha": self.fixture.head, "base_sha": self.fixture.base}}

    async def pending_action(self, envelope):
        response = await self.call("POST", self.scope + "/actions", envelope)
        self.assertEqual(response.status_code, 202, response.json())
        return response.json()

    async def approve(self, action):
        decision = {"approve": True}
        if action["capability"] == "pull.create_pinned":
            decision["acknowledge_branch_race"] = True
        reply = await self.call("POST", self.decision(action), decision, role="ADMIN")
        self.assertEqual(reply.status_code, 200, reply.json())
        return reply.json()

    async def test_exact_branch_and_issue_and_denied_write_profile(self):
        draft = await self.github(write=False)
        self.assertEqual((await self.call("POST", self.scope + "/actions", draft)).status_code, 403)
        branch = await self.pending_action({**draft, "capability": "branch.inspect", "arguments": {"name": "relay/feature"}})
        self.assertEqual(branch["destinations"], ["GET " + self.fixture.endpoint + "/branches/relay%2Ffeature"])
        self.assertEqual((await self.approve(branch))["result"], {"name": "relay/feature", "sha": self.fixture.head})
        issue = {**draft, "capability": "issue.inspect", "arguments": {"number": 7}}
        found = await self.approve(await self.pending_action(issue))
        self.assertEqual(found["result"], {**self.fixture.issue, "url": "https://github.com/owner/example/issues/7"})
        self.fixture.issue["number"] = 8
        self.assertEqual((await self.approve(await self.pending_action(issue)))["error"]["code"], "invalid_response")
        self.fixture.issue.update(number=7, pull_request={})
        self.assertEqual((await self.approve(await self.pending_action(issue)))["status"], "failed")
        self.assertFalse(self.fixture.writes)

    async def delivery(self):
        self.fixture = DeliveryFixture()
        service = self.app.state.integrations
        service.transport = service.broker = self.fixture
        await self.setup_profile("github", {"repository": "owner/example", "write": True,
                                           "checkout_source": self.fixture.source}, token=TOKEN)
        return {"integration": "provider", "branch": "feature", **self.fixture.pins}

    async def test_publish_verified_change_and_prepare_exact_draft(self):
        args = await self.delivery()
        prepare = self.scope + "/prepare-delivery"
        self.assertEqual((await self.call("POST", prepare, args, role="VIEWER")).status_code, 403)
        self.assertEqual((await self.call("POST", prepare, {**args, "files": []})).status_code, 422)
        pending = (await self.call("POST", prepare, args)).json()
        self.assertNotIn("value = 17", json.dumps(pending))
        forged = {"integration": "provider", "capability": "delivery.publish", "arguments": pending["arguments"]}
        self.assertEqual((await self.call("POST", self.scope + "/actions", forged)).status_code, 403)
        self.assertEqual(self.fixture.calls, [])
        self.assertEqual((await self.call("POST", self.decision(pending), {"approve": True})).status_code, 403)
        done = await self.approve(pending)
        self.assertEqual((done["status"], done["result"]["tree"]), ("completed", self.fixture.tree))
        self.assertEqual([path for path, _ in self.fixture.writes], ["/git/trees", "/git/commits", "/git/refs"])
        self.assertEqual((await self.call("POST", prepare, args)).json()["id"], pending["id"])
        request = {"integration": "provider", "receipt": done["id"], "title": "Invoice fix", "body": "Checked change"}
        draft = (await self.call("POST", self.scope + "/prepare-delivery-draft", request)).json()
        self.assertEqual(draft["arguments"]["head_sha"], done["result"]["head_sha"])
        result = await self.approve(draft)
        self.assertEqual((result["status"], result["result"]["id"]), ("completed", 18))
        self.assertEqual((await self.call("POST", self.decision(draft), {"approve": True}, role="ADMIN")).status_code, 409)

    async def test_delivery_rejects_stale_source_base_existing_branch_and_wrong_tree(self):
        args = await self.delivery()
        prepare = self.scope + "/prepare-delivery"
        self.fixture.source = "unrelated"
        self.assertEqual((await self.call("POST", prepare, args)).status_code, 403)
        self.fixture.source = "invoice"
        pending = (await self.call("POST", prepare, args)).json()
        self.fixture.exported_files[0]["content"] += "unreviewed"
        changed = await self.approve(pending)
        self.assertEqual((changed["status"], changed["error"]["dispatch"]), ("failed", "not_sent"))
        self.assertFalse(self.fixture.calls)
        self.fixture.exported_files = [dict(item) for item in self.fixture.files]
        self.fixture.base = "e" * 40
        for already_exists in (False, True):
            self.fixture.exists = already_exists
            stale = await self.approve((await self.call("POST", prepare, args)).json())
            self.assertEqual((stale["status"], stale["error"]["dispatch"]), ("failed", "not_sent"))
            self.fixture.base = args["commit"]
        self.assertEqual(self.fixture.writes, [])
        self.fixture.exists = False
        self.fixture.remote_tree = "8" * 40
        wrong = await self.approve((await self.call("POST", prepare, args)).json())
        self.assertEqual((wrong["status"], wrong["error"]["code"]), ("uncertain", "unconfirmed_write"))
        self.assertEqual([path for path, _ in self.fixture.writes], ["/git/trees"])

    async def test_delivery_bounds_paths_credentials_and_no_unverified_draft_provenance(self):
        args = await self.delivery()
        prepare = self.scope + "/prepare-delivery"
        original = dict(self.fixture.exported_files[0])
        for files in ([], [original, original], [{**original, "path": ".github/workflows/run.yml"}],
                      [{**original, "path": ".env"}], [{**original, "content": "x" * 24001}],
                      [{**original, "content": "\x01" * 24000}], [{**original, "content": TOKEN}],
                      [{**original, "content": "-----BEGIN " + "PRIVATE KEY-----"}],
                      [{**original, "mode": "120000"}], [{**original, "content": None}]):
            self.fixture.exported_files = files
            result = await self.call("POST", prepare, args)
            self.assertGreaterEqual(result.status_code, 400, result.text)
            self.assertLess(result.status_code, 500, result.text)
        self.assertEqual(self.fixture.calls, [])
        self.fixture.exported_files = [original]
        pending = (await self.call("POST", prepare, args)).json()
        forged = {"integration": "provider", "capability": "pull.create_pinned",
                  "arguments": {"title": "Review", "body": "", "branch": "feature", "head_sha": self.fixture.head,
                                "base_sha": self.fixture.base, "delivery_receipt": pending["id"]}}
        self.assertEqual((await self.call("POST", self.scope + "/actions", forged)).status_code, 403)
        linked = {"integration": "provider", "receipt": pending["id"], "title": "Review", "body": ""}
        self.assertEqual((await self.call("POST", self.scope + "/prepare-delivery-draft", linked)).status_code, 409)
        await self.call("PUT", self.scope + "/provider/credential", {"secret": "another-token"}, role="ADMIN")
        attempt = await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")
        self.assertEqual(attempt.status_code, 409)
        records = (await self.call("GET", self.scope)).json()["approvals"]
        self.assertEqual(next(item for item in records if item["id"] == pending["id"])["status"], "invalidated")
        self.assertFalse(self.fixture.calls)

    async def test_attended_delivery_qualifier_resume_and_safe_cleanup(self):
        from scripts import accept_github_delivery as gate
        from scripts import accept_github_delivery_remote as remote
        from execution.client import BrokerClient

        fixture = DeliveryFixture()
        fixture.repository, fixture.endpoint = remote.REPO, remote.API
        fixture.suffix = "accept-" + "1" * 24
        arguments = SimpleNamespace(action="prepare", check_remote=False, confirm=None, state=self.directory / "qualification",
                                    broker_socket=str(self.directory / "fixture.sock"), project="one", source="invoice", **fixture.pins)
        async def broker_call(_broker, project, operation, args=None):
            return await fixture.call(project, operation, args)
        def delete_lease(job, token):
            self.assertEqual((remote.branch_name(job), job["head_sha"], token), ("relay/" + fixture.suffix, fixture.head, TOKEN))
            fixture.exists = False
            fixture.writes.append(("leased_delete", job["head_sha"]))
        def app_with_transport(env):
            return create_app(env, integration_transport=fixture)
        with closing(socket.socket(socket.AF_UNIX)) as listener, patch.dict(os.environ, {gate.CREDENTIAL: TOKEN}), \
                patch.object(BrokerClient, "call", broker_call), patch.object(gate, "create_app", app_with_transport), \
                patch.object(gate, "Remote", lambda t: remote.Remote(t, fixture)), patch.object(remote, "delete_with_lease", delete_lease):
            listener.bind(arguments.broker_socket)
            with patch("scripts.accept_github_delivery.secrets.token_hex", return_value="1" * 24):
                prepared = await gate.run(arguments)
            self.assertEqual((prepared["status"], prepared["stage"], fixture.writes), ("READY", "prepared", []))
            arguments.action = "publish"
            with self.assertRaisesRegex(IntegrationError, "exact_dispatch_confirmation_required"):
                await gate.run(arguments)
            arguments.confirm = prepared["confirmation"]
            fixture.lose_ref = True
            lost = await gate.run(arguments)
            self.assertEqual((lost["stage"], lost["receipt_status"]), ("publish_submitted", "uncertain"))
            arguments.action, arguments.confirm = "reconcile", None
            branch = await gate.run(arguments)
            self.assertEqual(branch["head_sha"], fixture.head)
            arguments.action, arguments.confirm, fixture.lose_response = "draft", branch["confirmation"], True
            self.assertEqual((await gate.run(arguments))["receipt_status"], "uncertain")
            arguments.action, arguments.confirm = "reconcile", None
            draft = await gate.run(arguments)
            self.assertEqual(draft["draft"]["id"], 18)
            arguments.action, arguments.confirm = "cleanup", draft["confirmation"]
            fixture.pr["user"]["id"] = 11
            with self.assertRaisesRegex(IntegrationError, "draft_identity_changed"):
                await gate.run(arguments)
            fixture.pr["user"]["id"] = 10
            fixture.head = "d" * 40
            with self.assertRaisesRegex(IntegrationError, "temporary_branch_moved"):
                await gate.run(arguments)
            fixture.head = branch["head_sha"]
            clean = await gate.run(arguments)
            self.assertEqual(clean["stage"], "cleaned")
            self.assertFalse(fixture.exists)
            self.assertEqual([p for p, _ in fixture.writes], ["/git/trees", "/git/commits", "/git/refs", "/pulls",
                                                               "/pulls/18", "leased_delete"])
            self.assertFalse(any(TOKEN.encode() in f.read_bytes() for f in arguments.state.rglob("*") if f.is_file()))

    async def test_delivery_draft_response_must_match_exact_approved_text(self):
        args = await self.delivery()
        branch = await self.approve((await self.call("POST", self.scope + "/prepare-delivery", args)).json())
        draft = (await self.call("POST", self.scope + "/prepare-delivery-draft", {
            "integration": "provider", "receipt": branch["id"], "title": "Approved title", "body": "Approved body"})).json()
        self.fixture.draft_title_override = "Different title"
        result = await self.approve(draft)
        self.assertEqual((result["status"], result["error"]["code"]), ("uncertain", "unconfirmed_write"))

    def test_git_cleanup_uses_exact_sha_lease_against_moved_ref(self):
        from scripts import accept_github_delivery_remote as remote

        bare = self.directory / "fixture.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
        env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "HOME": self.tmp.name,
               "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
               "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        def git(*args, data=b""):
            return subprocess.check_output(["git", "--git-dir", str(bare), *args], input=data, env=env).decode().strip()
        tree = git("mktree")
        old, new = (git("commit-tree", tree, data=label) for label in (b"old", b"new"))
        job = {"branch": "accept-" + "1" * 24, "head_sha": old}
        ref = "refs/heads/" + remote.branch_name(job)
        git("update-ref", ref, new)
        git("update-ref", "refs/heads/main", new)
        git("update-ref", "refs/heads/codex/relay-run-inspector", new)
        real_run = subprocess.run
        def redirect_test_push(argv, **kw):
            if "push" in argv:
                self.assertEqual(argv[-3:], ["--force-with-lease=" + ref + ":" + old,
                                              "https://github.com/" + remote.REPO + ".git", ":" + ref])
                argv = [*argv[:-2], str(bare), argv[-1]]
                kw["env"] = {**kw["env"], "GIT_ALLOW_PROTOCOL": "file"}
            return real_run(argv, **kw)
        with patch.object(remote.subprocess, "run", side_effect=redirect_test_push):
            with self.assertRaisesRegex(IntegrationError, "leased_deletion_unconfirmed"):
                remote.delete_with_lease(job, TOKEN)
            git("update-ref", ref, old, new)
            remote.delete_with_lease(job, TOKEN)
        self.assertEqual(git("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads").splitlines(),
                         ["refs/heads/codex/relay-run-inspector " + new, "refs/heads/main " + new])

    async def test_lost_ref_and_draft_responses_reconcile_by_reads_across_restart(self):
        args = await self.delivery()
        self.fixture.lose_ref = True
        pending = (await self.call("POST", self.scope + "/prepare-delivery", args)).json()
        lost = await self.approve(pending)
        self.assertEqual((lost["status"], lost["error"]["dispatch"]), ("uncertain", "unknown"))
        await self.stop_app()
        await self.start_app()
        self.app.state.integrations.broker = self.fixture

        async def reconcile(original):
            record = {"integration": "provider", "receipt": original["id"]}
            action = (await self.call("POST", self.scope + "/reconcile-delivery", record)).json()
            before = len(self.fixture.writes)
            observed = await self.approve(action)
            self.assertEqual(len(self.fixture.writes), before)
            return observed

        branch = await reconcile(lost)
        self.assertEqual(branch["result"], {"base_sha": self.fixture.base, "head_sha": self.fixture.head,
                                           "tree": self.fixture.tree, "branch": "feature"})
        draft = (await self.call("POST", self.scope + "/prepare-delivery-draft",
                                 {"integration": "provider", "receipt": branch["id"], "title": "Invoice fix", "body": "Tested"})).json()
        self.fixture.lose_response = True
        lost_pr = await self.approve(draft)
        self.assertEqual(lost_pr["status"], "uncertain")
        self.assertEqual((await reconcile(lost_pr))["result"]["id"], 18)
        self.fixture.pr["head"]["sha"] = "f" * 40
        self.assertEqual((await reconcile(lost_pr))["status"], "failed")
        self.assertEqual([p for p, _ in self.fixture.writes], ["/git/trees", "/git/commits", "/git/refs", "/pulls"])

    async def test_draft_pins_concurrent_replay_and_changed_key_scope(self):
        draft = await self.github()
        keyed = {**draft, "idempotency_key": "plan_12"}
        pending, replay = await asyncio.gather(self.pending_action(keyed), self.pending_action(draft))
        self.assertEqual(pending["id"], replay["id"])
        self.assertEqual(pending["destinations"], ["GET " + self.fixture.endpoint + "/branches/relay%2Ffeature",
                         "GET " + self.fixture.endpoint + "/branches/main", "POST " + self.fixture.endpoint + "/pulls"])
        self.assertFalse(self.fixture.calls)
        different = {**keyed, "arguments": {**draft["arguments"], "body": "Changed message"}}
        self.assertEqual((await self.call("POST", self.scope + "/actions", different)).status_code, 409)
        unacknowledged = await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")
        self.assertEqual(unacknowledged.status_code, 403)
        self.assertIn("different commits", pending["dispatch_notice"])
        self.assertFalse(self.fixture.calls)
        consent = {"approve": True, "acknowledge_branch_race": True}
        results = await asyncio.gather(*(self.call("POST", self.decision(pending), consent, role="ADMIN") for _ in range(2)))
        self.assertEqual(sorted(response.status_code for response in results), [200, 409])
        done = next(response.json() for response in results if response.status_code == 200)
        self.assertEqual(done["result"], {"id": 18, "url": "https://github.com/owner/example/pull/18",
                                         "head_sha": self.fixture.head, "base_sha": self.fixture.base})
        self.assertEqual(self.fixture.writes, [{"head": "relay/feature", "base": "main", "draft": True,
                  "title": "Synthetic draft", "body": "Change summary", "maintainer_can_modify": False}])
        await self.stop_app()
        await self.start_app()
        for request in (keyed, draft):
            self.assertEqual((await self.pending_action(request))["id"], done["id"])
        repeat = await self.pending_action({**draft, "idempotency_key": "deliberate_repeat"})
        self.assertNotEqual(repeat["id"], done["id"])
        self.assertEqual(repeat["status"], "pending")
        self.assertEqual(len(self.fixture.calls), 3)

    async def test_uncertain_remote_write_survives_restart_and_new_request_key(self):
        draft = await self.github()
        self.fixture.lose_response = True
        pending = await self.pending_action(draft)
        receipt = await self.approve(pending)
        self.assertEqual((receipt["status"], receipt["error"]["dispatch"]), ("uncertain", "unknown"))
        self.assertEqual(len(self.fixture.writes), 1)
        await self.stop_app()
        await self.start_app()
        for request in (draft, {**draft, "idempotency_key": "retry_after_disconnect"}):
            self.assertEqual((await self.pending_action(request))["id"], receipt["id"])
        revised = {"branch": "feature", "body": "Second message", "title": "Another title"}
        other = {**draft, "capability": "pull.create", "arguments": revised, "idempotency_key": "changed"}
        self.assertEqual((await self.call("POST", self.scope + "/actions", other)).status_code, 409)
        self.assertEqual((await self.call("POST", self.decision(pending), {"approve": True}, role="ADMIN")).status_code, 409)
        self.assertEqual(len(self.fixture.writes), 1)

    async def test_branch_change_refuses_before_send_and_checks_observed_draft_after_send(self):
        draft = await self.github()
        self.fixture.head = "c" * 40
        stale = await self.approve(await self.pending_action(draft))
        self.assertEqual((stale["status"], stale["error"]["dispatch"], stale["error"]["code"]), ("failed", "not_sent", "conflict"))
        self.assertEqual(len(self.fixture.writes), 0)
        self.fixture.head = draft["arguments"]["head_sha"]
        self.fixture.post_head = "d" * 40
        changed = await self.approve(await self.pending_action(draft))
        self.assertEqual((changed["status"], changed["error"]["code"]), ("uncertain", "unconfirmed_write"))
        self.assertEqual((await self.pending_action(draft))["id"], changed["id"])
        self.assertEqual(len(self.fixture.writes), 1)

    async def test_restart_after_durable_write_claim_does_not_rearm_it(self):
        draft = await self.github()
        pending = await self.pending_action(draft)
        # Simulate loss of the process between the committed claim and its completion receipt.
        self.app.state.integrations.state.claim("one", pending["id"], True, "admin", acknowledge_branch_race=True)
        await self.stop_app()
        await self.start_app()
        old = await self.pending_action({**draft, "idempotency_key": "resume"})
        self.assertEqual((old["id"], old["status"], old["error"]["dispatch"]), (pending["id"], "interrupted", "unknown"))
        self.assertEqual((await self.call("POST", self.decision(old), {"approve": True}, role="ADMIN")).status_code, 409)
        self.assertFalse(self.fixture.calls)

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
