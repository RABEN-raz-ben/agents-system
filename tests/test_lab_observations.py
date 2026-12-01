"""Project-only lab projection, typed symptom triage and abstention on ungraded work."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

from fastapi.testclient import TestClient

from backend.app import create_app
from lab.observations import analyze_observations
from memory.store import Store
from memory.task_observations import collect_outcomes, validate_observations


PRIVATE = "never-serialize-private-source-or-provider-message"


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(closing(Store(":memory:")))
        self.runs = self.store.conversations
        self.other = self.runs.create_project("other", "Private project", actor="admin")
        self.chat = self.runs.create_conversation("default", PRIVATE, actor="operator")["id"]

    def task(self, *, status="failed", code="execution_failed", events=(), project="default"):
        chat = self.chat if project == "default" else self.runs.create_conversation(project, PRIVATE, actor="operator")["id"]
        run = self.runs.create_run(project, chat, PRIVATE, "direct", 1000, actor="operator")["id"]
        self.runs.start(run)
        for kind, event in events:
            self.runs.event(run, kind, event)
        if status == "completed":
            self.runs.finish(run, "completed", result={"answer": PRIVATE})
        else:
            self.runs.finish(run, status, error={"code": code, "message": PRIVATE, "retryable": False})
        return run

    def packet(self, limit=64):
        return collect_outcomes(self.store._db, project="default", limit=limit)

    def test_seven_observed_categories_and_empty_unknown_denials(self):
        source = sha256(PRIVATE.encode()).hexdigest()
        frozen = ("repository.receipt", {"tool": "repository.verify", "outcome": "returned", "check_status": "failed",
                  "diagnostic": "tests_failed", "source_sha256": source, "base": "c"*64,
                  "declared_cases": 2, "argv": ["python", "-m", "unittest", "discover"]})
        local = ("model.call", {"provider": "local", "simulated": False, "model": PRIVATE})
        self.task(code="invalid_plan", events=[local])
        self.task(events=[frozen, local])
        self.task(events=[frozen, local])
        self.task(events=[("tool.receipt", {"status": "error", "error": {"code": "invalid_call", "message": PRIVATE}})])
        self.task(status="completed", events=[("memory.retrieved", {"method": "lexical_fallback", "sources": [PRIVATE]})])
        self.task(code="model_unavailable")
        self.task(status="interrupted")
        self.task(code="deadline")
        self.task(code=PRIVATE, events=[("tool.receipt", {"status": "error", "error": {"code": "capability_denied"}})])
        synthetic = self.task(code="invalid_plan", events=[("model.call", {"provider": "mock", "simulated": False})])
        foreign = self.task(code="deadline", project="other")
        self.task(status="completed", events=[frozen, ("repository.receipt", {"tool": "repository.verify",
                  "outcome": "returned", "check_status": "passed", "diagnostic": "passed"})])
        packet = self.packet()
        self.assertEqual(validate_observations(packet), packet)
        report = analyze_observations(packet)
        self.assertEqual(report["categories"], {"planning": 1, "coding": 2, "tool_use": 1, "memory": 1,
                                               "model_routing": 1, "reliability": 1, "execution": 1})
        self.assertEqual(report["simulated_categories"]["planning"], 1)
        self.assertEqual(report["unclassified_terminal_failures"], 1)
        self.assertEqual(report["reproducibility"]["replayed"], 0)
        groups = report["reproducibility"]["repeated_check_bindings"]
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0]["observations"], len(set(groups[0]["refs"]))), (2, 2))
        for item in report["findings"]:
            self.assertEqual(item["root_cause_status"], "hypothesis")
            self.assertTrue(item["next_check"] and item["counterevidence"])
        public = json.dumps([packet, report])
        for private in (PRIVATE, self.chat, synthetic, foreign, source):
            self.assertNotIn(private, public)
        self.assertEqual(self.packet(1)["rows"], packet["rows"][:1])
        with self.assertRaises(KeyError):
            collect_outcomes(self.store._db, project="missing")
        with self.assertRaises(ValueError):
            self.packet(True)

    def test_packet_rejects_unknown_fields_labels_duplicate_evidence_and_unbound_signature(self):
        self.task(code="invalid_plan")
        packet = self.packet()
        row = packet["rows"][0]
        for mutation in ({"error": PRIVATE}, {"provenance": "real"}, {"signals": [PRIVATE]},
                         {"ref": "../private"}, {"check": "a"*64}, {"signals": ["invalid_plan"]*2}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                analyze_observations({"version": 1, "rows": [{**row, **mutation}]})
        with self.assertRaises(ValueError):
            analyze_observations({"version": 1, "rows": [row, row]})
        with self.assertRaises(ValueError):
            analyze_observations({"version": True, "rows": []})

    def test_records_legacy_task_without_retaining_its_error(self):
        self.store.create_task("legacy-run", "default", PRIVATE, actor="operator")
        self.store.set_task("legacy-run", "failed", error=PRIVATE)
        result = self.packet()
        self.assertEqual(result["rows"][0]["source"], "task")
        self.assertEqual(result["rows"][0]["signals"], [])
        self.assertNotIn(PRIVATE, json.dumps(result))


class ProjectObservationApiTests(unittest.TestCase):
    def test_collects_actual_failed_local_route_and_real_mock_completion_separately(self):
        with TemporaryDirectory() as root:
            keys = {name + "_TOKEN": secrets.token_urlsafe(32) for name in ("OPERATOR", "ADMIN", "VIEWER")}
            config = dict(keys, DATA_DIR=str(Path(root) / "state"), RELAY_AUTOMATIONS_DISABLED="1",
                          MODEL_PROVIDER="local", MODEL_LOCAL_NAME="unavailable-test-model",
                          MODEL_LOCAL_URL="http://127.0.0.1:1/v1", MODEL_FALLBACK="")
            auth = {"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}
            for provider in ("local", "mock"):
                config["MODEL_PROVIDER"] = provider
                app = create_app(config)
                with TestClient(app, headers=auth) as api:
                    base = "/api/projects/default/conversations"
                    chat = api.post(base, json={"title": PRIVATE}).raise_for_status().json()["id"]
                    job = api.post(base + "/" + chat + "/messages",
                                   json={"mode": "direct", "prompt": PRIVATE}).raise_for_status().json()
                    run_url = base + "/" + chat + "/runs/" + job["id"]
                    deadline = monotonic() + 10
                    while monotonic() < deadline:
                        row = api.get(run_url).raise_for_status().json()
                        if row["status"] not in ("queued", "running"):
                            break
                        sleep(.03)
                    if provider == "local":
                        self.assertEqual((row["status"], row["error"]["code"]), ("failed", "model_unavailable"))
                    else:
                        self.assertEqual(row["status"], "completed")
            with closing(Store(Path(root) / "state" / "workbench.sqlite3")) as store:
                packet = collect_outcomes(store._db, project="default")
            report = analyze_observations(packet)
            self.assertEqual(report["outcomes"], {"completed": 1, "failed": 1})
            self.assertEqual(report["provenance"]["simulated"], 1)
            self.assertEqual(report["categories"]["model_routing"], 1)
            self.assertNotIn(PRIVATE, json.dumps(packet))

    def test_successful_scheduled_read_is_a_deterministic_local_observation(self):
        with TemporaryDirectory() as root:
            config = {name + "_TOKEN": secrets.token_urlsafe(32) for name in ("OPERATOR", "ADMIN", "VIEWER")}
            config.update(DATA_DIR=root, MODEL_PROVIDER="mock")
            auth = {"Authorization": "Bearer " + config["ADMIN_TOKEN"]}
            path = "/api/projects/default/automations"
            definition = {"title": PRIVATE, "trigger": {"kind": "event", "event": "project.observe"},
                          "steps": [{"id": "read", "action": "project.summary"}],
                          "budget": {"max_tokens": 0, "max_cost_usd": 0, "max_steps": 1,
                                     "timeout_seconds": 15, "max_attempts": 1}}
            with TestClient(create_app(config), headers=auth) as api:
                api.post("/api/automations/kill-switch", json={"enabled": True}).raise_for_status()
                proposal = api.post(path + "/review", json=definition).raise_for_status().json()
                approved = api.post(path, json={"definition": proposal["definition"],
                                               "approval": proposal["approval"]}).raise_for_status().json()
                run = api.post(path + "/" + approved["id"] + "/run",
                               json={"idempotency_key": "observe-once"}).raise_for_status().json()
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    row = api.get(path + "/runs/" + run["id"]).raise_for_status().json()
                    if row["status"] not in ("queued", "running"):
                        break
                    sleep(.03)
                self.assertEqual(row["status"], "completed")
            with closing(Store(Path(root) / "workbench.sqlite3")) as store:
                packet = collect_outcomes(store._db, project="default")
            self.assertNotIn(PRIVATE, json.dumps(packet))
            tracked, = packet["rows"]
            self.assertEqual((tracked["source"], tracked["provenance"], tracked["status"]),
                             ("automation", "deterministic", "completed"))
