"""Approval, durability and revision checks on disposable repository source."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
import json
import subprocess
import sys
import unittest

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.engineering import Action, challenge
from execution.protocol import ExecutionError, source_revision
from execution.workspace import ProjectWorkspace


class RepositoryAdoptionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = ProjectWorkspace(self.root)
        self.workspace.invoke("files.import", {"files": {"app.py": "old\n", "untracked.txt": "owner\n"}})
        self.base = self.workspace.snapshot()
        self.files = {**self.base, "app.py": b"new\n", "package/inner/part.py": b"part\n"}
        self.wheels = {"approved.whl": b"synthetic"}
        self.request = self.proof("1", self.base, self.files)
        self.workspace.remember_verified(self.request, self.files, self.wheels)

    def proof(self, key, before, after):
        return {"candidate_id": key * 32, "base_revision": source_revision(before, self.wheels),
                "candidate_revision": source_revision(after, self.wheels)}

    def test_review_adopt_idempotent_restart_and_rollback_preserve_private_and_git_state(self):
        (self.workspace.tree / "untracked.txt").unlink()
        self.workspace.invoke("git.commit", {"message": "Baseline"})
        (self.workspace.tree / "untracked.txt").write_text("owner\n")
        self.workspace.invoke("git.worktree", {"name": "other"})
        repo_pointer = (self.workspace.tree / ".git").read_bytes()
        (self.workspace.tree / ".env").write_text("local private fixture")
        (self.workspace.tree / "hidden-link").symlink_to(".env")
        self.workspace = ProjectWorkspace(self.root)
        review = self.workspace.review_verified(self.request, None, self.wheels)
        self.assertEqual(review["status"], "verified")
        self.assertFalse(review["truncated"])
        self.assertIn("+new", review["diff"])
        self.assertEqual(self.workspace.snapshot(), self.base)
        receipt = self.workspace.adopt_verified(self.request, self.files, self.wheels)
        self.assertEqual(receipt, {**self.request, "status": "adopted"})
        restarted = ProjectWorkspace(self.root)
        self.assertEqual(restarted.adopt_verified(self.request, None, self.wheels), receipt)
        self.assertEqual(restarted.snapshot(), self.files)
        self.assertEqual(restarted.snapshot(worktree="other"), {"app.py": self.base["app.py"]})
        self.assertEqual(restarted.review_verified(self.request, None, self.wheels)["diff"], review["diff"])
        rolled = restarted.rollback_verified(self.request, self.wheels)
        self.assertEqual(rolled, {**self.request, "status": "rolled_back"})
        self.assertEqual(restarted.rollback_verified(self.request, self.wheels), rolled)
        self.assertEqual(restarted.snapshot(), self.base)
        self.assertFalse((restarted.tree / "package").exists())
        self.assertEqual((restarted.tree / ".git").read_bytes(), repo_pointer)
        self.assertEqual((restarted.tree / ".env").read_text(), "local private fixture")
        self.assertTrue((restarted.tree / "hidden-link").is_symlink())
        with self.assertRaises(ExecutionError):
            restarted.adopt_verified(self.request, self.files, self.wheels)

    def test_stale_dependencies_source_and_expired_tickets_fail_before_writes(self):
        with self.assertRaises(ExecutionError):
            self.workspace.adopt_verified(dict(self.request, candidate_id="0" * 32), None, self.wheels)
        with self.assertRaises(ExecutionError):
            self.workspace.adopt_verified(self.request, self.files, {"approved.whl": b"changed"})
        changed = self.workspace.tree / "untracked.txt"
        changed.write_text("unrelated user change")
        with self.assertRaises(ExecutionError):
            self.workspace.adopt_verified(self.request, self.files, self.wheels)
        self.assertEqual((self.workspace.tree / "app.py").read_bytes(), self.base["app.py"])
        self.assertEqual(changed.read_text(), "unrelated user change")

    def test_expired_durable_proof_cannot_mutate_source(self):
        restarted = ProjectWorkspace(self.root)
        with patch("execution.repository_adoption.time.time", return_value=10**11):
            with self.assertRaises(ExecutionError) as expired:
                restarted.adopt_verified(self.request, self.files, self.wheels)
        self.assertEqual(expired.exception.code, "review_expired")
        self.assertEqual(restarted.snapshot(), self.base)

    def test_competing_read_and_write_see_no_partial_source(self):
        started, proceed = Event(), Event()
        publish = self.workspace.adoptions._publish_file

        def pause_after_file(*args):
            publish(*args)
            started.set()
            if not proceed.wait(5):
                raise TimeoutError("Test writer did not resume")

        other = ProjectWorkspace(self.root)
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(
            self.workspace.adoptions, "_publish_file", side_effect=pause_after_file
        ):
            first = pool.submit(self.workspace.adopt_verified, self.request, None, self.wheels)
            try:
                self.assertTrue(started.wait(3))
                with self.assertRaisesRegex(ValueError, "busy"):
                    other.snapshot()
                with self.assertRaisesRegex(ValueError, "busy"):
                    other.adopt_verified(self.request, None, self.wheels)
            finally:
                proceed.set()
            self.assertEqual(first.result(timeout=5)["status"], "adopted")
        self.assertEqual(other.snapshot(), self.files)
        self.assertEqual(other.adopt_verified(self.request, None, self.wheels)["status"], "adopted")

    def test_latest_revision_allows_followup_and_rollback_refuses_user_edits(self):
        self.workspace.adopt_verified(self.request, self.files, self.wheels)
        next_files = {**self.files, "app.py": b"second\n"}
        next_request = self.proof("2", self.files, next_files)
        self.workspace.remember_verified(next_request, next_files, self.wheels)
        self.workspace.adopt_verified(next_request, next_files, self.wheels)
        with self.assertRaises(ExecutionError):
            self.workspace.rollback_verified(self.request, self.wheels)
        user_file = self.workspace.tree / "untracked.txt"
        user_file.write_bytes(b"new edit")
        with self.assertRaises(ExecutionError):
            self.workspace.rollback_verified(next_request, self.wheels)
        self.assertEqual(self.workspace.snapshot(), {**next_files, "untracked.txt": b"new edit"})
        user_file.write_bytes(self.base["untracked.txt"])
        self.workspace.rollback_verified(next_request, self.wheels)
        self.assertEqual(self.workspace.snapshot(), self.files)
        self.workspace.rollback_verified(self.request, self.wheels)
        self.assertEqual(self.workspace.snapshot(), self.base)

    def test_interrupted_adoption_and_rollback_recover_before_next_read(self):
        crash_after_one_file = """
