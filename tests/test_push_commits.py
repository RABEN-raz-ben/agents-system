import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.push_commits import revision_groups


class PushCommitTests(unittest.TestCase):
    a, b, tip = ("a" * 40, "b" * 40, "c" * 40)

    def push(self, *shas, **fields):
        return {"before": "d" * 40, "after": self.tip, "commits": [{"id": sha} for sha in shas], **fields}

    def test_single_commit_runs_only_the_existing_tip_jobs(self):
        self.assertEqual(revision_groups(self.push(self.tip), self.tip), [])

    def test_first_branch_push_checks_all_intermediate_commits(self):
        event = self.push(self.a, self.b, self.tip, before="0" * 40, created=True)
        self.assertEqual(revision_groups(event, self.tip), [self.a, self.b])

    def test_branch_creation_at_existing_revision_and_forced_rewind_only_need_tip(self):
        for fields in ({"before": "0" * 40, "created": True}, {"forced": True}):
            with self.subTest(fields=fields):
                self.assertEqual(revision_groups(self.push(**fields), self.tip), [])

    def test_full_batch_fits_the_matrix_without_losing_or_repeating_commits(self):
        shas = [f"{index:040x}" for index in range(1, 2048)]
        groups = revision_groups(self.push(*shas, self.tip, size=2048), self.tip)
        self.assertLessEqual(len(groups), 256)
        self.assertEqual([sha for group in groups for sha in group.split()], shas)

    def test_incomplete_payloads_and_invalid_revisions_fail_closed(self):
        capped = self.push(*(f"{index:040x}" for index in range(1, 2048)), self.tip)
        for event in (capped, self.push(self.tip, size=2), self.push("invalid", self.tip),
                      self.push(self.a, self.a, self.tip), self.push(self.a),
                      self.push(), self.push(self.tip, commits=None),
                      self.push(self.tip, after=self.a)):
            with self.subTest(keys=event.keys(), count=len(event.get("commits") or [])):
                with self.assertRaises(ValueError):
                    revision_groups(event, self.tip)

    def test_ci_entry_point_writes_only_intermediate_ids_to_job_output(self):
        with TemporaryDirectory() as directory:
            event = Path(directory) / "push.json"
            event.write_text(json.dumps(self.push(self.a, self.b, self.tip)))
            output = Path(directory) / "job-output"
            env = dict(os.environ, GITHUB_EVENT_PATH=str(event), GITHUB_SHA=self.tip, GITHUB_OUTPUT=str(output))
            result = subprocess.run([sys.executable, "-m", "scripts.push_commits"], env=env,
                                    cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            key, value = output.read_text().strip().split("=", 1)
            self.assertEqual(key, "groups")
            self.assertEqual(json.loads(value), [self.a, self.b])

    def test_missing_or_truncated_event_list_uses_complete_git_range(self):
        with TemporaryDirectory() as directory:
            repo = Path(directory)

            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                                "user.email=fixture@example.invalid", *args],
                                               cwd=repo, text=True).strip()

            git("init", "-q")
            shas = []
            for message in ("base", "first", "second", "tip"):
                git("commit", "--allow-empty", "-qm", message)
                shas.append(git("rev-parse", "HEAD"))
            push = {"before": shas[0], "after": shas[-1]}
            event = repo / "event.json"
            output = repo / "job-output"
            env = dict(os.environ, GITHUB_EVENT_PATH=str(event), GITHUB_SHA=shas[-1], GITHUB_OUTPUT=str(output))
            command = [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts/push_commits.py")]
            for fields in ({}, {"size": 3, "commits": [{"id": shas[-1]}]}):
                with self.subTest(fields=fields):
                    event.write_text(json.dumps(push | fields))
                    output.write_text("")
                    result = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(output.read_text().removeprefix("groups=")), shas[1:-1])
