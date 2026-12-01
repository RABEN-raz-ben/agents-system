"""Source policy for model-proposed incremental edits. Inspection never imports project code."""

import ast
from dataclasses import dataclass
from graphlib import TopologicalSorter
import keyword
import math
from pathlib import PurePosixPath
import re
import sys

from .protocol import (
    ExecutionError, MAX_CHANGE_BYTES, MAX_FILES, MAX_PROJECT_BYTES, source_path, validate_tree_paths,
)


MAX_EDITS = 24
MAX_MODULE_BYTES = 32_000
MAX_NODES = 1_600
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
PROTECTED = {
    "acceptance", "agent", "agents", "alembic", "answer", "answers", "approval", "approvals", "auth",
    "benchmark", "benchmarks", "check", "checks", "ci", "config", "configuration", "conftest", "contract",
    "contracts", "credential", "credentials", "dataset", "datasets", "deploy", "deployment",
    "eval", "evaluation", "evaluations", "fixture", "fixtures", "grade", "grader", "grading", "guard",
    "harness", "heldout", "hidden", "infra", "infrastructure", "instruction", "instructions",
    "key", "keys", "lab", "migration", "migrations", "oracle", "oracles", "permission",
    "permissions", "policies", "policy", "private", "prompt", "prompts", "protected",
    "release", "rubric", "runner", "sandbox", "scoring", "scripts", "secret", "secrets",
    "security", "settings", "setup", "solution", "solutions", "spec", "specs", "test", "tests", "token",
    "tokens", "validation", "verifier", "verify", "vendor", "workflow", "workflows",
    "sitecustomize", "usercustomize", "pytest", "setuptools", "tox", "noxfile",
}
BUILTINS = frozenset("""
    abs all any bool dict enumerate float int len list max min range reversed round set
    sorted str sum tuple zip
""".split())
METHODS = frozenset("""
    capitalize casefold count endswith find get index isalnum isalpha isdigit islower
    isspace isupper items join keys lower lstrip partition removeprefix removesuffix
    replace rfind rpartition rsplit rstrip split splitlines startswith strip swapcase
    title upper values
""".split())
ANNOTATIONS = {"bool", "dict", "float", "int", "list", "set", "str", "tuple"}
NODES = (
    ast.Return, ast.Assign, ast.AugAssign, ast.If, ast.For, ast.Break, ast.Continue, ast.Pass,
    ast.Expr, ast.Name, ast.Constant, ast.JoinedStr, ast.FormattedValue, ast.Call, ast.keyword,
    ast.Attribute, ast.Load, ast.Store,
    ast.IfExp, ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.Compare, ast.Subscript, ast.Slice,
    ast.Tuple, ast.List, ast.Set, ast.Dict, ast.ListComp, ast.DictComp, ast.SetComp,
    ast.GeneratorExp, ast.comprehension, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv,
    ast.Mod, ast.UAdd, ast.USub, ast.Not, ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt,
    ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)


def _reject():
    raise ValueError("Source is outside the repository edit profile")


def _name(value):
    return isinstance(value, str) and IDENT.fullmatch(value) and not keyword.iskeyword(value) and "__" not in value


def _path_parts(path):
    source_path(path)
    p = PurePosixPath(path)
    return (*p.parts[:-1], p.stem) if p.suffix == ".py" else ()


def _public_components(parts):
    for part in parts:
        if not _name(part) or part.startswith("_") or part.lower() in sys.stdlib_module_names:
            return False
        words = re.sub(r"([a-z])([A-Z])", r"\1_\2", part).lower().split("_")
        if PROTECTED.intersection(words):
            return False
    return bool(parts)


def eligible_source_path(path):
    """Structural path check. Trusted caller scope and validated source are also required."""
    try:
        parts = _path_parts(path)
    except ExecutionError:
        return False
    return _public_components(parts) and not parts[-1].casefold().startswith("test")


def is_public_test_path(path):
    """Name check for conventional operator-supplied tests kept outside the editable surface."""
    try:
        parts = list(_path_parts(path))
    except ExecutionError:
        return False
    if not parts or not parts[-1].startswith("test_"):
        return False
    if len(parts) > 1 and parts[0] not in {"test", "tests"}:
        return False
    if len(parts) > 1:
        parts = parts[1:]
    parts[-1] = parts[-1][5:]
    return _public_components(parts)


