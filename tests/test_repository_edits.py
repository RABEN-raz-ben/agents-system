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


class ExtendedLanguageEditTests(unittest.TestCase):
    def test_data_class_methods_and_added_regression_preserve_operator_tests(self):
        source = ("class Price:\n    def __init__(self, amount: int):\n        self.amount = amount\n"
                  "    def total(self, quantity: int) -> int:\n        return self.amount + quantity\n")
        files = {"price.py": source.encode(), "test_original.py": b"# operator-owned",
                 "billing.py": b"def charge(unit, quantity): return unit * quantity\n"}
        added = ("import unittest\nfrom billing import charge\nclass BillingTests(unittest.TestCase):\n"
                 "    def test_zero(self):\n        self.assertEqual(charge(12, 0), 0)\n")
        scoped = {"price.py", "test_examples.py"}
        edits = [{"path": "price.py", "search": "self.amount +", "replacement": "self.amount *"},
                 {"path": "test_examples.py", "search": "", "replacement": added}]
        result = prepare_repository_edits(files, edits, scoped)
        self.assertEqual(result["test_original.py"], files["test_original.py"])
        self.assertEqual(result["test_examples.py"], added.encode())
        self.assertIn("price.py", editable_sources(result))
        for bad in (added.replace("self.assertEqual", "self.skipTest"), added.replace("0), 0)", "0), open('answer'))"),
                    added.replace("import unittest", "import os"), added.replace("self):", "self=unittest):")):
            with self.subTest(bad=bad), self.assertRaises(ExecutionError):
                prepare_repository_edits(files, [{**edits[1], "replacement": bad}], scoped)
        with self.assertRaises(ExecutionError):
            prepare_repository_edits(result, [{**edits[1], "search": "12", "replacement": "13"}], scoped)

    def test_class_hooks_decorators_and_unreviewed_attributes_are_denied(self):
        source = ("class Price:\n    def __init__(self, n): self.n = n\n"
                  "    def total(self): return self.n\n")
        for bad in (source.replace("class Price:", "class Price(dict):"),
                    source.replace("def total", "def __getattr__"),
                    source.replace("return self.n", "return self.__dict__"),
                    source.replace("self.n = n", "self.n = open('file')"),
                    source.replace("class Price", "@staticmethod\nclass Price")):
            self.assertNotIn("price.py", editable_sources({"price.py": bad.encode()}))


class FrameworkFunctionTests(unittest.TestCase):
    def setUp(self):
        from execution.framework_profile import FrameworkBehavior
        self.profile = FrameworkBehavior(path="items/core.py", symbol="charge", cases=[
            {"args":[2], "expected":4}, {"args":[0], "expected":0}])
        self.original = b"import math\n\ndef untouched(x): return math.floor(x)\n\ndef charge(x: int) -> int:\n    return x + 2\n"

    def test_all_surrounding_bytes_and_the_signature_stay_pinned(self):
        valid = self.original.replace(b"x + 2", b"x * 2")
        self.profile.validate(self.original, valid)
        for bad in [valid.replace(b"math.floor", b"math.ceil"), valid.replace(b"x: int", b"x: str"),
                    valid.replace(b"x * 2", b"untouched(x)"), valid.replace(b"x * 2", b"open('state')"),
                    valid + b"print(123)\n", valid.replace(b"x * 2", b"x.encode('custom-codec')")]:
            with self.subTest(bad=bad), self.assertRaises(ExecutionError):
                self.profile.validate(self.original, bad)

    def test_protected_grade_requires_exact_scalar_types_full_rows_and_success(self):
        from types import SimpleNamespace
        for stdout, status in [("[4,0]",0), ("[4,false]",0), ("[4]",0), ("[4,0]",1), ("message\n[4,0]",0)]:
            self.assertEqual(self.profile.grade(SimpleNamespace(stdout=stdout, exit_code=status)),
                             stdout == "[4,0]" and status == 0)
