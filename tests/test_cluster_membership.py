"""PostgreSQL authorization, credential retry and revocation acceptance for joined peers."""

from concurrent.futures import ThreadPoolExecutor
import secrets
from threading import Barrier
import unittest

from relay_cluster.db import ClusterError, Database
from relay_cluster.membership import Membership
from relay_cluster.queue import Queue
from relay_cluster.shared import SharedConflict, SharedStore
from relay_cluster.transfer import project_dynamic_receipt
from tests.test_cluster_postgres import DSN, ENV
from tests.test_cluster_shared import knowledge, specimen


@unittest.skipUnless(DSN, "requires disposable loopback PostgreSQL")
class MembershipPostgresTests(unittest.TestCase):
    def setUp(self):
        self.database = Database(DSN, ENV)
        self.addCleanup(self.database.close)
        self.database.migrate()
        self.queue = Queue(self.database)
        self.authority = Membership(self.database)
        self.suffix = secrets.token_hex(5)
        self.first = "home-" + self.suffix
        self.second = "lab-" + self.suffix
        self.queue.register_project(self.first)
        self.queue.register_project(self.second)
        self.cluster_id = self.authority.identity()["cluster_id"]

    def new(self, name, project, permissions=()):
        member = name + "-" + self.suffix
        worker = name + "-worker-" + self.suffix
        invite = self.authority.issue(member, worker, [project], list(permissions), ["evaluation"])
        return member, worker, invite["code"], secrets.token_urlsafe(32), secrets.token_urlsafe(32)

    def join(self, grant):
        member, worker, code, member_key, worker_key = grant
        return self.authority.exchange(code, self.cluster_id, member_key, worker_key)

    def access(self, grant, project=None, permission="read"):
        return self.authority.access(grant[0], grant[3], self.cluster_id, project=project, permission=permission)

    def test_invitation_redemption_is_atomic_and_same_credentials_can_retry(self):
        grant = self.new("alice", self.first, ("submit",))
        barrier = Barrier(2)

        def exchange(_):
            barrier.wait(5)
            return self.join(grant)

        with ThreadPoolExecutor(max_workers=2) as parallel:
            first, again = list(parallel.map(exchange, range(2)))
        self.assertEqual(first, again)
        self.assertEqual(first, {"cluster_id": self.cluster_id, "member_id": grant[0], "worker_id": grant[1],
                                 "projects": [self.first], "permissions": ["read", "submit"]})
        self.assertTrue(self.queue.authenticate(grant[1], grant[4]))
        self.assertFalse(self.queue.authenticate(grant[1], grant[3]))
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            self.authority.exchange(grant[2], self.cluster_id, secrets.token_urlsafe(32), grant[4])
        with self.assertRaisesRegex(ClusterError, "conflict"):
            self.authority.exchange(grant[2], "f" * 32, grant[3], grant[4])
        with self.database.transaction() as conn:
            row = conn.execute(
                "SELECT credential_hash FROM cluster_members WHERE id=%s", (grant[0],)
            ).fetchone()
            self.assertEqual(len(row["credential_hash"]), 64)
            self.assertFalse(row["credential_hash"] == grant[3])
            conn.execute("UPDATE cluster_invitations SET expires_at=clock_timestamp() WHERE member_id=%s", (grant[0],))
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            self.join(grant)

    def test_project_scope_and_separate_member_credential(self):
        grant = self.new("alice", self.first)
        self.join(grant)
        with self.access(grant, self.first) as (db, principal):
            self.assertEqual(principal["projects"], [self.first])
            self.assertEqual(SharedStore(db).knowledge(self.first), [])
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            with self.access(grant, self.second):
                self.fail("Cross-project authorization accepted")
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            with self.access(grant, self.first, "submit"):
                self.fail("A read-only member could enqueue")
        with self.assertRaisesRegex(ClusterError, "conflict"):
            with self.authority.access(grant[0], grant[3], "f" * 32):
                self.fail("A request addressed to another cluster was accepted")
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            with self.authority.access(grant[0], grant[4], self.cluster_id, project=self.first):
                self.fail("A worker token performed member authorization")

    def test_revocation_invalidates_pair_and_fences_outstanding_lease(self):
        grant = self.new("alice", self.first, ("submit",))
        self.join(grant)
        self.queue.heartbeat(
            grant[1], {"cpu_cores": 4, "ram_mib": 8192, "vram_mib": 0, "os": "Linux", "arch": "arm64"}, [], "a" * 40,
        )
        with self.access(grant, self.first, "submit") as (db, _):
            task = self.authority.enqueue(db, grant[0], self.first, request_key="eval", kind="evaluation",
                                          payload={"profile": "quick", "family_ids": [1], "seed": "paired"})
        lease = self.queue.claim(grant[1])
        self.assertEqual(lease["id"], task["id"])
        self.authority.revoke(grant[0])
        self.assertFalse(self.queue.authenticate(grant[1], grant[4]))
        self.assertIsNone(self.queue.claim(grant[1]))
        with self.assertRaisesRegex(ClusterError, "stale_lease"):
            self.queue.renew(grant[1], lease["id"], lease["lease_token"])
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            with self.access(grant):
                self.fail("Revoked member authenticated")
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            self.join(grant)
        pending = self.new("tim", self.first)
        self.authority.revoke(pending[0])
        with self.assertRaisesRegex(ClusterError, "unauthorized"):
            self.join(pending)

    def test_knowledge_and_evaluations_require_independent_review(self):
        grant = self.new("alice", self.first, ("share",))
        self.join(grant)
        receipt = project_dynamic_receipt(specimen(run=secrets.token_hex(16)))
        with self.access(grant, self.first, "share") as (db, _):
            record = knowledge()
            stored = self.authority.share_knowledge(db, grant[0], self.first, "checkpoint", record, 0)
            self.assertEqual(stored["body"]["verification"], "unverified")
            with self.assertRaisesRegex(ClusterError, "unauthorized"):
                self.authority.share_knowledge(db, grant[0], self.first, "checkpoint", knowledge(receipt), 1)
            pending = self.authority.submit_evaluation(db.connection, grant[0], self.first, receipt)
            repeated = self.authority.submit_evaluation(db.connection, grant[0], self.first, receipt)
            self.assertEqual(pending, repeated)
            self.assertEqual(SharedStore(db).evaluations(self.first), [])
        self.assertEqual(self.authority.pending_evaluations(self.second), [])
        self.assertEqual(self.authority.pending_evaluations(self.first)[0]["digest"], pending["digest"])
        with self.assertRaises(SharedConflict):
            self.authority.publish_evaluation(self.first, pending["id"], "e" * 64)
        published = self.authority.publish_evaluation(self.first, pending["id"], pending["digest"])
        self.assertEqual(published["digest"], pending["digest"])
        self.assertEqual(self.authority.pending_evaluations(self.first), [])
        self.assertEqual(self.authority.publish_evaluation(self.first, pending["id"], pending["digest"])["id"],
                         published["id"])
