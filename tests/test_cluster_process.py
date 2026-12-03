"""Separate Relay worker processes against one disposable PostgreSQL coordinator."""

from contextlib import contextmanager, ExitStack
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Barrier, BrokenBarrierError, Event, Thread
from time import monotonic, sleep
import unittest
from urllib.parse import urlsplit

import httpx

from relay_cluster.db import Database
from relay_cluster.transfer import AdminTransfer, Outbox

ROOT = Path(__file__).resolve().parents[1]
APP = """
import os
import socket
import sys
import uvicorn
from backend.app import create_app

listener = socket.socket(fileno=int(sys.argv[1]))
config = uvicorn.Config(create_app(dict(os.environ)), log_config=None, access_log=False, log_level="error")
uvicorn.Server(config).run(sockets=[listener])
"""
CONTROL_APP = """
import sys

class LocalModulesForbidden:
    def find_spec(self, name, path=None, target=None):
        denied = {'models', 'execution', 'agents', 'tools', 'sqlite3', 'backend.app', 'orchestration.adaptive'}
        if any(name == module or name.startswith(module + '.') for module in denied):
            raise AssertionError('Coordinator imported a local execution dependency: ' + name)

sys.meta_path.insert(0, LocalModulesForbidden())
import socket
import uvicorn
from backend.control_plane import app

listener = socket.socket(fileno=int(sys.argv[1]))
config = uvicorn.Config(app, log_config=None, access_log=False, log_level='error')
uvicorn.Server(config).run(sockets=[listener])
"""


