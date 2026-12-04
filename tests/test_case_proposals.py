"""Trusted proposal controls and operator/Worker separation on disposable synthetic state."""

import asyncio
import copy
import json
import secrets
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from fastapi.testclient import TestClient

from backend.control_plane import create_control_plane
from lab.dynamic.cohort import canonical
from relay_cluster.case_proposals import approved_descriptors, suggest
from relay_cluster.db import ClusterError, Database
from relay_cluster.learning_worker import _cases
from relay_cluster.proposal_contract import TOKENS, advice_payload, descriptor
from relay_cluster.proposal_verifier import build_case, validate_descriptor
from relay_cluster.queue import Queue
from relay_cluster.worker import Settings
from models.hardware import Inventory
from scripts.benchmark import make_gateway
from relay_cluster.worker_tasks import TaskRefused, execute_task
from tests.test_cluster_learning import ENV, HOST, MODEL, REVISION
from tests.test_cluster_postgres import DSN
from tests.test_learning_worker import HOST as HARDWARE


SPEC = {"family": 2, "difficulty": "hard", "variation": "partial_correction"}
NEW = {"family": "new", "difficulty": "medium", "variation": "cross_region_history"}


class ProposalControlTests(unittest.TestCase):
    def test_generator_replay_and_oracle_controls(self):
        for difficulty in ("easy", "medium", "hard"):
            for variation in ("partial_correction", "ignored_draft"):
                spec = dict(SPEC, difficulty=difficulty, variation=variation)
                result = validate_descriptor(spec)
                self.assertEqual(result["checks"], dict.fromkeys(["known_good","broken","semantic","cosmetic"], True))
                for lang in ("en", "he"):
                    built = build_case(spec, "repeat", 0, lang)
                    self.assertEqual(built, build_case(spec, "repeat", 0, lang))
                    self.assertNotEqual(built.public.inputs, build_case(spec, "other", 0, lang).public.inputs)
                    self.assertNotIn(canonical(built.expected), canonical(built.public.inputs))
        with patch("relay_cluster.proposal_verifier._resolve", return_value={"claim": "wrong"}):
            self.assertFalse(validate_descriptor(SPEC)["checks"]["known_good"])
        composite = dict(NEW, composition={"families": [3, 2], "operation": "reconcile"})
        self.assertEqual(descriptor(composite), composite)
        self.assertIsNone(validate_descriptor(composite)["verifier"])
        with self.assertRaises(ClusterError):
            build_case(NEW, "unverified", 0, "en")

    def test_denies_executable_fields_spoofed_authority_and_prompt_changes(self):
        for bad in (dict(SPEC, checker="code"), dict(SPEC, family=True), dict(NEW, variation="a/b"),
                    dict(SPEC, variation="run_python"), dict(SPEC, approved=True), dict(SPEC, expected={}),
                    dict(NEW, composition={"families":[2, 2], "operation":"compare"}),
                    dict(NEW, composition={"families":[2, 31], "operation":"compare"})):
            with self.subTest(bad=bad), self.assertRaises(ClusterError):
                descriptor(bad)
        canonical_request = advice_payload("a" * 32, 2)
        variant, cases = _cases(canonical_request)
        self.assertEqual(variant["mode"], "model")
        self.assertEqual(cases[0].inputs, {"gap_family": 2})
        for path, value in (("prompt","new prompt"),("inputs",{"answer":"anything"}),("lane","artifact")):
            changed = copy.deepcopy(canonical_request)
            changed["cases"][0][path] = value
            with self.assertRaises(TaskRefused):
                _cases(changed)


