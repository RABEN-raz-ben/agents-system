import json
import secrets
import tempfile
import unittest
from pathlib import Path

import httpx

from relay_cluster.peer import Peer, PeerError, peer_config
from relay_cluster.shared import content_digest


PIN = "a" * 32
OTHER = "b" * 32
ORIGIN = "https://shared.example.test"
GRANT = {"cluster_id": PIN, "member_id": "alice", "worker_id": "alpha",
         "projects": ["allow"], "permissions": ["read", "share", "submit"]}
NOTE = {"kind": "observation", "verification": "unverified", "title": "Selected observation",
        "body": "Approved for transfer by the local user.", "scope": "Project",
        "provenance": {"source": "operator", "source_id": "test", "digest": "1" * 64,
                       "revision": None, "observed_at": "2026-12-03T00:00:00+00:00"}}


class PeerTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.pin = PIN
        self.exchange = []
        self.members = []
        self.posts = []
        self.lose = False
        self.invite = secrets.token_urlsafe(32)
        self.offline = False

    def _transport(self, request):
        path = request.url.path
        if path == "/api/cluster/join/state":
            return httpx.Response(200, json={"cluster_id": self.pin, "name": "Relay", "protocol": 1})
        if path.endswith("/exchange"):
            self.assertNotIn("Authorization", request.headers)
            body = json.loads(request.content)
            self.exchange.append(body)
            self.assertEqual(body["cluster_id"], PIN)
            self.assertEqual(body["code"], self.invite)
            self.assertNotEqual(body["member_token"], body["worker_token"])
            if self.lose and len(self.exchange) == 1:
                raise httpx.ReadTimeout("Discard this private error")
            return httpx.Response(200, json=GRANT)
        self.assertEqual(request.headers["X-Relay-Cluster-ID"], PIN)
        self.assertEqual(request.headers["X-Relay-Member"], GRANT["member_id"])
        self.members.append(request.headers["Authorization"])
        if path == "/api/cluster/member/state":
            return httpx.Response(503) if self.offline else httpx.Response(200, json=GRANT)
        if path.endswith("/knowledge/note"):
            self.posts.append(json.loads(request.content))
            return httpx.Response(201, json={"id": "note", "digest": content_digest(self.posts[-1]["record"])})
        raise AssertionError(path)

    def peer(self, transport=None):
        peer = Peer(self.home, (ORIGIN, PIN, False), {}, transport or httpx.MockTransport(self._transport))
        self.addCleanup(peer.close)
        return peer

    def test_verified_join_retries_lost_receipt_with_same_hashes(self):
        self.lose = True
        peer = self.peer()
        with self.assertRaisesRegex(PeerError, "coordinator_unavailable"):
            peer.join(self.invite)
        self.assertEqual(peer.state()["status"], "pending")
        self.assertNotIn(self.invite, peer.path.read_text())
        second = self.peer()
        joined = second.join(self.invite)
        self.assertEqual(joined["status"], "connected")
        self.assertEqual(len(self.exchange), 2)
        self.assertEqual(self.exchange[0], self.exchange[1])
        self.assertEqual(self.members[-1], "Bearer " + self.exchange[0]["member_token"])
        for key in ("member_token", "worker_token"):
            self.assertNotIn(self.exchange[0][key], json.dumps(joined))
            self.assertNotIn(self.exchange[0][key], second.path.read_text())
        self.assertEqual(second.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((second.path.parent / "credentials").stat().st_mode & 0o777, 0o700)

    def test_other_cluster_cannot_receive_invitation_or_pending_records(self):
        peer = self.peer()
        self.pin = OTHER
        with self.assertRaisesRegex(PeerError, "coordinator_identity_mismatch"):
            peer.join(self.invite)
        self.assertEqual(self.exchange, [])
        self.pin = PIN
        peer.join(self.invite)
        self.offline = True
        first = peer.stage("allow", "knowledge", "note", NOTE, 0)
        self.assertEqual(peer.stage("allow", "knowledge", "note", NOTE, 0), first)
        self.assertEqual(peer.state()["pending"], 1)
        with self.assertRaisesRegex(PeerError, "shared_access_denied"):
            peer.stage("outside", "knowledge", "note", NOTE, 0)
        self.pin = OTHER
        with self.assertRaisesRegex(PeerError, "coordinator_identity_mismatch"):
            peer.sync()
        self.assertEqual(self.posts, [])
        self.pin = PIN
        self.offline = False
        self.assertEqual(peer.sync()["acknowledged"], 1)
        self.assertEqual(peer.sync()["acknowledged"], 0)
        self.assertEqual(len(self.posts), 1)

    def test_join_never_follows_redirects_or_sends_code_to_a_new_origin(self):
        seen = []

        def redirect(request):
            seen.append(request.url)
            return httpx.Response(307, headers={"Location": "https://other.example.test/wrong"})

        with self.assertRaisesRegex(PeerError, "coordinator_unavailable"):
            self.peer(httpx.MockTransport(redirect)).join(self.invite)
        self.assertEqual([str(url) for url in seen], [ORIGIN + "/api/cluster/join/state"])

    def test_companion_rejects_database_credentials_or_incomplete_pin(self):
        with self.assertRaises(ValueError):
            peer_config({"RELAY_SHARED_URL": ORIGIN})
        with self.assertRaises(ValueError):
            peer_config({"RELAY_SHARED_URL": ORIGIN, "RELAY_SHARED_CLUSTER_ID": PIN, "DATABASE_URL": "wrong-role"})
        with self.assertRaises(ValueError):
            peer_config({"RELAY_SHARED_URL": "http://shared.example.test", "RELAY_SHARED_CLUSTER_ID": PIN})