@contextmanager
def model_fixture(name, pin, rendezvous, recovery=None):
    prompts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def reply(self, payload, status=200):
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/api/tags":
                self.reply({"models": [{"name": name, "digest": pin, "size": 1000,
                                       "details": {"quantization_level": "Q4_K_M"}}]})
            elif self.path == "/api/ps":
                self.reply({"models": [{"name": name, "size": 1000, "size_vram": 0, "context_length": 4096}]})
            else:
                self.reply({}, 404)

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.reply({}, 404)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if request.get("model") != name:
                self.reply({}, 400)
                return
            prompts.append(request["messages"])
            if recovery and "synthetic crash marker" in json.dumps(request["messages"]):
                arrived, release = recovery
                if not arrived.is_set():
                    arrived.set()
                    release.wait(timeout=8)
                    return
            else:
                # A single serial worker cannot complete this pair.
                try:
                    rendezvous.wait(timeout=8)
                except BrokenBarrierError:
                    self.reply({}, 503)
                    return
            self.reply({"model": name, "choices": [{"message": {"content": f"fixture result from {name}"},
                                                   "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 6}})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", prompts
        finally:
            server.shutdown()
            thread.join(timeout=3)


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=6)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=6)


@unittest.skipUnless(os.environ.get("RELAY_CLUSTER_TEST_DSN"), "Disposable PostgreSQL test DSN is required")
@unittest.skipIf(sys.platform == "win32", "Inherited loopback listener requires POSIX")
class ClusterProcessTests(unittest.TestCase):
    def test_two_workers_pick_distinct_models_and_share_reviewed_evaluation(self):
        self._run_two_workers(hosted=False)

    def test_control_plane_restart_durable_queue_and_two_workers(self):
        self._run_two_workers(hosted=True)

    @unittest.skipUnless(os.getenv("RELAY_CONTROL_MODEL_PROOF"), "Requires a locally approved, installed Ollama model")
    def test_control_plane_with_one_installed_model(self):
        dsn = os.environ["RELAY_CLUSTER_TEST_DSN"]
        address = urlsplit(dsn)
        self.assertIn(address.hostname, {"127.0.0.1", "::1"})
        self.assertEqual(address.path, "/relay_cluster_test")
        model = os.environ["RELAY_CONTROL_MODEL_PROOF"]
        env = {key: os.environ[key] for key in ("PATH", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH") if key in os.environ}
        key = secrets.token_urlsafe(32)
        project = "real-model-" + secrets.token_hex(5)
        with ExitStack() as stack:
            db = Database(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
            stack.callback(db.close)
            db.migrate()
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
                coordinator = subprocess.Popen([sys.executable, "-c", CONTROL_APP, str(listener.fileno())],
                                               cwd=ROOT, pass_fds=(listener.fileno(),),
                                               env={**env, "DATABASE_URL": dsn, "RELAY_CONTROL_ADMIN_TOKEN": key,
                                                    "RELAY_CLUSTER_LOCAL_DEV": "1"})
                stack.callback(_stop, coordinator)
            client = stack.enter_context(httpx.Client(base_url=origin, trust_env=False, timeout=5,
                                                       headers={"Authorization": f"Bearer {key}"}))
            deadline = monotonic() + 5
            while True:
                try:
                    client.get("/api/ready").raise_for_status()
                    break
                except httpx.TransportError:
                    if coordinator.poll() is not None or monotonic() >= deadline:
                        raise
                    sleep(.05)
            base = "/api/cluster/projects/" + project
            client.put(base).raise_for_status()
            issued = client.post("/api/cluster/workers", json={"worker_id": project, "projects": [project],
                                                               "kinds": ["workflow"], "max_tokens": 1024})
            issued.raise_for_status()
            worker = subprocess.Popen([sys.executable, "-m", "relay_cluster.worker"], cwd=ROOT,
                                      env={**env, "RELAY_COORDINATOR_URL": origin, "RELAY_WORKER_ID": project,
                                           "RELAY_WORKER_TOKEN": issued.json()["token"], "RELAY_WORKER_MODELS": model,
                                           "RELAY_WORKER_WORKFLOW": "1", "RELAY_WORKER_POLL_SECONDS": "1"})
            stack.callback(_stop, worker)
            submitted = client.post(base + "/tasks", json={"request_key": "arithmetic", "kind": "workflow",
                "payload": {"prompt": "What is 7 + 11? Reply with just the decimal integer, no punctuation.", "mode": "direct"},
                "requirements": {"model_name": model}, "max_tokens": 1024, "timeout_seconds": 35, "max_attempts": 1})
            submitted.raise_for_status()
            deadline = monotonic() + 42
            while True:
                record = client.get(base + "/tasks/" + submitted.json()["id"]).raise_for_status().json()
                if record["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                if worker.poll() is not None or monotonic() >= deadline:
                    self.fail("Approved local workflow did not finish within its budget")
                sleep(.2)
            self.assertEqual(record["status"], "succeeded", record["error"])
            self.assertEqual(record["model"], model)
            self.assertEqual(record["result"]["answer"].strip(), "18")
            self.assertEqual(record["result"]["execution"]["mode"], "direct")
            print("Local model workflow:", {"model": record["model"], "usage": record["result"]["usage"],
                  "elapsed_seconds": round(42 - (deadline - monotonic()), 3)})

    def _run_two_workers(self, *, hosted):
        dsn = os.environ["RELAY_CLUSTER_TEST_DSN"]
        address = urlsplit(dsn)
        if address.hostname not in {"127.0.0.1", "::1"} or address.path != "/relay_cluster_test":
            self.fail("Process integration requires a disposable numeric-loopback Relay test database")
        admin_token = secrets.token_urlsafe(32)
        actor = {"Authorization": f"Bearer {admin_token}"}
        suffix = secrets.token_hex(5)
        project = "cluster-" + suffix
        worker_ids = ("worker-a-" + suffix, "worker-b-" + suffix)
        modes = ("qwen2.5:7b", "qwen3:14b")
        digests = ("a" * 64, "b" * 64)
        portable_env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "DYLD_LIBRARY_PATH",
                                                         "LD_LIBRARY_PATH") if key in os.environ}
        portable_env["PYTHONDONTWRITEBYTECODE"] = "1"

        db = Database(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
        try:
            db.migrate()
        finally:
            db.close()
        with ExitStack() as stack:
            home = stack.enter_context(TemporaryDirectory(prefix="relay-cluster-process-"))
            rendezvous = Barrier(2)
            crash_started, release_fixture = Event(), Event()
            recovery = (crash_started, release_fixture) if hosted else None
            instances = [stack.enter_context(model_fixture(name, digest, rendezvous, recovery))
                         for name, digest in zip(modes, digests)]
            coord_env = {**portable_env, "DATA_DIR": home, "ADMIN_TOKEN": admin_token, "MODEL_PROVIDER": "mock",
                         "OPERATOR_TOKEN": secrets.token_urlsafe(32), "VIEWER_TOKEN": secrets.token_urlsafe(32),
                         "RELAY_AUTOMATIONS_DISABLED": "1", "DATABASE_URL": dsn,
                         "RELAY_CLUSTER_ENABLED": "1", "RELAY_CLUSTER_LOCAL_DEV": "1"}
            if hosted:
                coord_env = {**portable_env, "RELAY_CONTROL_ADMIN_TOKEN": admin_token,
                             "RELAY_CLUSTER_LOCAL_DEV": "1"}
            def start_coordinator(database_url):
                diagnostics = stack.enter_context(TemporaryFile(mode="w+t"))
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    listener.listen(16)
                    url = f"http://127.0.0.1:{listener.getsockname()[1]}"
                    process = subprocess.Popen([sys.executable, "-c", CONTROL_APP if hosted else APP,
                                                str(listener.fileno())], cwd=ROOT,
                                               env={**coord_env, "DATABASE_URL": database_url},
                                               pass_fds=(listener.fileno(),), stdout=subprocess.DEVNULL,
                                               stderr=diagnostics)
                    stack.callback(_stop, process)

                client = stack.enter_context(httpx.Client(base_url=url, timeout=5, trust_env=False, headers=actor))
                deadline = monotonic() + 10
                while True:
                    try:
                        client.get("/healthz").raise_for_status()
                        return url, client, process
                    except httpx.HTTPError:
                        if process.poll() is not None or monotonic() >= deadline:
                            diagnostics.seek(0)
                            detail = diagnostics.read(8192).replace(database_url, "[DSN]").replace(admin_token, "[TOKEN]")
                            self.fail(f"Disposable coordinator did not start: {detail}")
                        sleep(.03)

            url, client, coordinator = start_coordinator(dsn)
            if not hosted:
                client.post("/api/projects", json={"id": project, "title": "Synthetic worker project"}).raise_for_status()
            base = "/api/cluster/projects/" + project
            client.put(base).raise_for_status()
            tokens = []
            for worker in worker_ids:
                enrollment = client.post("/api/cluster/workers", json={"worker_id": worker, "projects": [project],
                                                                     "kinds": ["prompt", "evaluation", "workflow"]})
                enrollment.raise_for_status()
                tokens.append(enrollment.json()["token"])

            def worker_headers(index):
                return {"Authorization": "Bearer " + tokens[index], "X-Relay-Worker": worker_ids[index]}

            def launch(index):
                env = {**portable_env, "RELAY_COORDINATOR_URL": url, "RELAY_WORKER_ID": worker_ids[index],
                       "RELAY_WORKER_TOKEN": tokens[index], "RELAY_WORKER_MODELS": modes[index],
                       "RELAY_WORKER_MODEL_URL": instances[index][0], "RELAY_WORKER_EVALUATOR": "1",
                       "RELAY_WORKER_POLL_SECONDS": "1"}
                if hosted:
                    env["RELAY_WORKER_WORKFLOW"] = "1"
                worker = subprocess.Popen([sys.executable, "-m", "relay_cluster.worker"], cwd=ROOT, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                stack.callback(worker.stderr.close)
                stack.callback(_stop, worker)
                return worker

            def enqueue(key, kind, payload, requirements=None):
                response = client.post(base + "/tasks",
                                       json={"request_key": key, "kind": kind, "payload": payload,
                                             "max_tokens": 1000, "timeout_seconds": 20,
                                             "requirements": requirements or {}})
                response.raise_for_status()
                return response.json()["id"]

            def task_record(task_id):
                response = client.get(base + "/tasks/" + task_id)
                response.raise_for_status()
                return response.json()

            def complete(jobs, workers):
                deadline = monotonic() + 18
                while True:
                    for worker in workers:
                        if worker.poll() is not None:
                            self.fail("Worker exited prematurely: " + worker.stderr.read(4096))
                    records = [task_record(job) for job in jobs]
                    if all(record["status"] in {"succeeded", "failed", "cancelled"} for record in records):
                        return records
                    if monotonic() >= deadline:
                        self.fail("Cluster jobs did not reach a terminal state")
                    sleep(.05)

            knowledge = {"kind": "lesson", "verification": "verified", "title": "Synthetic preservation note",
                         "body": "PRESERVE-ORDER is the reviewed migration invariant.",
                         "scope": "Synthetic process test",
                         "provenance": {"source": "lab-lesson", "source_id": "c" * 32, "digest": "a" * 64,
                                        "observed_at": datetime.now(UTC).isoformat(), "revision": "d" * 40}}
            lesson_url = base + "/knowledge/reviewed-order"
            rejected = client.post(lesson_url, headers=worker_headers(0),
                                   json={"record": knowledge, "expected_version": 0})
            self.assertIn(rejected.status_code, (401, 403))
            client.post(lesson_url, json={"record": knowledge, "expected_version": 0}).raise_for_status()
            hypothesis = {**knowledge, "kind": "hypothesis", "verification": "unverified",
                          "body": "DO-NOT-SEND is a suspected migration invariant."}
            client.post(base + "/knowledge/unverified-order",
                        json={"record": hypothesis, "expected_version": 0}).raise_for_status()
            foreign = project + "-other"
            if not hosted:
                client.post("/api/projects", json={"id": foreign, "title": "Separate synthetic project"}).raise_for_status()
            foreign_base = "/api/cluster/projects/" + foreign
            client.put(foreign_base).raise_for_status()
            foreign_lesson = {**knowledge, "body": "FOREIGN-ONLY is a different reviewed migration invariant."}
            client.post(foreign_base + "/knowledge/reviewed-order",
                        json={"record": foreign_lesson, "expected_version": 0}).raise_for_status()
            task_kind = "workflow" if hosted else "prompt"
            payload = {"prompt": "Summarize the approved invariant.", "memory_query": "migration invariant"}
            if hosted:
                payload["mode"] = "direct"
            jobs = [enqueue(f"prompt-{index}", task_kind, payload,
                            {"model_name": name, "model_digest": "sha256:" + digest, "context_tokens": 2048})
                    for index, (name, digest) in enumerate(zip(modes, digests))]
            if hosted:
                self.assertEqual([task_record(job)["waiting_reason"] for job in jobs], ["no_eligible_worker"] * 2)
                self.assertEqual(client.get("/api/agents").status_code, 404)
                self.assertIn("/app.js", client.get("/").text)
                _stop(coordinator)
                url, client, coordinator = start_coordinator(dsn)
                self.assertEqual([task_record(job)["status"] for job in jobs], ["queued"] * 2)
            workers = [launch(0), launch(1)]
            solved = complete(jobs, workers)
            for index, (name, digest, record) in enumerate(zip(modes, digests, solved)):
                self.assertEqual(record["status"], "succeeded")
                self.assertEqual(record["worker_id"], worker_ids[index])
                self.assertEqual(record["attempt"], 1)
                self.assertEqual(record["result"]["answer"], f"fixture result from {name}")
                if hosted:
                    self.assertEqual(record["result"]["execution"]["mode"], "direct")
                self.assertEqual(record["selected_model"]["digest"], "sha256:" + digest)
                prompts = instances[index][1]
                self.assertEqual(len(prompts), 1)
                observed = json.dumps(prompts[0])
                self.assertIn("PRESERVE-ORDER", observed)
                self.assertNotIn("DO-NOT-SEND", observed)
                self.assertNotIn("FOREIGN-ONLY", observed)

            if hosted:
                interrupted = enqueue("worker-crash", "workflow", {
                    "mode": "direct", "prompt": "Describe the synthetic crash marker in one sentence.",
                }, {"worker_id": worker_ids[0], "model_name": modes[0]})
                self.assertTrue(crash_started.wait(timeout=8), "Worker must reach the isolated model transport")
                active = task_record(interrupted)
                until = monotonic() + 2
                while active["progress"] == "running" and monotonic() < until:
                    sleep(.03)
                    active = task_record(interrupted)
                self.assertEqual(active["status"], "leased")
                self.assertEqual(active["worker_id"], worker_ids[0])
                self.assertEqual(active["progress"], "planned")
                workers[0].kill()
                workers[0].wait(timeout=5)
                release_fixture.set()
                # Advance the disposable lease's deadline without a 15 second wall-clock wait.
                lease_db = Database(dsn, {"RELAY_CLUSTER_LOCAL_DEV": "1"})
                stack.callback(lease_db.close)
                with lease_db.transaction() as conn:
                    conn.execute("UPDATE tasks SET lease_until=clock_timestamp() WHERE id=%s", (interrupted,))
                workers[0] = launch(0)
                [recovered] = complete([interrupted], workers)
                self.assertEqual((recovered["status"], recovered["attempt"], recovered["worker_id"]),
                                 ("succeeded", 2, worker_ids[0]))

            receipts = []
            for index in range(2):
                client.patch("/api/cluster/workers/" + worker_ids[1 - index], json={"active": False}).raise_for_status()
                client.patch("/api/cluster/workers/" + worker_ids[index], json={"active": True}).raise_for_status()
                evaluation = enqueue(f"evaluate-{index}", "evaluation",
                                     {"profile": "quick", "family_ids": [1], "seed": "public-process-check"})
                [scored] = complete([evaluation], workers)
                self.assertEqual(scored["status"], "succeeded")
                receipts.append(scored["result"])
            for worker in workers:
                _stop(worker)
            self.assertEqual({receipt["node"] for receipt in receipts}, set(worker_ids))
            evaluation_url = base + "/evaluations"
            baseline = client.get(evaluation_url)
            baseline.raise_for_status()
            self.assertEqual(baseline.json()["evaluations"], [])
            for receipt in receipts:
                self.assertEqual(receipt["evidence"], "evaluator_controls")
                self.assertEqual(receipt["outcomes"], {"pass": 6})
                self.assertNotIn("public-process-check", json.dumps(receipt))
                self.assertNotIn(client.post(evaluation_url, headers=worker_headers(0),
                                             json={"receipt": receipt}).status_code, (200, 201))

            outbox = Outbox(Path(home) / "offline")
            for receipt in receipts:
                event = {"kind": "evaluation", "project": project, "item": receipt["id"],
                         "record": receipt, "expected_version": None}
                self.assertEqual(outbox.stage(event), outbox.stage(event))
            _stop(coordinator)
            with socket.socket() as unavailable_pg:
                unavailable_pg.bind(("127.0.0.1", 0))
                unavailable_dsn = f"postgresql://offline@127.0.0.1:{unavailable_pg.getsockname()[1]}/relay_cluster_test"
                offline_url, offline_client, stopped_db = start_coordinator(unavailable_dsn)
                self.assertEqual(offline_client.get("/api/cluster/overview").status_code, 503)
                if hosted:
                    self.assertEqual(offline_client.get("/api/projects").status_code, 503)
                else:
                    offline_client.get("/api/projects/" + project).raise_for_status()
                with AdminTransfer(offline_url, admin_token) as transfer:
                    self.assertEqual(outbox.flush(transfer)["unavailable"], 1)
                self.assertEqual([item["state"] for item in outbox.status()], ["pending", "pending"])
                _stop(stopped_db)
            url, client, coordinator = start_coordinator(dsn)
            with AdminTransfer(url, admin_token) as transfer:
                self.assertEqual(outbox.flush(transfer)["acknowledged"], 2)
            self.assertEqual(outbox.status(), [])
            for receipt in receipts:
                client.post(evaluation_url, json={"receipt": receipt}).raise_for_status()
            published = client.get(evaluation_url)
            published.raise_for_status()
            self.assertEqual(len(published.json()["evaluations"]), 2)
            compare = client.get(evaluation_url + "/compare", params={"before": receipts[0]["id"],
                                                                    "after": receipts[-1]["id"]})
            compare.raise_for_status()
