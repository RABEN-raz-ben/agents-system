"""Full-workbench acceptance against one disposable coordinator and PostgreSQL."""

from contextlib import ExitStack
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Barrier
from time import monotonic, sleep
import unittest
from urllib.parse import urlsplit, urlunsplit

import httpx

from relay_cluster.db import Database
from tests.test_cluster_process import APP, ROOT, _stop, model_fixture


def listener(stack):
    sock = stack.enter_context(socket.socket())
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    return sock


def portable_env():
    env = {key: os.environ[key] for key in (
        "PATH", "LANG", "LC_ALL", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH",
    ) if key in os.environ}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1"}


def workbench_env(path, key):
    return {
        **portable_env(), "DATA_DIR": str(path), "ADMIN_TOKEN": key,
        "OPERATOR_TOKEN": secrets.token_urlsafe(32), "VIEWER_TOKEN": secrets.token_urlsafe(32),
        "MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1",
    }


def start_workbench(stack, sock, env):
    # Keeping the parent listener lets the central process restart in place
    # without re-pairing either companion or changing its trusted origin.
    diagnostics = stack.enter_context(TemporaryFile(mode="w+t"))
    process = subprocess.Popen(
        [sys.executable, "-c", APP, str(sock.fileno())], cwd=ROOT, env=env,
        pass_fds=(sock.fileno(),), stdout=subprocess.DEVNULL, stderr=diagnostics,
    )
    stack.callback(_stop, process)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    client = stack.enter_context(httpx.Client(
        base_url=url, timeout=5, trust_env=False,
        headers={"Authorization": f"Bearer {env['ADMIN_TOKEN']}"},
    ))
    deadline = monotonic() + 10
    while process.poll() is None and monotonic() < deadline:
        try:
            client.get("/healthz").raise_for_status()
            return url, client, process
        except httpx.HTTPError:
            sleep(.03)
    diagnostics.seek(0)
    detail = diagnostics.read(8192)
    for key in ("DATABASE_URL", "ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN"):
        if env.get(key):
            detail = detail.replace(env[key], "[redacted]")
    raise AssertionError("Disposable Relay instance did not start: " + detail)


def body(response):
    response.raise_for_status()
    return response.json()


def private_note(client, project, marker):
    body(client.post("/api/projects", json={"id": project, "title": "Local project"}))
    return body(client.post(f"/api/projects/{project}/knowledge", json={
        "scope": "private", "owner": "user", "title": "Local-only note", "content": marker, "kind": "note",
    }))


def reviewed_record(content):
    return {
        "kind": "lesson", "verification": "verified",
        "title": "Reviewed synthetic migration lesson", "body": content, "scope": "Synthetic cluster acceptance",
        "provenance": {
            "source": "lab-lesson", "source_id": "c" * 32, "digest": "a" * 64,
            "observed_at": datetime.now(UTC).isoformat(), "revision": "d" * 40,
        },
    }


def pending_record(content):
    return {"kind": "observation", "verification": "unverified", "title": "Local note selected for sharing",
            "body": content, "scope": "Synthetic cluster acceptance",
            "provenance": {
                "source": "operator", "source_id": "manual-review", "digest": "b" * 64,
                "observed_at": datetime.now(UTC).isoformat(), "revision": None,
            }}


