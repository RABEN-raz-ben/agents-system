"""Project, revision and approval boundaries at the broker and operator API."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import create_app
from execution.broker import Broker
from execution.protocol import ExecutionError
from execution.sandbox import SandboxResult
from scripts.accept_development import FILES, WHEEL_FILENAME


class FixtureCache:
    def __init__(self):
        self.grants = set()

    def bundle(self, lock, rows):
        if not rows:
            return {}
        if lock not in self.grants:
            raise ExecutionError("approval_required", "Missing synthetic grant")
        return {WHEEL_FILENAME: b"fixture"}

    def acquire(self, lock, rows):
        self.grants.add(lock)
        return {"packages": rows, "lock_id": lock}


class JobFixture:
    image = "sha256:" + "1" * 64

    def __init__(self):
        self.wheels = []
        self.outcome = SandboxResult(0, "", "", {}, 3)

    def run_development(self, files, argv, **options):
        self.wheels.append(options.get("wheels"))
        return self.outcome

    run = run_development


class DevelopmentEnvironmentTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = FixtureCache()
        self.jobs = JobFixture()
        self.broker = Broker(self.root / "broker", self.jobs, None, development_cache=lambda _: self.cache)
        self.call("files.import", {"files": FILES})

    def call(self, name, args):
        return self.broker.dispatch("default", name, args)

    def pins(self):
        plan = self.call("environment.inspect", {})
        return {name: plan[name] for name in ("revision", "lock_id")}

    def test_invalid_request_stale_source_and_action_dead_ends_do_not_execute(self):
        pins = self.pins()
        with self.assertRaises(ExecutionError) as miss:
            self.call("environment.run", dict(pins, action="build"))
        self.assertEqual(miss.exception.code, "approval_required")
        self.call("environment.acquire", pins)
        for args in [dict(pins, action="build", argv=["npm", "install"]),
                     dict(pins, action="shell"), dict(pins, action="build", expect_text="unsuitable")]:
            with self.subTest(args=args), self.assertRaises((ExecutionError, ValidationError)):
                self.call("environment.run", args)
        self.call("files.write", {"path": "notes.md", "content": "operator revision", "expected_sha256": None})
        self.assertNotEqual(self.pins()["revision"], pins["revision"])
        self.assertEqual(self.pins()["lock_id"], pins["lock_id"])
        with self.assertRaises(ExecutionError) as stale:
            self.call("environment.run", dict(pins, action="build"))
        self.assertEqual(stale.exception.code, "conflict")
        self.assertEqual(self.jobs.wheels, [])

    def test_install_failure_and_zero_tests_have_distinct_receipts(self):
        pins = self.pins()
        self.call("environment.acquire", pins)
        self.jobs.outcome = SandboxResult(1, "", "private detail", {}, 3, failure_stage="dependency_install")
        row = self.call("environment.run", dict(pins, action="build"))
        self.assertFalse(row["ok"])
        self.assertNotIn("artifact", row)
        self.assertNotIn("private detail", str(row))
        self.assertEqual(row["steps"][0]["diagnostic"], "dependency_install_failed")
        self.jobs.outcome = SandboxResult(0, "", "-" * 70 + "\nRan 0 tests in 0.001s\n\nOK\n", {}, 3)
        row = self.call("environment.run", dict(pins, action="test"))
        self.assertFalse(row["ok"])
        self.assertEqual(row["steps"][0]["diagnostic"], "incomplete_tests")

    def test_named_worktree_uses_its_own_lock_and_ignores_unrelated_legacy_wheels(self):
        selected = {k: v.encode() for k, v in FILES.items()}
        primary = {"util.py": b"def twice(x):\n    return x * 2\n"}
        class Worktrees:
            def snapshot(self, *, worktree=None):
                return selected.copy() if worktree == "alternate" else primary.copy()
        class OldCache:
            def wheels(self):
                return {"legacy.whl": b"old"}
        self.broker.workspace_factory = lambda _: Worktrees()
        self.broker.dependencies = lambda _: OldCache()
        args = {"worktree": "alternate", "argv": ["python", "--version"]}
        self.assertEqual(self.call("engineering.inspect", {"worktree": "alternate"})["wheels"], [])
        with self.assertRaises(ExecutionError) as denied:
            self.call("terminal.run", args)
        self.assertEqual(denied.exception.code, "approval_required")
        view = self.call("engineering.inspect", {"worktree": "alternate"})["development"]
        self.cache.grants.add(view["lock_id"])
        self.call("terminal.run", args)
        self.assertEqual(self.jobs.wheels[-1], {WHEEL_FILENAME: b"fixture"})
        self.call("terminal.run", {"argv": ["python", "--version"]})
        self.assertEqual(self.jobs.wheels[-1], {"legacy.whl": b"old"})

    def test_api_denies_operator_and_stale_or_replayed_admin_approval(self):
        env = {"DATA_DIR": str(self.root / "app"), "OPERATOR_TOKEN": "o" * 40, "ADMIN_TOKEN": "a" * 40,
               "VIEWER_TOKEN": "v" * 40, "RELAY_EXECUTION_SOCKET": "/tmp/synthetic-unused.sock"}
        app = create_app(env)
        base = "/api/projects/default/engineering"
        args = self.pins()
        body = {"operation": "environment.acquire", "arguments": args}
        async def dispatch(project, operation, arguments):
            return self.broker.dispatch(project, operation, arguments)
        with TestClient(app) as client, patch.object(app.state.execution_broker, "call", side_effect=dispatch):
            def post(path, data, role):
                return client.post(base + path, json=data, headers={"Authorization": "Bearer " + env[role + "_TOKEN"]})
            self.assertEqual(post("/approval", body, "OPERATOR").status_code, 403)
            token = post("/approval", body, "ADMIN").json()["approval"]
            approved = dict(body, approval=token)
            self.assertEqual(post("/actions", approved, "OPERATOR").status_code, 403)
            self.assertTrue(post("/actions", approved, "ADMIN").json()["approved"])
            self.assertEqual(post("/actions", approved, "ADMIN").status_code, 403)
            approved["approval"] = post("/approval", body, "ADMIN").json()["approval"]
            self.call("files.write", {"path": "notes.md", "content": "changed", "expected_sha256": None})
            self.assertEqual(post("/actions", approved, "ADMIN").status_code, 409)
            self.assertEqual(post("/approval", body, "ADMIN").status_code, 409)
