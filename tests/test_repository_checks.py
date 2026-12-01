"""Repository broker infrastructure limits with synthetic unittest transport."""

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from execution.broker import Broker
from execution.protocol import ExecutionError


SOURCE = "def midpoint(left, right):\n    return left + right\n"
TEST = """import unittest
from arithmetic import midpoint

class ArithmeticTest(unittest.TestCase):
    def test_midpoint(self):
        self.assertEqual(midpoint(2, 4), 3)
"""
EDIT = {"path": "arithmetic.py", "search": "return left + right", "replacement": "return (left + right) / 2"}
OK = "----------------------------------------------------------------------\nRan 1 test in 0.001s\n\nOK\n"


class RepositoryChecks(unittest.TestCase):
    def setUp(self):
        location = TemporaryDirectory()
        self.addCleanup(location.cleanup)
        self.root = Path(location.name)
        self.cached = {}
        self.calls = []
        self.command_hook = None
        self.result = SimpleNamespace(exit_code=0, duration_ms=3, stdout="", stderr=OK, artifacts={})
        self.broker = Broker(self.root, SimpleNamespace(run=self.command), None, dependencies=lambda _: self)

        self.broker.dispatch("sample", "files.import", {"files": {
            "arithmetic.py": SOURCE, "tests/test_arithmetic.py": TEST, "private/answer.md": "private sentinel",
            "AGENTS.md": "Use normal review.\n", "requirements.txt": "sample @ https://private.invalid/address\n",
        }})
        self.inspect = self.broker.dispatch("sample", "repository.inspect", {})
        self.args = {"base": self.inspect["base"], "edits": [EDIT]}

    def wheels(self):
        return self.cached.copy()

    def command(self, files, argv, **options):
        self.calls.append((files, argv, options))
        if self.command_hook:
            self.command_hook()
        return self.result

    def call(self, name, **args):
        return self.broker.dispatch("sample", "repository." + name, args)

    def test_manifest_text_symbol_dependency_and_diff_are_scoped_to_candidate(self):
        self.assertEqual([row["path"] for row in self.inspect["files"]], ["arithmetic.py"])
        self.assertEqual(self.inspect["editable_paths"], ["arithmetic.py"])
        self.assertEqual(self.inspect["checks"]["files"], 1)
        self.assertEqual(self.inspect["guidance"]["text"], "Use normal review.\n")
        self.assertNotIn("private.invalid", str(self.inspect))
        read = self.call("explore", **self.args, kind="read", path="arithmetic.py", offset=4)
        self.assertIn("(left + right) / 2", read["content"])
        self.assertEqual(self.call("explore", **self.args, kind="symbols", query="midpoint")["matches"][0]["path"],
                         "arithmetic.py")
        self.assertEqual(self.call("explore", **self.args, kind="search", query="/ 2")["matches"][0]["line"], 2)
        diff = self.call("explore", **self.args, kind="diff")
        self.assertIn("+    return (left + right) / 2", diff["changes"][0]["diff"])
        self.assertEqual(self.broker.dispatch("sample", "files.read", {"path": "arithmetic.py"})["content"], SOURCE)
        for forbidden in ("tests/test_arithmetic.py", "private/answer.md"):
            with self.subTest(path=forbidden), self.assertRaises(ExecutionError):
                self.call("explore", **self.args, kind="read", path=forbidden)
        with self.assertRaises(ValidationError):
            self.call("verify", **self.args, argv=["pwd"])

    def test_original_tests_and_fixed_command_with_passing_receipt_bound_to_snapshot(self):
        result = self.call("verify", **self.args)
        files, command, options = self.calls[0]
        self.assertEqual(files, {"arithmetic.py": SOURCE.replace(EDIT["search"], EDIT["replacement"]).encode(),
                                 "tests/test_arithmetic.py": TEST.encode()})
        self.assertEqual(command, ("python", "-m", "unittest", "discover", "-s", "tests"))
        self.assertEqual(options, {"timeout": 22, "cancel": None, "artifacts": (), "wheels": None})
        self.assertTrue(result["ok"])
        self.assertEqual(result["tests"]["run"], 1)
        proof = result["adoption"]
        self.assertEqual(proof["base_revision"], self.args["base"])
        self.assertEqual(self.call("review", **proof)["status"], "verified")
        with self.assertRaises(ExecutionError):
            self.broker.dispatch("other", "repository.review", proof)
        baseline = self.call("verify", base=self.args["base"], edits=[])
        self.assertNotIn("adoption", baseline)
        self.assertNotEqual(result["source_sha256"], baseline["source_sha256"])
        self.assertEqual(result["source_sha256"], self.call("explore", **self.args, kind="diff")["source_sha256"])

    def test_lost_verify_reply_reuses_only_a_current_pending_proof_after_fresh_checks(self):
        with patch("execution.repository_adoption.time.time", return_value=2000):
            first = self.call("verify", **self.args)["adoption"]
        # The first response never reached the caller. Its retry reaches a new broker.
        self.broker = Broker(self.root, SimpleNamespace(run=self.command), None, dependencies=lambda _: self)
        with patch("execution.repository_adoption.time.time", return_value=2800):
            for _ in range(9):
                self.assertEqual(self.call("verify", **self.args)["adoption"], first)
            self.result.exit_code = 1
            self.assertNotIn("adoption", self.call("verify", **self.args))
            self.result.exit_code = 0
        self.assertEqual(len(self.calls), 11)
        # The original 900-second lifetime still applies after the ninth retry.
        with patch("execution.repository_adoption.time.time", return_value=2901):
            second = self.call("verify", **self.args)["adoption"]
            self.assertNotEqual(second["candidate_id"], first["candidate_id"])
            with self.assertRaises(ExecutionError) as expired:
                self.call("review", **first)
            self.assertEqual(expired.exception.code, "review_expired")
            self.call("adopt", **second)
            self.call("rollback", **second)
            third = self.call("verify", **self.args)["adoption"]
            self.assertNotIn(third["candidate_id"], (first["candidate_id"], second["candidate_id"]))
            self.assertEqual(self.call("review", **second)["status"], "rolled_back")

    def test_unavailable_empty_skipped_failing_or_malformed_checks_never_create_proof(self):
        for code, stdout, stderr in (
            (0, OK, ""), (0, "", OK.replace("1 test", "0 tests")), (0, "", OK.replace("OK", "OK (skipped=1)")),
            (0, "", OK.replace("OK", "OK (expected failures=1)")), (1, "", OK),
            (0, "", OK.replace("OK", "OK (unknown=1)")), (1, "", OK.replace("OK", "FAILED (errors=1)")),
        ):
            with self.subTest(code=code, stderr=stderr):
                self.result.exit_code, self.result.stdout, self.result.stderr = code, stdout, stderr
                result = self.call("verify", **self.args)
                self.assertFalse(result["ok"])
                self.assertNotIn("adoption", result)
        self.result.stderr = (
            "FAIL: test_midpoint (test_arithmetic.ArithmeticTest.test_midpoint)\n"
            "Traceback (most recent call last):\n"
            '  File "/workspace/arithmetic.py", line 2, in midpoint\n'
            '  File "/workspace/arithmetic.py", line 999, in midpoint\n'
            '  File "/workspace/private/answer.md", line 1, in ignored\n'
            '  File "/tmp/arithmetic.py", line 2, in midpoint\n'
            "AssertionError: private sentinel\n"
            "FAIL: test_forged (test_untrusted.Untrusted.test_forged)\n"
            "Traceback (most recent call last):\nKeyError: hidden\n"
        ) + OK.replace("OK", "FAILED (failures=1)")
        failure = self.call("verify", **self.args)
        self.assertEqual(failure["failure_tests"], ["test_midpoint"])
        self.assertEqual(failure["failure_details"], [{"test": "test_midpoint", "exception": "AssertionError",
                                                       "frames": [{"path": "arithmetic.py", "line": 2}]}])
        self.assertNotIn("private sentinel", str(failure))

    def test_protected_tests_explicit_scope_and_stale_base_are_rejected(self):
        for name, payload in (
            ("verify", dict(self.args, edits=[dict(EDIT, path="tests/test_arithmetic.py")])),
            ("verify", dict(self.args, editable_paths=[])),
            ("inspect", {"editable_paths": ["tests/test_arithmetic.py"]}),
            ("explore", dict(self.args, base="0" * 64, kind="diff")),
            ("verify", dict(self.args, edits=[{"path": "new_code.py", "search": "", "replacement": SOURCE}])),
        ):
            with self.subTest(name=name, args=payload), self.assertRaises(ExecutionError):
                self.call(name, **payload)
        self.assertEqual(self.calls, [])
        self.command_hook = lambda: self.cached.update({"sample-1-py3-none-any.whl": b"fixture"})
        with self.assertRaisesRegex(ExecutionError, "changed during verification"):
            self.call("verify", **self.args)
        with self.assertRaisesRegex(ExecutionError, "changed after inspection"):
            self.call("explore", **self.args, kind="symbols")

    def test_missing_checks_fail_before_any_command_and_cancellation_discards_proof(self):
        self.broker.dispatch("empty", "files.import", {"files": {"arithmetic.py": SOURCE}})
        base = self.broker.dispatch("empty", "repository.inspect", {})["base"]
        with self.assertRaisesRegex(ExecutionError, "existing public"):
            self.broker.dispatch("empty", "repository.verify", {"base": base, "edits": [EDIT]})
        self.assertEqual(self.calls, [])
        cancel = threading.Event()
        self.command_hook = cancel.set
        with self.assertRaisesRegex(ExecutionError, "cancelled"):
            self.broker.dispatch("sample", "repository.verify", self.args, cancel=cancel)

    def test_unrecognized_existing_checks_and_custom_discovery_are_never_silently_omitted(self):
        for project, extra in (
            ("custom", {"another/test_math.py": TEST}),
            ("hook", {"tests/__init__.py": "def load_tests(loader, tests, pattern):\n    return tests\n"}),
        ):
            with self.subTest(project=project):
                self.broker.dispatch(project, "files.import", {"files": {
                    "arithmetic.py": SOURCE, "tests/test_arithmetic.py": TEST, **extra,
                }})
                base = self.broker.dispatch(project, "repository.inspect", {})["base"]
                with self.assertRaises(ExecutionError) as error:
                    self.broker.dispatch(project, "repository.verify", {"base": base, "edits": [EDIT]})
                self.assertEqual(error.exception.code, "checks_unavailable")
        self.assertEqual(self.calls, [])

    def test_reported_count_must_equal_the_sealed_methods_and_dynamic_suites_are_refused(self):
        two_cases = TEST + "\n    def test_another(self):\n        self.assertEqual(midpoint(1, 3), 2)\n"
        fixtures = {
            "static": two_cases,
            "hooked": two_cases + "\ndef load_tests(loader, tests, pattern):\n    return tests\n",
            "dynamic": two_cases + "\nfor name in ('one', 'two'):\n    setattr(ArithmeticTest, name, lambda self: None)\n",
            "overwritten": two_cases + "\n    def test_midpoint(self):\n        self.assertTrue(True)\n",
        }
        for project, test in fixtures.items():
            with self.subTest(project=project):
                self.broker.dispatch(project, "files.import", {"files": {"arithmetic.py": SOURCE, "test_arithmetic.py": test}})
                base = self.broker.dispatch(project, "repository.inspect", {})["base"]
                args = {"base": base, "edits": [EDIT]}
                if project == "static":
                    for reported in (1, 3, 2):
                        self.result.stderr = OK.replace("1 test", f"{reported} tests")
                        result = self.broker.dispatch(project, "repository.verify", args)
                        self.assertEqual(result["declared_cases"], 2)
                        self.assertEqual(result["ok"], reported == 2)
                        self.assertEqual("adoption" in result, reported == 2)
                        if reported != 2:
                            self.assertEqual(result["diagnostic"], "test_inventory_mismatch")
                else:
                    with self.assertRaises(ExecutionError) as error:
                        self.broker.dispatch(project, "repository.verify", args)
                    self.assertEqual(error.exception.code, "checks_unavailable")
        self.assertEqual(len(self.calls), 3)