def _constant(node):
    if not isinstance(node, ast.Constant):
        return False
    value = node.value
    return (value is None or isinstance(value, bool)
            or isinstance(value, str) and len(value) <= 4096
            or isinstance(value, int) and value.bit_length() <= 32
            or isinstance(value, float) and math.isfinite(value) and abs(value) <= 1e12)


def _literal(node):
    if _constant(node):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_literal(value) for value in node.elts)
    if isinstance(node, ast.Dict):
        return all(_literal(value) for value in [*node.keys, *node.values])
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _constant(node.operand) and isinstance(node.operand.value, (int, float))
    return False


def _annotation(node):
    if node is None or isinstance(node, ast.Constant) and node.value is None:
        return True
    if isinstance(node, ast.Name):
        return node.id in ANNOTATIONS
    if isinstance(node, ast.Tuple):
        return all(_annotation(item) for item in node.elts)
    if isinstance(node, ast.Subscript):
        return isinstance(node.value, ast.Name) and node.value.id in ANNOTATIONS and _annotation(node.slice)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _annotation(node.left) and _annotation(node.right)
    return False


@dataclass
class Module:
    functions: dict[str, set[str]]
    imports: dict[str, tuple[str, str]]
    constants: set[str]


def _inspect_function(fn, module):
    args = fn.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if (fn.decorator_list or getattr(fn, "type_params", ()) or args.vararg or args.kwarg
            or not _annotation(fn.returns) or not all(_annotation(arg.annotation) for arg in params)
            or not all(_literal(default) for default in [*args.defaults, *args.kw_defaults] if default is not None)):
        _reject()
    nodes = [node for statement in fn.body for node in ast.walk(statement)]
    locals_ = {arg.arg for arg in params} | {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    globals_ = BUILTINS | module.functions.keys() | module.imports.keys() | module.constants
    if locals_ & globals_ or not all(_name(name) for name in locals_):
        _reject()
    direct = {node.func for node in nodes if isinstance(node, ast.Call)}
    calls = set()
    for node in nodes:
        if not isinstance(node, NODES):
            _reject()
        if isinstance(node, ast.Constant) and not _constant(node):
            _reject()
        if isinstance(node, ast.FormattedValue) and (node.format_spec is not None or node.conversion != -1):
            _reject()
        if isinstance(node, ast.Name) and node not in direct and node.id not in locals_ | module.constants:
            _reject()
        if isinstance(node, ast.Attribute) and (node not in direct or node.attr not in METHODS):
            _reject()
        if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, ast.Store):
            _reject()
        if ((isinstance(node, ast.comprehension) and node.is_async)
                or (isinstance(node, ast.keyword) and node.arg is None)):
            _reject()
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                target = node.func.id
                if target not in BUILTINS | module.functions.keys() | module.imports.keys():
                    _reject()
                if target == "range" and (not 1 <= len(node.args) <= 3 or node.keywords or not all(
                    _constant(arg) and type(arg.value) is int and abs(arg.value) <= 4096 for arg in node.args
                )):
                    _reject()
                calls.add(target)
            elif not isinstance(node.func, ast.Attribute) or node.func.attr not in METHODS:
                _reject()
    return calls


def _import_path(path, node):
    if node.level not in (0, 1) or not node.module:
        _reject()
    parts = node.module.split(".")
    if not all(_name(part) for part in parts) or parts[0] in sys.stdlib_module_names:
        _reject()
    base = PurePosixPath(path).parent if node.level else PurePosixPath()
    return str(base.joinpath(*parts).with_suffix(".py"))


def _inspect(path, data):
    if not isinstance(data, bytes) or len(data) > MAX_MODULE_BYTES:
        _reject()
    # Parse text as UTF-8 irrespective of encoding cookies. Compile without executing
    # to reject context-invalid syntax such as a continue outside a loop.
    text = data.decode("utf-8")
    if re.search(br"coding[:=]\s*[-\w.]+", b"\n".join(data.split(b"\n", 2)[:2])):
        _reject()
    tree = ast.parse(text)
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        _reject()
    compile(tree, "<candidate>", "exec", dont_inherit=True)
    module = Module({}, {}, set())
    functions = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            names = [node.name]
            functions.append(node)
        elif isinstance(node, ast.ImportFrom):
            destination = _import_path(path, node)
            names = [alias.asname or alias.name for alias in node.names]
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and _literal(node.value)):
            names = [node.targets[0].id]
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        else:
            _reject()
        if (not all(_name(name) for name in names) or len(set(names)) != len(names)
                or set(names) & (BUILTINS | module.functions.keys() | module.imports.keys() | module.constants)):
            _reject()
        if isinstance(node, ast.FunctionDef):
            module.functions[node.name] = set()
        elif isinstance(node, ast.ImportFrom):
            for alias, name in zip(node.names, names):
                if not _name(alias.name):
                    _reject()
                module.imports[name] = (destination, alias.name)
        else:
            module.constants.update(names)
    for fn in functions:
        module.functions[fn.name] = _inspect_function(fn, module)
    graph = {name: calls & module.functions.keys() for name, calls in module.functions.items()}
    tuple(TopologicalSorter(graph).static_order())
    return module