import json, os, sys
from execution.workspace import ProjectWorkspace
workspace = ProjectWorkspace(sys.argv[1])
publish = workspace.adoptions._publish_file
def publish_then_exit(*args):
    publish(*args)
    os._exit(79)
workspace.adoptions._publish_file = publish_then_exit
request = json.loads(sys.argv[2])
wheels = {"approved.whl": b"synthetic"}
if sys.argv[3] == "adopt":
    workspace.adopt_verified(request, None, wheels)
else:
    workspace.rollback_verified(request, wheels)
"""
        for action, expected in (("adopt", self.files), ("rollback", self.base)):
            proc = subprocess.run([sys.executable, "-c", crash_after_one_file, str(self.root),
                                   json.dumps(self.request), action], timeout=10, check=False)
            self.assertEqual(proc.returncode, 79)
            self.workspace = ProjectWorkspace(self.root)
            self.assertEqual(self.workspace.snapshot(), expected)
        self.assertEqual(self.workspace.review_verified(self.request, None, self.wheels)["status"], "rolled_back")

    def test_review_rejects_shortened_diff_and_hidden_path_collision(self):
        enormous = {**self.base, "large.py": b"x" * 35000}
        request = self.proof("2", self.base, enormous)
        self.workspace.remember_verified(request, enormous, self.wheels)
        self.assertTrue(self.workspace.review_verified(request, enormous, self.wheels)["truncated"])
        with self.assertRaises(ExecutionError):
            self.workspace.adopt_verified(request, enormous, self.wheels)
        (self.workspace.tree / "package").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ExecutionError):
            self.workspace.adopt_verified(self.request, self.files, self.wheels)
        self.assertEqual(self.workspace.snapshot(), self.base)

    def test_api_requires_admin_issued_exact_single_use_approval(self):
        env = {"DATA_DIR": str(self.root / "app"), "OPERATOR_TOKEN": "o" * 40, "ADMIN_TOKEN": "a" * 40,
               "VIEWER_TOKEN": "v" * 40, "RELAY_EXECUTION_SOCKET": "/tmp/synthetic-unused.sock"}
        app = create_app(env)
        roles = {name: {"Authorization": "Bearer " + env[name + "_TOKEN"]} for name in ("OPERATOR", "ADMIN")}
        path = "/api/projects/default/engineering"
        action = {"operation": "repository.adopt", "arguments": self.request}

        async def dispatch(project, operation, args):
            if operation == "repository.review":
                return self.workspace.review_verified(args, self.files, self.wheels)
            if operation == "repository.adopt":
                return self.workspace.adopt_verified(args, self.files, self.wheels)
            raise AssertionError(operation)
        with TestClient(app) as client, patch.object(app.state.execution_broker, "call", side_effect=dispatch):
            def post(endpoint, body, role="ADMIN"):
                return client.post(path + endpoint, headers=roles[role], json=body)
            self.assertEqual(post("/approval", action, "OPERATOR").status_code, 403)
            forged = challenge("default", Action(**action))
            self.assertEqual(post("/actions", {**action, "approval": forged}).status_code, 403)
            issued = post("/approval", action).json()
            self.assertEqual(issued["review"]["status"], "verified")
            approved = {**action, "approval": issued["approval"]}
            self.assertEqual(post("/actions", approved, "OPERATOR").status_code, 403)
            self.assertEqual(post("/actions", {**approved, "operation": "repository.rollback"}).status_code, 403)
            approved["approval"] = post("/approval", action).json()["approval"]
            self.assertEqual(post("/actions", approved).json()["status"], "adopted")
            self.assertEqual(post("/actions", approved).status_code, 403)
            approved["approval"] = post("/approval", action).json()["approval"]
            self.assertEqual(post("/actions", approved).json()["status"], "adopted")
