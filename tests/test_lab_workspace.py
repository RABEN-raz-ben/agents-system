"""Verify the exact candidate boundary and exercise OCI when explicitly configured."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from execution.sandbox import ContainerSandbox, SandboxResult
from lab.workspace import CandidateWorkspace, draft_review, verify_retrieval


CASES = [{"id": "pointed", "query": "חִיפּוּשׂ",
          "documents": [{"id": "notes", "title": "חיפוש", "content": "רשומות"}]}]


def make_source(root):
    repo = root / "source"
    repo.mkdir()
    settings = ["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo)]
    subprocess.run([*settings, "init", "--template="], check=True, capture_output=True)
    (repo / "memory").mkdir()
    fixture = Path(__file__).resolve().parent.parent / "memory" / "retrieval.py"
    baseline = fixture.read_bytes()
    (repo / "memory/retrieval.py").write_bytes(baseline)
    (repo / "separate.py").write_text("EXACT = 4\n")
    subprocess.run([*settings, "add", "memory/retrieval.py", "separate.py"], check=True, capture_output=True)
    subprocess.run([*settings, "-c", "user.name=Lab test", "-c", "user.email=lab@example.invalid",
                    "-c", "commit.gpgSign=false", "commit", "-m", "Reviewed"], check=True, capture_output=True)
    head = subprocess.check_output([*settings, "rev-parse", "HEAD"], text=True).strip()
    return repo, head, baseline


class WorkspaceTests(unittest.TestCase):
    def test_candidate_replaces_only_reviewed_path_in_independent_git_directory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, commit, baseline = make_source(root)
            (repo / "local.env").write_text("TEST_SENTINEL")
            (repo / "separate.py").write_text("EXACT = 8\n")
            workspace = CandidateWorkspace(repo, commit, root / "lab")
            self.assertEqual(workspace.baseline(), baseline)
            with workspace.prepare(baseline + b"\n# Safe local change.\n") as candidate:
                worktree = candidate.worktree
                self.assertEqual((worktree / "separate.py").read_text(), "EXACT = 4\n")
                self.assertFalse((worktree / "local.env").exists())
                self.assertIn(b"diff --git a/memory/retrieval.py b/memory/retrieval.py", candidate.patch)
                self.assertNotIn(b"separate.py", candidate.patch)
                self.assertNotEqual(candidate.receipt()["baseline_sha256"], candidate.receipt()["candidate_sha256"])
                self.assertIn("Revert", draft_review(candidate, {"score": 1}))
                self.assertEqual(list((repo / ".git").glob("worktrees/*")), [])
            self.assertFalse(worktree.exists())
            self.assertEqual((repo / "memory/retrieval.py").read_bytes(), baseline)
            self.assertEqual((repo / "separate.py").read_text(), "EXACT = 8\n")

    def test_only_immutable_revision_and_bounded_source_are_accepted(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, commit, baseline = make_source(root)
            for invalid in ("HEAD", "--help", ""):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    CandidateWorkspace(repo, invalid, root / "lab")
            workspace = CandidateWorkspace(repo, commit, root / "lab")
            for invalid in (baseline, b"x\0y", b"x" * 32_001, b"x=\n"):
                with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                    with workspace.prepare(invalid):
                        self.fail("Invalid input entered a candidate worktree")

    def test_verifier_enforces_input_and_candidate_observation_schema(self):
        class Fixture:
            def run(self, snapshot, args, *, artifacts, timeout):
                self.snapshot = snapshot
                return SandboxResult(0, "", "", {"rankings.json": self.answer}, 3)

        fixture = Fixture()
        fixture.answer = b'{"pointed":["notes"]}'
        result = verify_retrieval(fixture, b"x = 1\n", CASES)
        self.assertEqual(result["rankings"], {"pointed": ["notes"]})
        observed = json.loads(fixture.snapshot["observations.json"])
        self.assertEqual(observed, CASES)
        self.assertEqual(set(fixture.snapshot), {"candidate.py", "observations.json", "runner.py"})
        with self.assertRaises(ValueError):
            verify_retrieval(fixture, b"x = 1\n", [{**CASES[0], "expected": ["notes"]}])
        for outcome in (b'{"pointed":["secret"]}', b'{"pointed":["notes","notes"]}',
                        b'{"pointed":[],"pointed":[]}', b'{"another":["notes"]}'):
            fixture.answer = outcome
            with self.subTest(outcome=outcome), self.assertRaises(ValueError):
                verify_retrieval(fixture, b"x = 1\n", CASES)

    @unittest.skipUnless(os.environ.get("RELAY_LAB_TEST_IMAGE"), "Requires an explicitly supplied local OCI image")
    def test_actual_isolated_retrieval(self):
        source = (Path(__file__).resolve().parent.parent / "memory/retrieval.py").read_bytes()
        sandbox = ContainerSandbox(image=os.environ["RELAY_LAB_TEST_IMAGE"], profile="python",
                                   socket_path=os.getenv("RELAY_TEST_DOCKER_SOCKET"))
        result = verify_retrieval(sandbox, source, [
            {"id": "clear", "query": "רשומות", "documents": CASES[0]["documents"]},
        ])
        self.assertEqual(result["rankings"], {"clear": ["notes"]})
        self.assertGreater(result["duration_ms"], 0)