def visible_sources(files: dict[str, bytes]) -> dict[str, bytes]:
    """Return bounded ordinary Python source whose local function imports also pass policy."""
    if len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_PROJECT_BYTES:
        raise ExecutionError("limit", "Repository exceeds the project limits")
    # Package initialization precedes importing any nested module. Only byte-empty
    # or whitespace-only initializers can be elided from the sealed test snapshot.
    active_packages = {PurePosixPath(path).parent for path, data in files.items()
                       if PurePosixPath(path).name == "__init__.py" and data.strip()}
    modules = {}
    for path, data in files.items():
        try:
            if eligible_source_path(path) and not active_packages.intersection(PurePosixPath(path).parents):
                modules[path] = _inspect(path, data)
        except (ValueError, SyntaxError, RecursionError, OverflowError, ExecutionError):
            continue
    # Resolve the import DAG starting with leaves. Missing, cyclic, or disallowed
    # dependencies stay outside the editable and model-visible set.
    approved = set()
    while True:
        ready = {path for path, module in modules.items() if path not in approved and all(
            target in approved and name in modules[target].functions for target, name in module.imports.values()
        )}
        if not ready:
            return {path: files[path] for path in sorted(approved)}
        approved.update(ready)


def editable_sources(files: dict[str, bytes]) -> set[str]:
    return set(visible_sources(files))


def prepare_repository_edits(snapshot: dict[str, bytes], edits: list[dict],
                             editable_paths: set[str] | frozenset[str]) -> dict[str, bytes]:
    """Apply ordered exact hunks in memory. The caller binds the base fingerprint and scope."""
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise ExecutionError("invalid_source", "A bounded nonempty list of repository edits is required")
    if not isinstance(editable_paths, (set, frozenset)):
        raise ExecutionError("scope_denied", "An explicit set of permitted paths is required")
    original = editable_sources(snapshot)
    candidate = dict(snapshot)
    touched = set()
    total = 0
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"path", "search", "replacement"}:
            raise ExecutionError("invalid_source", "Expected an exact path, search and replacement")
        path, search, replacement = edit["path"], edit["search"], edit["replacement"]
        if (not eligible_source_path(path) or path not in editable_paths or path in snapshot and path not in original):
            raise ExecutionError("policy_denied", "Path is outside the approved repository edit scope")
        if not isinstance(search, str) or not isinstance(replacement, str):
            raise ExecutionError("invalid_source", "Expected UTF-8 text for the edit")
        if len(search) + len(replacement) > MAX_CHANGE_BYTES:
            raise ExecutionError("limit", "Repository edit input exceeds source limits")
        try:
            before, after = search.encode("utf-8"), replacement.encode("utf-8")
        except UnicodeError:
            raise ExecutionError("invalid_source", "Invalid Unicode in source edit") from None
        total += len(before) + len(after)
        if total > MAX_CHANGE_BYTES or b"\x00" in before + after:
            raise ExecutionError("limit", "Repository edit input exceeds source limits")
        if path in candidate:
            current = candidate[path]
            start = current.find(before)
            if not before or start < 0 or current.find(before, start + 1) >= 0 or before == after:
                raise ExecutionError("invalid_edit", "The edit requires a unique exact changed source range")
            updated = current[:start] + after + current[start + len(before):]
        elif before or not after:
            raise ExecutionError("invalid_edit", "New files require empty search and nonempty replacement")
        else:
            updated = after
        if len(updated) > MAX_MODULE_BYTES:
            raise ExecutionError("limit", "Edited module exceeds the source limit")
        touched.add(path)
        candidate[path] = updated
    validate_tree_paths(candidate)
    if (any(candidate[path] == snapshot.get(path) for path in touched)
            or not (original | touched) <= editable_sources(candidate)):
        raise ExecutionError("policy_denied", "Edits must produce valid, bounded application source")
    return candidate