@unittest.skipUnless(DSN, "requires disposable PostgreSQL")
class ProposalApiTests(unittest.TestCase):
    def setUp(self):
        self.project = "proposal-" + secrets.token_hex(6)
        self.db = Database(DSN, ENV)
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.queue = Queue(self.db)
        self.queue.register_project(self.project, daily_tokens=100000)
        key = secrets.token_urlsafe(32)
        self.admin = {"Authorization": "Bearer " + key}
        app = create_control_plane({**ENV, "DATABASE_URL": DSN, "RELAY_CONTROL_ADMIN_TOKEN": key})
        self.client = self.enterContext(TestClient(app, base_url="https://relay.test"))
        self.path = f"/api/cluster/projects/{self.project}/learning/proposals"

    def post(self, suffix="", **kwargs):
        return self.client.post(self.path + suffix, headers=self.admin, **kwargs)

    def selected(self):
        with self.db.transaction() as conn:
            return approved_descriptors(conn, self.project)

    def test_review_lifecycle_and_unsupported_family_gates(self):
        self.assertEqual(self.client.post(self.path, json={"descriptor": SPEC}).status_code, 401)
        self.assertEqual(self.post(json={"descriptor": dict(SPEC, state="approved")}).status_code, 422)
        observed = self.post(json={"descriptor": SPEC}).json()
        route = "/" + observed["id"]
        self.assertEqual(observed["state"], "proposed")
        self.assertEqual(self.post(json={"descriptor": SPEC}).json()["id"], observed["id"])
        self.assertEqual(self.post(route + "/assist").status_code, 409)
        self.assertEqual(self.post(route + "/approve").status_code, 409)
        self.assertEqual(self.post(route + "/validate").json()["state"], "validated")
        self.assertEqual(self.selected(), [])
        self.assertEqual(self.post(route + "/approve").json()["state"], "approved")
        self.assertEqual(self.selected(), [{"id": observed["id"], "descriptor": SPEC}])
        self.assertEqual(self.post(route + "/reject").json()["state"], "rejected")
        self.assertEqual(self.selected(), [])
        new = self.post(json={"descriptor": NEW}).json()
        response = self.post("/" + new["id"] + "/validate").json()
        self.assertEqual((response["state"], response["reason"]), ("proposed", "verifier_unavailable"))
        self.assertEqual(self.post("/" + new["id"] + "/approve").status_code, 409)

    def test_bounded_isolated_assist_via_claim_and_review(self):
        # The source experiment and gap stand in for an already diagnosed synthetic study.
        worker = "worker-" + secrets.token_hex(5)
        self.queue.enroll(worker, [self.project], ["learning"], max_tokens=12000)
        host = {**HOST, "learning": dict(HOST["learning"], receipt_protocol=2)}
        self.queue.heartbeat(worker, host, [MODEL], REVISION)
        experiment = secrets.token_hex(16)
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO learning_policies(project,enabled,adaptive_enabled) VALUES (%s,true,true)", (self.project,))
            conn.execute("""INSERT INTO learning_experiments(id,project,fingerprint,model,model_digest,revision,
                baseline,candidate,area,hypothesis,plan,state) VALUES (%s,%s,%s,%s,%s,%s,
                '{}','{}','test','synthetic','{}','inconclusive')""",
                (experiment,self.project,experiment,MODEL["name"],MODEL["digest"],REVISION))
            row = suggest(conn, self.project, experiment_id=experiment, family_signal=2)
            conn.execute("""INSERT INTO daily_usage(day,scope,reserved_tokens)
                VALUES ((transaction_timestamp() AT TIME ZONE 'UTC')::date,%s,25000)""", ("learning:" + self.project,))
        route = "/" + row["id"] + "/assist"
        self.assertEqual(self.post(route).status_code, 429)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM daily_usage WHERE scope=%s", ("learning:" + self.project,))
        task = self.post(route)
        self.assertEqual(task.status_code, 202, task.text)
        self.assertEqual(self.post(route).json(), task.json())
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_policies SET enabled=false,adaptive_enabled=false WHERE project=%s", (self.project,))
        self.assertIsNone(self.queue.claim(worker))
        with self.db.transaction() as conn:
            conn.execute("UPDATE learning_policies SET enabled=true,adaptive_enabled=true WHERE project=%s", (self.project,))
        job = self.queue.claim(worker)
        self.assertEqual(job["id"], task.json()["task_id"])
        self.assertEqual(job["max_tokens"], TOKENS)
        self.assertEqual(job["payload"]["cases"][0]["inputs"], {"gap_family": 2})
        requests = []
        def reply(request):
            requests.append(request)
            messages = json.loads(request.content)["messages"]
            self.assertIn('"gap_family":2', messages[-1]["content"])
            self.assertNotIn(experiment, str(messages))
            self.assertNotIn("expected", str(messages))
            return httpx.Response(200, json={"model": MODEL["name"], "message": {"content": json.dumps(NEW)},
                "done": True, "done_reason": "stop", "prompt_eval_count": 120, "eval_count": 30})

        def transport(*args, **kwargs):
            gateway = make_gateway(*args, **kwargs)
            gateway._transport = httpx.MockTransport(reply)
            return gateway

        config = Settings.from_env({"RELAY_WORKER_LEARNING_PROFILE": "balanced", "RELAY_WORKER_MODELS": MODEL["name"]})
        inventory = Inventory(weights=((MODEL["name"], 2000),), loaded=())
        with patch("relay_cluster.learning_worker.OllamaInventory", return_value=AsyncMock(return_value=inventory)), \
                patch("relay_cluster.learning_worker.inspect_inventory", return_value=({MODEL["name"]: MODEL["digest"]}, "installed")), \
                patch("relay_cluster.worker_tasks.os.getloadavg", return_value=(0., 0., 0.)), \
                patch("relay_cluster.learning_worker.make_gateway", side_effect=transport):
            result = asyncio.run(execute_task(job, settings=config, revision={"sha": REVISION, "dirty": False},
                timeout=job["timeout_seconds"], max_tokens=job["max_tokens"], probe=lambda: HARDWARE))
        self.assertEqual([(r.url.host, r.url.path) for r in requests], [("127.0.0.1", "/api/chat")])
        forged = dict(result, cases=[dict(result["cases"][0], calls=2)])
        with self.assertRaisesRegex(ClusterError, "invalid_input"):
            self.queue.finish(worker, job["id"], job["lease_token"], True, forged)
        self.queue.finish(worker, job["id"], job["lease_token"], True, result)
        receipt = self.queue.task(self.project, job["id"])["result"]
        self.assertEqual(receipt["outcome"], "proposed")
        self.assertNotIn("answer", canonical(receipt))
        self.assertEqual(self.selected(), [])
        rows = self.client.get(self.path, headers=self.admin).json()["proposals"]
        model, fallback = rows
        self.assertEqual((model["source"], model["model_digest"], model["descriptor"]), ("model", MODEL["digest"], NEW))
        self.assertEqual((fallback["source"], fallback["state"]), ("relay", "proposed"))

        # A malformed model response leaves the deterministic suggestion intact.
        with self.db.transaction() as conn:
            next_row = suggest(conn, self.project, experiment_id=experiment, family_signal=8)
        second_route = "/" + next_row["id"] + "/assist"
        self.assertEqual(self.post(second_route).status_code, 202)
        next_job = self.queue.claim(worker)
        bad_result = dict(result, cohort_digest=next_job["payload"]["cohort_digest"],
                          cases=[dict(result["cases"][0], answer='{"code":"untrusted expression"}')])
        self.queue.finish(worker, next_job["id"], next_job["lease_token"], True, bad_result)
        denied = self.queue.task(self.project, next_job["id"])["result"]
        self.assertEqual((denied["outcome"], denied["proposal_id"]), ("invalid_descriptor", None))
        self.assertNotIn("untrusted", canonical(denied))
        with self.db.transaction() as conn:
            third = suggest(conn, self.project, experiment_id=experiment, family_signal=3)
        third_route = "/" + third["id"]
        queued = self.post(third_route + "/assist").json()
        self.assertEqual(self.post(third_route + "/reject").json()["state"], "rejected")
        self.assertEqual(self.queue.task(self.project, queued["task_id"])["status"], "cancelled")
