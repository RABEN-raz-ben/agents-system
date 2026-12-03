"""Independent browser identities against disposable PostgreSQL."""

import secrets
import unittest

from fastapi.testclient import TestClient

from relay_cluster.control_identity import ControlIdentity, MUTATIONS_PER_MINUTE, WEB_TOKEN
from relay_cluster.db import ClusterError, Database
from relay_cluster.membership import Membership
from relay_cluster.queue import Queue
from relay_cluster.shared import SharedConflict, SharedStore
from relay_cluster.transfer import project_dynamic_receipt
from tests.test_cluster_postgres import DSN, ENV
from tests.test_cluster_shared import knowledge, specimen


@unittest.skipUnless(DSN, "requires disposable loopback PostgreSQL")
class ControlIdentityPostgresTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(DSN, ENV)
        self.addCleanup(self.db.close)
        self.db.migrate()
        suffix = secrets.token_hex(5)
        self.name = "ben-" + suffix
        self.first = "home-" + suffix
        self.second = "private-" + suffix
        self.queue = Queue(self.db)
        for project in (self.first, self.second):
            self.queue.register_project(project)
        self.users = ControlIdentity(self.db)
        self.members = Membership(self.db)
        self.cluster = self.members.identity()["cluster_id"]

    def test_hosted_ingress_separates_browser_admin_and_worker_routes(self):
        from backend.control_plane import create_control_plane

        admin_key = secrets.token_urlsafe(32)
        env = {**ENV, "DATABASE_URL": DSN, "RELAY_CONTROL_ADMIN_TOKEN": admin_key}
        with TestClient(create_control_plane(env), base_url="https://relay.test") as browser:
            admin = {"Authorization": "Bearer " + admin_key}
            create = browser.post("/api/cluster/users", headers=admin, json={"user_id": self.name, "projects": [self.first]})
            self.assertEqual(create.status_code, 201)
            self.assertIn("no-store", create.headers["Cache-Control"])
            token = create.json()["token"]
            bearer = {"Authorization": "Bearer " + token}
            session = browser.get("/api/session", headers=bearer)
            self.assertEqual(session.status_code, 200)
            self.assertEqual(session.json()["role"], "member")
            self.assertEqual(session.json()["actor"], self.name)
            self.assertEqual(browser.get("/api/cluster/member/state", headers=bearer).json()["projects"], [self.first])
            for path in ("/api/cluster/users", "/api/projects", "/api/ready"):
                self.assertEqual(browser.get(path, headers=bearer).status_code, 401)
            self.assertEqual(browser.post("/api/cluster/worker/claim", headers={
                **bearer, "x-relay-worker": self.name, "x-relay-cluster-id": self.cluster,
            }).status_code, 401)
            self.assertEqual(browser.get(f"/api/cluster/member/projects/{self.second}/tasks", headers=bearer).status_code, 403)
            self.assertEqual(browser.get("/api/session", headers=list(bearer.items()) * 2).status_code, 401)
            self.assertEqual(browser.get("http://relay.test/api/session", headers=bearer).status_code, 403)

            task_url = f"/api/cluster/member/projects/{self.first}/tasks"
            task = {"request_key": "hosted", "kind": "prompt", "payload": {"prompt": "Synthetic question"}}
            self.assertEqual(browser.post(task_url, headers=bearer, json=task).status_code, 403)
            grants = browser.patch(f"/api/cluster/users/{self.name}/grants", headers=admin, json={
                "projects": [self.first], "permissions": ["submit"],
            })
            self.assertEqual(grants.status_code, 200)
            self.assertNotIn(token, grants.text)
            self.assertEqual(browser.post(task_url, headers={**bearer, "Origin": "https://elsewhere.test"}, json=task).status_code, 403)
            self.assertEqual(browser.post(task_url, headers=bearer, json=task).status_code, 202)

            # A request from a new Coordinator instance still sees the central bucket.
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE control_request_limits SET requests=%s,minute=date_trunc('minute',clock_timestamp())+interval '1 minute' WHERE actor=%s",
                    (MUTATIONS_PER_MINUTE, "web:" + self.name),
                )
            with TestClient(create_control_plane(env), base_url="https://relay.test") as replacement:
                self.assertEqual(replacement.post(task_url, headers=bearer, json=task).status_code, 429)
                self.assertEqual(replacement.get(task_url, headers=bearer).status_code, 200)

            retired = browser.post(f"/api/cluster/users/{self.name}/revoke", headers=admin)
            self.assertEqual(retired.status_code, 200)
            self.assertNotIn(token, browser.get("/api/cluster/users", headers=admin).text)
            self.assertEqual(browser.get("/api/session", headers=bearer).status_code, 401)
            self.assertEqual(browser.get(task_url, headers=bearer).status_code, 401)

    def test_project_grants_rotation_revocation_and_sanitized_audit(self):
        user = self.users.issue(self.name, [self.first], [])
        token = user["token"]
        self.assertRegex(token, "^" + WEB_TOKEN + "$")
        self.assertEqual(self.users.authenticate(token), {
            "user_id": self.name, "member_id": self.name, "worker_id": None, "cluster_id": self.cluster,
            "projects": [self.first], "permissions": ["read"],
        })
        listed = next(record for record in self.users.users() if record["id"] == self.name)
        self.assertNotIn("token", listed)
        self.assertNotIn("credential_hash", listed)
        self.assertTrue(listed["credential_ready"])
        for project, permission in ((self.second, "read"), (self.first, "submit")):
            with self.assertRaisesRegex(ClusterError, "unauthorized"):
                with self.users.access(token, project=project, permission=permission):
                    self.fail("Read-only browser credentials exceeded their project grant")
        self.users.configure(self.name, [self.second], ["submit"])
        rotated = self.users.rotate(self.name)
        with self.assertRaisesRegex(ClusterError, "invalid_credential"):
            self.users.authenticate(token)
        token = rotated["token"]
        another_db = Database(DSN, ENV)
        self.addCleanup(another_db.close)
        another_instance = ControlIdentity(another_db)
        with another_instance.access(token, project=self.second, permission="submit") as (_, principal):
            self.assertEqual(principal["projects"], [self.second])
        self.assertEqual(self.users.revoke(self.name), {"id": self.name, "revoked": True})
        self.assertEqual(self.users.revoke(self.name), {"id": self.name, "revoked": True})
        with self.assertRaisesRegex(ClusterError, "invalid_credential"):
            another_instance.authenticate(token)
        with self.assertRaisesRegex(ClusterError, "not_found"):
            self.users.rotate(self.name)
        with self.db.transaction() as conn:
            actions = [row["action"] for row in conn.execute(
                "SELECT action FROM audit WHERE control_user_id=%s ORDER BY id", (self.name,)
            )]
        self.assertEqual(actions, ["control_user_issued", "control_user_grants_changed", "control_user_rotated", "control_user_revoked"])

    def test_browser_and_worker_installation_with_same_name_cannot_impersonate_each_other(self):
        user_key = self.users.issue(self.name, [self.first], ["submit", "share"])["token"]
        worker = "worker-" + self.name
        invite = self.members.issue(self.name, worker, [self.first], ["submit", "share"], ["evaluation"])
        member_key, worker_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.members.exchange(invite["code"], self.cluster, member_key, worker_key)
        self.assertFalse(self.queue.authenticate(worker, user_key))
        for credential in (member_key, worker_key):
            with self.assertRaisesRegex(ClusterError, "invalid_credential"):
                self.users.authenticate(credential)

        task = {"request_key": "paired", "kind": "evaluation",
                "payload": {"profile": "quick", "family_ids": [1], "seed": "shared"}}
        receipt = project_dynamic_receipt(specimen(run=secrets.token_hex(16)))
        with self.users.access(user_key, project=self.first, permission="submit") as (db, _):
            first = self.members.enqueue(db, self.name, self.first, browser=True, **task)
            again = self.members.enqueue(db, self.name, self.first, browser=True, **task)
            self.assertEqual(first["id"], again["id"])
        with self.users.access(user_key, project=self.first, permission="share") as (db, _):
            self.members.share_knowledge(db, self.name, self.first, "shared", knowledge(), 0, browser=True)
            self.members.submit_evaluation(db.connection, self.name, self.first, receipt, browser=True)
            self.assertEqual(SharedStore(db).evaluations(self.first), [])
        with self.members.access(self.name, member_key, self.cluster, project=self.first, permission="submit") as (db, _):
            second = self.members.enqueue(db, self.name, self.first, **task)
            self.assertNotEqual(first["id"], second["id"])
            self.assertFalse(self.members.task(db, self.first, self.name, first["id"])["owned"])
            with self.assertRaisesRegex(ClusterError, "unauthorized"):
                self.members.cancel(db, self.name, self.first, first["id"])
        with self.members.access(self.name, member_key, self.cluster, project=self.first, permission="share") as (db, _):
            with self.assertRaisesRegex(ClusterError, "unauthorized"):
                self.members.share_knowledge(db, self.name, self.first, "shared", knowledge(), 1)
            with self.assertRaises(SharedConflict):
                self.members.submit_evaluation(db.connection, self.name, self.first, receipt)
        with self.users.access(user_key, project=self.first, permission="submit") as (db, _):
            owned = {record["id"]: record["owned"] for record in self.members.tasks(db.connection, self.first, self.name, browser=True)}
            self.assertEqual(owned, {first["id"]: True, second["id"]: False})
            with self.assertRaisesRegex(ClusterError, "unauthorized"):
                self.members.cancel(db, self.name, self.first, second["id"], browser=True)
            cancelled = self.members.cancel(db, self.name, self.first, first["id"], browser=True)
            self.assertEqual(cancelled["status"], "cancelled")
