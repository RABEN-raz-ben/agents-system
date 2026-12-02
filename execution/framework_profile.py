"""Operator-owned, revision-pinned function repair and private behavioral expectations."""

import ast
import copy
import json
from pathlib import PurePosixPath
import re
import symtable
from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from .protocol import ExecutionError, Strict
from .repository_edits import BUILTINS, MAX_MODULE_BYTES, MAX_NODES, Module, _inspect_function, eligible_source_path, is_public_test_path, node_test_path, validate_added_python_test


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


class BehaviorCase(Strict):
    args: list[JsonValue] = Field(max_length=8)
    expected: JsonValue


class FrameworkBehavior(Strict):
    path: Annotated[str, Field(min_length=1, max_length=180)]
    symbol: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
    cases: list[BehaviorCase] = Field(min_length=2, max_length=12)
    new_tests: list[str] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def validate_surface(self):
        if (not eligible_source_path(self.path) or PurePosixPath(self.path).suffix not in {".py", ".js", ".mjs", ".ts"}
                or "__" in self.symbol or len(encoded(self.cases_data())) > 8192
                or len({encoded(case.args) for case in self.cases}) != len(self.cases)
                or len(set(self.new_tests)) != len(self.new_tests)
                or any(not (node_test_path(name) if self.node else is_public_test_path(name)) for name in self.new_tests)):
            raise ValueError("Select a supported source function and distinct bounded JSON arguments")
        return self

    @property
    def node(self):
        return self.path.endswith((".js", ".mjs", ".ts"))

    def cases_data(self):
        return [case.model_dump() for case in self.cases]

    def public(self):
        return {"path": self.path, "symbol": self.symbol, "new_test_paths": self.new_tests, "protected_checks": True}

    def grade(self, result):
        def unique(pairs):
            value = dict(pairs)
            if len(value) != len(pairs):
                raise ValueError("duplicate output fields")
            return value

        try:
            if result.exit_code != 0 or len(result.stdout) > 16384:
                return False
            rows = json.loads(result.stdout, object_pairs_hook=unique)
            return encoded(rows) == encoded([case.expected for case in self.cases])
        except (TypeError, ValueError, UnicodeError, RecursionError):
            return False

    def added_cases(self, path, content, candidate, sandbox, cancel):
        if path not in self.new_tests:
            raise ExecutionError("scope_denied", "The new test was not enrolled")
        if self.node:
            checked = sandbox.run_development({"input.txt": content},
                ("framework-node-new-test", path, self.path, self.symbol), timeout=20, cancel=cancel)
            if checked.exit_code != 0 or not re.fullmatch(r"[1-9][0-9]{0,2}", checked.stdout.strip()):
                raise ExecutionError("policy_denied", "The added Node test exceeds the fixed assertion profile")
            return int(checked.stdout.strip())
        validate_added_python_test(content, candidate, enrolled=self)
        tree = ast.parse(content)
        return sum(isinstance(node, ast.FunctionDef) for node in ast.walk(tree))

    def _function(self, content):
        if len(content) > MAX_MODULE_BYTES:
            raise ValueError("module size")
        text = content.decode("utf-8")
        if re.search(br"coding[:=]\s*[-\w.]+", b"\n".join(content.split(b"\n", 2)[:2])):
            raise ValueError("source encoding")
        tree = ast.parse(text)
        values = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == self.symbol]
        if len(values) != 1:
            raise ValueError("a unique top level function is required")
        fn = values[0]

        def offset(line, column):
            # Python AST columns are UTF-8 byte offsets.
            return sum(map(len, content.splitlines(keepends=True)[:line - 1])) + column

        first = fn.body[0]
        return tree, fn, (offset(first.lineno, first.col_offset), offset(fn.end_lineno, fn.end_col_offset))

    def validate(self, before, after):
        """Retain the pinned module byte-for-byte outside the enrolled function body."""
        if self.node:
            # An ES proposal remains inert text until the isolated TypeScript AST gate runs on both
            # versions. The registered verifier performs that gate before executing any candidate.
            if max(len(before), len(after)) > MAX_MODULE_BYTES:
                raise ExecutionError("limit", "Enrolled module exceeds the function profile")
            return
        try:
            _, _, (old_start, old_end) = self._function(before)
            tree, fn, (start, end) = self._function(after)
            if before[:old_start] != after[:start] or before[old_end:] != after[end:]:
                raise ValueError("outside enrolled function")
            if len([item for stmt in fn.body for item in ast.walk(stmt)]) > MAX_NODES:
                raise ValueError("function size")
            if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree)):
                raise ValueError("unresolved global binding")
            module_names = symtable.symtable(after.decode(), "<candidate>", "exec")
            shadowed = {s.get_name() for s in module_names.get_symbols() if s.is_assigned() or s.is_imported()}
            checked = copy.deepcopy(fn)
            checked.decorator_list = []
            checked.returns = None
            checked.type_params = []
            for arg in [*checked.args.args, *checked.args.posonlyargs, *checked.args.kwonlyargs]:
                arg.annotation = None
            # Signature bytes were retained, defaults may be framework objects. Never evaluate them here.
            checked.args.defaults = []
            checked.args.kw_defaults = [None] * len(checked.args.kwonlyargs)
            calls = _inspect_function(checked, Module({}, {}, set()), utf8_methods=True)
            if calls & BUILTINS & shadowed:
                raise ValueError("global builtin shadow")
            compile(tree, "<candidate>", "exec", dont_inherit=True)
        except (ValueError, TypeError, RecursionError, SyntaxError, OverflowError):
            raise ExecutionError("policy_denied", "The patch exceeds the enrolled function's source policy") from None
