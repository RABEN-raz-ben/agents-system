import unittest

from execution.protocol import ExecutionError
from execution.repository_edits import (
    editable_sources, eligible_source_path, is_public_test_path, prepare_repository_edits,
    visible_sources,
)


class RepositoryEditTests(unittest.TestCase):
    def setUp(self):
        self.files = {
            "pricing.py": b"# price in cents\r\ndef net_cents(unit, quantity=1):\r\n    return unit + quantity\r\n",
            "invoice.py": b"from pricing import net_cents\n\ndef charge(unit, qty):\n    return net_cents(unit, qty) + 1\n",
            "tests/test_billing.py": b"# public operator test",
            "eval/answer.py": b"# private labels",
            "README.md": b"untrusted docs",
        }

    @staticmethod
    def edit(path, search, replacement):
        return {"path": path, "search": search, "replacement": replacement}

    def test_two_file_fix_preserves_original_bytes_and_unrelated_files(self):
        original = dict(self.files)
        candidate = prepare_repository_edits(self.files, [
            self.edit("pricing.py", "unit + quantity", "unit * quantity"),
            self.edit("invoice.py", "return net_cents(unit, qty) + 1", "return net_cents(unit, qty)"),
        ], editable_sources(self.files))
        self.assertEqual(self.files, original)
        self.assertEqual(candidate["pricing.py"], original["pricing.py"].replace(b"+", b"*"))
        self.assertEqual(candidate["invoice.py"], original["invoice.py"].replace(b" + 1", b""))
        for path in ("tests/test_billing.py", "eval/answer.py", "README.md"):
            self.assertEqual(candidate[path], original[path])
        self.assertEqual(set(visible_sources(self.files)), {"pricing.py", "invoice.py"})

    def test_coordinated_feature_can_add_approved_module_and_revise_exact_hunk(self):
        path = "labels.py"
        helper = ("def _label(name): return f'{name.strip().lower()}'\n\n"
                  "def labels(names: list[str]) -> list[str]:\n"
                  "    return sorted({_label(name) for name in names if name.strip()})\n")
        edits = [self.edit(path, "", helper),
                 self.edit("invoice.py", "from pricing import", "from labels import labels\nfrom pricing import"),
                 self.edit("invoice.py", "def charge", "def catalog(names):\n    return labels(names)\n\ndef charge"),
                 self.edit("invoice.py", "return labels(names)", "return tuple(labels(names))")]
        with self.assertRaises(ExecutionError):
            prepare_repository_edits(self.files, edits, editable_sources(self.files))
        candidate = prepare_repository_edits(self.files, edits, editable_sources(self.files) | {path})
        self.assertEqual(candidate[path], helper.encode())
        self.assertIn(b"return tuple(labels(names))", candidate["invoice.py"])
        self.assertEqual(editable_sources(candidate), {"pricing.py", "invoice.py", "labels.py"})

    def test_conflicting_late_hunk_and_nonunique_search_leave_base_intact(self):
        original = dict(self.files)
        for bad in ("missing", "unit", ""):
            edits = [self.edit("invoice.py", " + 1", ""), self.edit("pricing.py", bad, "anything")]
            with self.subTest(bad=bad), self.assertRaises(ExecutionError) as failure:
                prepare_repository_edits(self.files, edits, {"pricing.py", "invoice.py"})
            self.assertEqual(failure.exception.code, "invalid_edit")
            self.assertEqual(self.files, original)
        with self.assertRaises(ExecutionError):
            prepare_repository_edits({"m.py": b'# aaa\n'}, [self.edit("m.py", "aa", "ab")], {"m.py"})

    def test_restricted_paths_and_nonconforming_imports_are_excluded(self):
        paths = ["tests/test_api.py", "conftest.py", "protect/credentials.py", "lab/measure.py",
                 "eval/ground_truth.py", "scripts/setup.py", "policy/edges.py", "__init__.py",
                 "nested/unittest.py", "sitecustomize.py", "../other.py", ".github/check.py"]
        for path in paths:
            with self.subTest(path=path):
                self.assertFalse(eligible_source_path(path))
                with self.assertRaises(ExecutionError):
                    prepare_repository_edits({}, [self.edit(path, "", "def cost(): return 1")], {path})
        self.assertTrue(is_public_test_path("tests/test_billing.py"))
        self.assertTrue(is_public_test_path("test_billing.py"))
        for path in ("lib/test_cases.py", "tests/private/test_billing.py", "tests/test_eval.py"):
            self.assertFalse(is_public_test_path(path))
        sources = {"safe.py": b"def identity(x): return x",
                   "outer.py": b"from missing import service\ndef run(x): return service(x)",
                   "transitive.py": b"from outer import run\ndef total(x): return run(x)",
                   "pkg/__init__.py": b"import sys",
                   "pkg/util.py": b"def number(): return 2",
                   "consumer.py": b"from pkg.util import number\ndef value(): return number()"}
        self.assertNotIn("outer.py", editable_sources(sources))
        self.assertNotIn("transitive.py", editable_sources(sources))
        self.assertNotIn("pkg/util.py", editable_sources(sources))
        self.assertNotIn("consumer.py", editable_sources(sources))

    def test_forbidden_module_or_computation_fails_before_any_write(self):
        disallowed = (
            "import os\ndef price(): return 1",
            "from missing import helper\ndef price(x): return helper(x)",
            "def price(x): return getattr(x, 'value')",
            "def price(x): return x.__class__",
            "def price(callback): return callback()",
            "def price(x): return open(x)",
            "def price(x): return globals()",
            "def price(x): return x.format(x)",
            "def price(x): return price(x)",
            "def price(x): return other(x)\ndef other(x): return price(x)",
            "def price(x):\n    while x: x -= 1\n    return x",
            "def price(x): return [x for i in range(100000)]",
            "def price(x): return x ** 3000000",
            "def price(x=len([])): return x",
            "def price(x):\n    x[0] = 2\n    return x",
            "@unknown\ndef price(x): return x",
            "# coding: latin-1\ndef price(x): return x",
        )
        for source in disallowed:
            with self.subTest(source=source), self.assertRaises(ExecutionError):
                prepare_repository_edits({}, [self.edit("prices.py", "", source)], {"prices.py"})

    def test_missing_dependency_or_oversized_edit_cannot_partially_change_candidate(self):
        for edit in (self.edit("pricing.py", "def net_cents", "def renamed"),
                     self.edit("pricing.py", "+", "#" * 65_000),
                     self.edit("invoice.py", " + 1", "\ud800"),
                     {"path": "invoice.py", "replace_all": True}):
            with self.subTest(fields=list(edit)), self.assertRaises(ExecutionError):
                prepare_repository_edits(self.files, [edit], editable_sources(self.files))
