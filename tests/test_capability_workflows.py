"""Protect the previous schema, saved workflow provenance and skill dispatch boundaries."""

from contextlib import closing
import json
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest

from fastapi.testclient import TestClient

from backend.app import create_app
from memory.store import (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA,
                          KNOWLEDGE_SCHEMA, AUTOMATION_SCHEMA, SCHEMA_VERSION, STRENGTH_COLUMN, Store, check_schema)


class CapabilityMigrationTests(unittest.TestCase):
    def test_v11_preserves_existing_search_grant_at_its_original_scope(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "state.sqlite"
            with closing(Store(path)):
                pass
            with closing(sqlite3.connect(path)) as previous, previous:
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN secondary_search")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN adaptive_research")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN follow_links")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN expanded_discovery")
                previous.execute("INSERT INTO chat_search_policy VALUES('default')")
                previous.execute("PRAGMA user_version=11")
                self.assertEqual(check_schema(previous), 11)
            with closing(Store(path)) as current:
                grant = current._db.execute("SELECT expanded_discovery,follow_links FROM chat_search_policy WHERE project='default'").fetchone()
                self.assertEqual(tuple(grant), (0, 0))

    def test_v12_preserves_expanded_search_without_granting_link_following(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "state.sqlite"
            with closing(Store(path)):
                pass
            with closing(sqlite3.connect(path)) as previous, previous:
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN secondary_search")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN adaptive_research")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN follow_links")
                previous.execute("INSERT INTO chat_search_policy VALUES('default', 1)")
                previous.execute("PRAGMA user_version=12")
                self.assertEqual(check_schema(previous), 12)
            with closing(Store(path)) as current:
                grant = current._db.execute("SELECT expanded_discovery,follow_links FROM chat_search_policy WHERE project='default'").fetchone()
                self.assertEqual(tuple(grant), (1, 0))

    def test_v13_keeps_link_permission_without_granting_adaptive_research(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "state.sqlite"
            with closing(Store(path)):
                pass
            with closing(sqlite3.connect(path)) as previous, previous:
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN secondary_search")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN adaptive_research")
                previous.execute("INSERT INTO chat_search_policy VALUES('default', 1, 1)")
                previous.execute("PRAGMA user_version=13")
                self.assertEqual(check_schema(previous), 13)
            with closing(Store(path)) as current:
                grant = current._db.execute("SELECT expanded_discovery, follow_links, adaptive_research "
                                            "FROM chat_search_policy WHERE project='default'").fetchone()
                self.assertEqual(tuple(grant), (1, 1, 0))

    def test_v14_adaptive_grant_requires_opt_in_for_secondary_publisher_search(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "state.sqlite"
            with closing(Store(path)):
                pass
            with closing(sqlite3.connect(path)) as previous, previous:
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                previous.execute("ALTER TABLE chat_search_policy DROP COLUMN secondary_search")
                previous.execute("INSERT INTO chat_search_policy VALUES('default', 1, 1, 1)")
                previous.execute("PRAGMA user_version=14")
                self.assertEqual(check_schema(previous), 14)
            with closing(Store(path)) as current:
                permissions = current._db.execute("SELECT adaptive_research,secondary_search FROM chat_search_policy").fetchone()
                self.assertEqual(tuple(permissions), (1, 0))

    def test_v8_run_keeps_legacy_policy_and_new_run_strength_survives_backup(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "state.sqlite"
            with closing(Store(path)) as initial:
                history = initial.conversations
                chat = history.create_conversation("default", "Existing", actor="operator")["id"]
                old = history.create_run("default", chat, "Existing task", "auto", 1600, actor="operator")
                history.finish(old["id"], "cancelled")
            with closing(sqlite3.connect(path)) as previous, previous:
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                previous.execute("DROP TABLE chat_search_policy")
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN strength")
                previous.execute("PRAGMA user_version=8")
                self.assertEqual(check_schema(previous), 8)
            snapshot = Path(root) / "snapshot.sqlite"
            with closing(Store(path)) as current:
                self.assertIsNone(current.conversations.run("default", chat, old["id"])["strength"])
                new = current.conversations.create_run("default", chat, "Next task", "auto", 1600,
                                                       actor="operator", strength="weak")
                current.backup(snapshot)
            with closing(Store(snapshot, allow_schema_upgrade=False)) as restored:
                self.assertEqual(restored.conversations.run("default", chat, new["id"])["strength"], "weak")

    def test_v9_migrates_saved_strength_and_accepts_both_new_levels(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "state.sqlite"
            with closing(Store(path)) as before:
                chat = before.conversations.create_conversation("default", "History", actor="operator")["id"]
                old = before.conversations.create_run("default", chat, "Earlier", "auto", 1600, actor="operator")
                before.conversations.finish(old["id"], "cancelled")
            with closing(sqlite3.connect(path)) as previous, previous:
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN dynamic_requested")
                previous.execute("DROP TABLE chat_search_policy")
                previous.execute("ALTER TABLE conversation_runs DROP COLUMN strength")
                previous.execute(STRENGTH_COLUMN)
                previous.execute("UPDATE conversation_runs SET strength='strong' WHERE id=?", (old["id"],))
                previous.execute("PRAGMA user_version=9")
                self.assertEqual(check_schema(previous), 9)
            with closing(Store(path)) as current:
                history = current.conversations
                self.assertEqual(history.run("default", chat, old["id"])["strength"], "strong")
                for strength in ("instant", "deep"):
                    run = history.create_run("default", chat, "Next", "auto", 1600, actor="operator", strength=strength)
                    history.finish(run["id"], "cancelled")
                    self.assertEqual(history.run("default", chat, run["id"])["strength"], strength)
                self.assertEqual(current._db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_v6_snapshot_upgrades_and_reopens_prior_project_data(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "state.sqlite"
            with closing(sqlite3.connect(path)) as old, old:
                for file in (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, KNOWLEDGE_SCHEMA, AUTOMATION_SCHEMA):
                    old.executescript(file.read_text())
                old.execute("PRAGMA user_version=6")
                old.execute("INSERT INTO projects VALUES ('legacy','Durable project','before','before')")
                self.assertEqual(check_schema(old), 6)
            with self.assertRaisesRegex(ValueError, "upgrade"):
                Store(path, allow_schema_upgrade=False)
            snapshot = Path(d) / "staged.sqlite"
            with closing(Store(path)) as current:
                self.assertEqual(check_schema(current._db), SCHEMA_VERSION)
                self.assertEqual(current.conversations.project("legacy")["title"], "Durable project")
                current.backup(snapshot)
            with closing(Store(snapshot, allow_schema_upgrade=False)) as restored:
                self.assertEqual(check_schema(restored._db), SCHEMA_VERSION)
                self.assertEqual(restored.conversations.project("legacy")["title"], "Durable project")
                for table in ("reviewed_skills", "skill_run_receipts", "integration_action_keys"):
                    self.assertEqual(restored._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)


class CapabilityWorkflowTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.keys = {role+"_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        self.client = self.enterContext(TestClient(create_app({**self.keys, "MODEL_PROVIDER":"mock", "DATA_DIR": root})))
        self.base = "/api/projects/default"
        self.client.post("/api/automations/kill-switch", json={"enabled": True}, headers={
            "Authorization": "Bearer " + self.keys["ADMIN_TOKEN"]}).raise_for_status()

    def call(self, method, path, body=None, *, role="ADMIN", status=200):
        response = self.client.request(method, self.base + path, json=body,
                                       headers={"Authorization":"Bearer "+ self.keys[role+"_TOKEN"]})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def finished(self, path):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            row = self.call("GET", path)
            if row["status"] not in {"running", "queued"}:
                return row
            time.sleep(.02)
        self.fail("Workflow did not reach a terminal state")

    def test_rebuild_from_completed_manual_task_requires_new_review_and_preserves_budget(self):
        base = "/automations"
        spec = {"title":"Project review", "trigger":{"kind":"event","event":"project.review"},
                "budget":{"max_tokens":0,"max_cost_usd":0,"max_steps":2,"timeout_seconds":15,"max_attempts":1},
                "steps":[{"id":"summary","action":"project.summary"},{"id":"catalog","action":"models.catalog"}]}
        first = self.call("POST",base+"/review", spec)
        installed = self.call("POST",base, {"definition":first["definition"],"approval":first["approval"]}, status=201)
        run = self.call("POST",f"{base}/{installed['id']}/run",{"idempotency_key":"rehearse-one"},status=202)
        original = self.finished(f"{base}/runs/{run['id']}")
        self.assertEqual(original["status"], "completed")
        action = f"{base}/runs/{run['id']}/reuse"
        new = {"title":"Second project review","trigger":{"kind":"event","event":"project.recheck"}}
        self.call("POST", action, new, role="OPERATOR", status=403)
        proposal = self.call("POST",action,new)
        self.assertEqual(proposal["status"],"draft")
        self.assertEqual(proposal["source"]["run_id"],run["id"])
        rebuilt = proposal["definition"]
        self.assertEqual(rebuilt["budget"],first["definition"]["budget"])
        self.assertEqual(rebuilt["steps"],first["definition"]["steps"])
        self.assertNotIn("recent_tasks",json.dumps(proposal))
        self.assertNotIn("grants",rebuilt)
        self.assertEqual(len(self.call("GET",base)["items"]),1)
        self.call("POST",base, {"definition":rebuilt,"approval":first["approval"]}, status=403)
        self.assertNotEqual(self.call("POST",base+"/review",rebuilt)["approval"],first["approval"])

    def test_reuse_denies_skipped_steps_and_foreign_history(self):
        base = "/automations"
        spec = {"title": "Conditional brief", "trigger": {"kind": "event", "event": "project.conditional"},
                "steps": [{"id": "first", "action": "project.summary"},
                          {"id": "second", "action": "project.summary",
                           "when": {"step": "first", "field": "project", "equals": "another-project"}}]}
        review = self.call("POST", base + "/review", spec)
        schedule = self.call("POST", base, {"definition": review["definition"], "approval": review["approval"]}, status=201)
        job = self.call("POST", f"{base}/{schedule['id']}/run", {"idempotency_key": "only-one"}, status=202)
        path = f"{base}/runs/{job['id']}"
        row = self.finished(path)
        self.assertEqual([s["status"] for s in row["steps"]], ["completed", "skipped"])
        args = {"title": "Repeat brief", "trigger": {"kind": "event", "event": "project.checked"}}
        self.call("POST", path + "/reuse", args, status=409)
        auth = {"Authorization": "Bearer " + self.keys["ADMIN_TOKEN"]}
        self.assertEqual(self.client.post("/api/projects", json={"id": "foreign", "title": "Foreign"}, headers=auth).status_code, 201)
        denied = self.client.post("/api/projects/foreign" + path + "/reuse", json=args, headers=auth)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(len(self.call("GET", base)["items"]), 1)

    def test_conversation_uses_active_matching_revision_and_reports_real_local_dispatch(self):
        spec = {"schema_version":1,"title":"Status report","description":"Read the approved project summary",
                "instructions":"Review the current project title and task state.",
                "triggers":["project brief","סיכום פרויקט"], "inputs":{},
                "steps":[{"action":"project.summary","arguments":{}}],
                "tests":[{"inputs":{},"expect":[{"step":0,"field":"project","equals":"skill-fixture"}]}]}
        skill = "/skills/project/status-report"
        state = self.call("POST",skill+"/draft",{"definition":spec,"expected_generation":0},status=201)
        for op in ("validate","test","enable"):
            state = self.call("POST",skill+"/"+op,{"version":1,"expected_generation":state["generation"]})
        chat = "/conversations/"+self.call("POST","/conversations",{"title":"Scoped brief"},status=201)["id"]
        goal = {"mode":"skill","prompt":"סיכום פרויקט"}
        run = self.call("POST",chat+"/messages",goal,role="OPERATOR",status=202)
        row = self.finished(chat+"/runs/"+run["id"])
        self.assertEqual((row["status"],row["strategy"]),("completed","skill"))
        result = row["result"]
        self.assertEqual(result["skill"]["output"]["project"], "default")
        self.assertEqual(result["execution"], {"engine":"reviewed_skill","model_calls":0})
        self.assertEqual(row["usage"]["calls"],0)
        receipt = result["skill"]["receipt_id"]
        self.assertEqual(self.call("GET","/skills/receipts")["items"][0]["receipt_id"],receipt)
        auto = self.call("POST",chat+"/messages",{"prompt":"סיכום פרויקט","strength":"weak"},role="OPERATOR",status=202)
        self.assertEqual(self.finished(chat+"/runs/"+auto["id"])["strategy"], "skill")
        question = self.call("POST",chat+"/messages",{"prompt":"What is a project brief?"},role="OPERATOR",status=202)
        self.assertNotEqual(self.finished(chat+"/runs/"+question["id"]).get("strategy"), "skill")
        self.call("POST",chat+"/messages",dict(goal,prompt="astronomy"),status=422)
        self.call("POST",skill+"/disable",{"version":1,"expected_generation":state["generation"]})
        self.call("POST","/skills/derive",{"slug":"old-task","receipt_id":receipt,"expected_generation":0},status=409)


class SkillRecoveryTests(unittest.TestCase):
    def test_process_death_after_skill_receipt_recovers_snapshot_without_duplicate_execution(self):
        import subprocess
        import sys

        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            config.update(DATA_DIR=str(root / "original"), MODEL_PROVIDER="mock", RELAY_AUTOMATIONS_DISABLED="1")
            auth = {"Authorization": "Bearer " + config["ADMIN_TOKEN"]}
            base = "/api/projects/default"
            skill = base + "/skills/project/brief"
            definition = {"schema_version": 1, "title": "Status report", "description": "Project summary",
                          "instructions": "Read the project summary", "triggers": ["project brief"], "inputs": {},
                          "steps": [{"action": "project.summary", "arguments": {}}],
                          "tests": [{"inputs": {}, "expect": [{"step": 0, "field": "project", "equals": "skill-fixture"}]}]}
            with TestClient(create_app(config), headers=auth) as api:
                draft = api.post(skill + "/draft", json={"definition": definition, "expected_generation": 0}).raise_for_status().json()
                for op in ("validate", "test", "enable"):
                    draft = api.post(skill + "/" + op, json={"version": 1, "expected_generation": draft["generation"]}).raise_for_status().json()
                chat = api.post(base + "/conversations", json={"title": "Original project summary"}).raise_for_status().json()["id"]

            child = """
import json, os, sys, time
from fastapi.testclient import TestClient
from backend.app import create_app

config, chat = json.load(sys.stdin)
app = create_app(config)
with TestClient(app, headers={"Authorization":"Bearer " + config["OPERATOR_TOKEN"]}) as api:
    def crash(run_id, status, **kwargs):
        if status == "completed" and kwargs["result"]["skill"]["receipt_id"]:
            os._exit(73)
        os._exit(74)
    app.state.store.conversations.finish = crash
    api.post("/api/projects/default/conversations/" + chat + "/messages",
             json={"mode":"skill", "prompt":"project brief"}).raise_for_status()
    time.sleep(4)
"""
            ended = subprocess.run([sys.executable, "-c", child], input=json.dumps([config, chat]), text=True,
                                   capture_output=True, timeout=12)
            self.assertEqual(ended.returncode, 73)
            snapshot = root / "snapshot.sqlite"
            with closing(Store(root / "original" / "workbench.sqlite3")) as database:
                database.backup(snapshot)
            config["DATA_DIR"] = str(root / "restored")
            Store.restore(snapshot, root / "restored" / "workbench.sqlite3")
            with TestClient(create_app(config), headers=auth) as api:
                chat_url = base + "/conversations/" + chat
                state = api.get(chat_url).raise_for_status().json()
                run_id = state["messages"][0]["run_id"]
                run_url = chat_url + "/runs/" + run_id
                interrupted = api.get(run_url).raise_for_status().json()
                self.assertEqual(interrupted["status"], "interrupted")
                cached = interrupted["steps"]["skill"]["checkpoint"]["result"]
                self.assertEqual(cached["output"]["recent_tasks"], [])
                api.post("/api/tasks", json={"prompt": "Change the project after its snapshot"}).raise_for_status()
                api.post(skill + "/disable", json={"version": 1, "expected_generation": draft["generation"]}).raise_for_status()
                api.post(run_url + "/resume").raise_for_status()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    row = api.get(run_url).raise_for_status().json()
                    if row["status"] not in {"queued", "running"}:
                        break
                    time.sleep(.02)
                self.assertEqual(row["status"], "completed")
                self.assertEqual(row["result"]["skill"], cached)
                receipts = api.get(base + "/skills/receipts").raise_for_status().json()["items"]
                self.assertEqual([(r["receipt_id"], r["actor"]) for r in receipts], [(cached["receipt_id"], "workflow")])
                events = api.get(run_url + "/events").raise_for_status().json()
                self.assertEqual([r["detail"]["receipt_id"] for r in events if r["kind"] == "skill.completed"],
                                 [cached["receipt_id"]])
                logs = [r for r in api.get("/api/audit").raise_for_status().json() if r["action"] == "skill.run"]
                self.assertEqual(len(logs), 1)
                self.assertEqual((logs[0]["actor"], logs[0]["detail"]["run_id"], logs[0]["detail"]["receipt_id"]),
                                 ("workflow", run_id, cached["receipt_id"]))
                self.assertNotIn("recent_tasks", json.dumps(logs))