@unittest.skipUnless(os.environ.get("RELAY_CLUSTER_TEST_DSN"), "Disposable PostgreSQL test DSN is required")
@unittest.skipIf(sys.platform == "win32", "Inherited loopback listener requires POSIX")
class ClusterJoinProcessTests(unittest.TestCase):
    def test_two_companions_share_one_authority_without_sharing_private_workbench(self):
        from relay_cluster.transfer import project_dynamic_receipt
        from tests.test_cluster_shared import specimen

        dsn = os.environ["RELAY_CLUSTER_TEST_DSN"]
        address = urlsplit(dsn)
        if address.hostname not in {"127.0.0.1", "::1"} or address.path != "/relay_cluster_test":
            self.fail("Process integration requires a disposable numeric-loopback Relay test database")

        suffix = secrets.token_hex(4)
        common, own_a, own_b = ("shared-" + suffix, "only-a-" + suffix, "only-b-" + suffix)
        member_ids = ["member-a-" + suffix, "member-b-" + suffix]
        worker_ids = ["companion-a-" + suffix, "companion-b-" + suffix]
        administrator_keys = [secrets.token_urlsafe(32) for _ in range(3)]
        model_names = ["qwen2.5:7b", "qwen3:14b"]
        model_digests = ["e" * 64, "f" * 64]
        approved_marker = "APPROVED-SAME-PROJECT-CHECKPOINT"
        private_marker = "LOCAL-PROJECT-MUST-NOT-BECOME-SHARED"
        pending_marker = "EXPLICITLY-SHARED-AFTER-RECONNECT"

        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory(prefix="relay-joined-process-")))
            homes = [root / name for name in ("coordinator", "companion-a", "companion-b")]
            for home in homes:
                home.mkdir(mode=0o700)
            database_env = {"RELAY_CLUSTER_LOCAL_DEV": "1"}
            database = Database(dsn, database_env)
            try:
                database.migrate()
            finally:
                database.close()

            central_socket = listener(stack)
            central_env = {**workbench_env(homes[0], administrator_keys[0]), **database_env,
                           "RELAY_CLUSTER_ENABLED": "1", "DATABASE_URL": dsn}
            central_origin, central, coordinator = start_workbench(stack, central_socket, central_env)
            with httpx.Client(base_url=central_origin, timeout=4, trust_env=False) as public:
                identity = body(public.get("/api/cluster/join/state"))
            self.assertRegex(identity["cluster_id"], r"^[a-f0-9]{32}$")
            self.assertEqual(identity["protocol"], 1)
            for project in (common, own_a, own_b):
                body(central.post("/api/projects", json={"id": project, "title": "Explicit shared project"}))
                body(central.put(f"/api/cluster/projects/{project}"))

            base = "/api/cluster-peer"
            rendezvous = Barrier(2)
            fixtures = [
                stack.enter_context(model_fixture(name, digest, rendezvous))
                for name, digest in zip(model_names, model_digests)
            ]
            peers = []
            for index, (fixture_origin, _) in enumerate(fixtures):
                config = {
                    **workbench_env(homes[index + 1], administrator_keys[index + 1]),
                    "RELAY_SHARED_URL": central_origin,
                    "RELAY_SHARED_CLUSTER_ID": identity["cluster_id"],
                    "RELAY_SHARED_WORKER": "1",
                    "RELAY_WORKER_MODEL_URL": fixture_origin,
                    "RELAY_WORKER_MODELS": model_names[index],
                    "RELAY_WORKER_POLL_SECONDS": "1",
                }
                _, client, process = start_workbench(stack, listener(stack), config)
                self.assertEqual(body(client.get(f"{base}/state"))["status"], "unpaired")
                self.assertTrue((homes[index + 1] / "workbench.sqlite3").is_file())
                peers.append((client, process, config["OPERATOR_TOKEN"]))
            (a, _, operator_a), (b, _, _) = peers

            codes = [
                body(central.post("/api/cluster/invitations", json={
                    "member_id": member_ids[index], "worker_id": worker_ids[index],
                    "projects": [common, private], "permissions": permissions, "kinds": ["prompt"],
                    "max_parallel": 1, "max_tokens": 2_000,
                }))["code"]
                for index, (private, permissions) in enumerate([
                    (own_a, ["submit", "share"]), (own_b, ["submit"]),
                ])
            ]
            denied = a.post(f"{base}/join", headers={"Authorization": f"Bearer {operator_a}"}, json={"code": codes[0]})
            self.assertEqual(denied.status_code, 403)
            cross_origin = a.post(f"{base}/join", headers={"Origin": "https://rejected.invalid"}, json={"code": codes[0]})
            self.assertEqual(cross_origin.status_code, 403)
            for index, (peer, _, _) in enumerate(peers):
                joined = body(peer.post(f"{base}/join", json={"code": codes[index]}))
                self.assertNotIn(codes[index], json.dumps(joined))
                state = body(peer.get(f"{base}/state"))
                self.assertEqual(state["status"], "connected")
                self.assertEqual(state["member_id"], member_ids[index])
                self.assertEqual(state["worker_id"], worker_ids[index])
                self.assertEqual(set(state["projects"]), {common, (own_a, own_b)[index]})
                self.assertNotIn("token", state)
                if index == 0:
                    reused = b.post(f"{base}/join", json={"code": codes[0]})
                    self.assertIn(reused.status_code, {401, 403, 409, 410})
                    denied_state = body(b.get(f"{base}/state"))
                    self.assertIn(denied_state["status"], {"unpaired", "pending"})
                    self.assertEqual(denied_state["projects"], [])

            # Each workstation has independent local credentials and data. The
            # central project pool is reachable only through joined routes.
            self.assertEqual(b.get(f"{base}/state", headers={"Authorization": f"Bearer {administrator_keys[1]}"}).status_code,
                             401)
            self.assertIn(a.get("/api/cluster/overview").status_code, {403, 404, 503})
            private_project = "local-" + suffix
            local_note = private_note(a, private_project, private_marker)
            self.assertIn(private_marker, json.dumps(local_note))
            self.assertEqual(b.get(f"/api/projects/{private_project}").status_code, 404)
            self.assertEqual(central.get(f"/api/projects/{private_project}").status_code, 404)

            central_common = f"/api/cluster/projects/{common}"
            shared = f"{base}/projects/{common}"
            export_private = a.post(shared + "/local-note", json={
                "local_project": private_project, "note_id": local_note["id"],
            })
            self.assertIn(export_private.status_code, {403, 404})
            body(central.post(central_common + "/knowledge/reviewed", json={
                "record": reviewed_record(approved_marker), "expected_version": 0,
            }))
            body(central.post(f"/api/cluster/projects/{own_b}/knowledge/separate", json={
                "record": reviewed_record("FOREIGN-PROJECT-CONTEXT"), "expected_version": 0,
            }))
            for peer, other in ((a, own_b), (b, own_a)):
                visible = json.dumps(body(peer.get(shared + "/knowledge")))
                self.assertIn(approved_marker, visible)
                self.assertNotIn(private_marker, visible)
                self.assertNotIn("FOREIGN-PROJECT-CONTEXT", visible)
                self.assertIn(peer.get(f"{base}/projects/{other}/knowledge").status_code, {403, 404})

            forbidden = b.post(shared + "/knowledge/denied", json={
                "record": pending_record("Ben has read and submit access"), "expected_version": 0,
            })
            self.assertIn(forbidden.status_code, {403, 404})
            forged = a.post(shared + "/knowledge/unreviewed", json={
                "record": reviewed_record("Cannot self-verify this conclusion"), "expected_version": 0,
            })
            self.assertIn(forged.status_code, {400, 403, 422})
            takeover = body(a.post(shared + "/knowledge/reviewed", json={
                "record": pending_record("Do not replace an approved note"), "expected_version": 1,
            }))
            self.assertEqual(takeover["status"], "queued")
            body(a.post(f"{base}/sync"))
            self.assertGreaterEqual(body(a.get(f"{base}/state"))["conflicts"], 1)
            visible_notes = json.dumps(body(b.get(shared + "/knowledge")))
            self.assertIn(approved_marker, visible_notes)
            self.assertNotIn("Do not replace an approved note", visible_notes)
            evidence = project_dynamic_receipt(specimen(run=secrets.token_hex(16)), node=worker_ids[0])
            accepted = body(a.post(shared + "/evaluations", json={"receipt": evidence}))
            self.assertEqual(accepted["status"], "queued")
            body(a.post(f"{base}/sync"))
            self.assertNotIn(evidence["id"], json.dumps(body(b.get(shared + "/evaluations"))))
            pending = body(central.get(central_common + "/member-evaluations"))["evaluations"]
            accepted = next(item for item in pending if item["id"] == evidence["id"])
            candidate = f"{central_common}/member-evaluations/{evidence['id']}/publish"
            self.assertEqual(central.post(candidate, json={"digest": "c" * 64}).status_code, 409)
            body(central.post(candidate, json={"digest": accepted["digest"]}))
            shared_evidence = json.dumps(body(b.get(shared + "/evaluations")))
            self.assertIn(evidence["id"], shared_evidence)
            self.assertNotIn("private evaluator sentinel", shared_evidence)

            def submission(name, digest):
                return {"request_key": name, "kind": "prompt",
                        "payload": {"prompt": "Summarize the approved checkpoint.", "memory_query": "checkpoint"},
                        "max_tokens": 1000, "timeout_seconds": 20, "requirements": {"model_digest": "sha256:" + digest}}

            jobs = [
                body(peer.post(shared + "/tasks", json=submission(f"job-{index}", digest)))["id"]
                for index, ((peer, _, _), digest) in enumerate(zip(peers, model_digests))
            ]
            deadline = monotonic() + 18
            while True:
                current = [body(a.get(f"{shared}/tasks/{job}")) for job in jobs]
                if all(row["status"] in {"succeeded", "failed", "cancelled"} for row in current):
                    break
                if monotonic() >= deadline or any(process.poll() is not None for _, process, _ in peers):
                    self.fail("Joined workers did not complete their tasks")
                sleep(.05)
            for index, record in enumerate(current):
                self.assertEqual(record["status"], "succeeded")
                self.assertEqual(record["worker_id"], worker_ids[index])
                self.assertEqual(record["result"]["answer"], f"fixture result from {model_names[index]}")
                self.assertIn(record["id"], json.dumps(body(b.get(shared + "/tasks"))))
                payload = json.dumps(fixtures[index][1])
                self.assertIn(approved_marker, payload)
                self.assertNotIn("FOREIGN-PROJECT-CONTEXT", payload)
                self.assertNotIn(private_marker, payload)
            self.assertIn(a.post(f"{base}/projects/{own_b}/tasks", json=submission("no-grant", model_digests[0]))
                          .status_code, {403, 404})
            self.assertIn(b.post(f"{shared}/tasks/{jobs[0]}/cancel").status_code, {401, 403, 404})

            # Both companions and their SQLite data stay up while the
            # coordinator restarts on an unavailable database endpoint.
            _stop(coordinator)
            with socket.socket() as unavailable:
                unavailable.bind(("127.0.0.1", 0))
                unused_dsn = urlunsplit(address._replace(netloc=f"offline@127.0.0.1:{unavailable.getsockname()[1]}"))
                _, central_offline, stopped_db = start_workbench(
                    stack, central_socket, {**central_env, "DATABASE_URL": unused_dsn},
                )
                self.assertEqual(central_offline.get("/api/cluster/overview").status_code, 503)
                self.assertEqual(body(a.get(f"{base}/state"))["status"], "offline")
                self.assertIn(private_marker, json.dumps(body(a.get(f"/api/projects/{private_project}/knowledge"))))
                offline_work = a.post(shared + "/tasks", json=submission("offline-job", model_digests[0]))
                self.assertIn(offline_work.status_code, {502, 503, 504})
                note = {"record": pending_record(pending_marker), "expected_version": 0}
                first = body(a.post(shared + "/knowledge/reconnect", json=note))
                repeated = body(a.post(shared + "/knowledge/reconnect", json=note))
                self.assertEqual(first, repeated)
                self.assertEqual(body(a.get(f"{base}/state"))["pending"], 1)
                _stop(stopped_db)

            _, central, _ = start_workbench(stack, central_socket, central_env)
            self.assertEqual(body(a.get(f"{base}/state"))["status"], "connected")
            body(a.post(f"{base}/sync", json={}))
            visible = json.dumps(body(b.get(shared + "/knowledge")))
            self.assertEqual(visible.count(pending_marker), 1)
            body(a.post(f"{base}/sync", json={}))
            self.assertEqual(json.dumps(body(central.get(central_common + "/knowledge"))).count(pending_marker), 1)
            self.assertEqual(len(body(a.get(shared + "/tasks"))["tasks"]), 2)
            body(central.post(f"/api/cluster/members/{member_ids[1]}/revoke"))
            self.assertEqual(body(b.get(f"{base}/state"))["status"], "revoked")
            self.assertEqual(b.get(shared + "/knowledge").status_code, 403)
            self.assertIn(approved_marker, json.dumps(body(a.get(shared + "/knowledge"))))
