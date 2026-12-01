"""Project-bound exploration and fixed offline tests of disposable Python candidates."""

import ast
import re
import uuid
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import Field

from .protocol import ExecutionError, Strict, digest, fingerprint, source_revision
from .repository_edits import (
    editable_sources, eligible_source_path, is_public_test_path, prepare_repository_edits, visible_sources,
)
from .source_index import dependencies, search
from .workspace import _bounded_diff


PathName = Annotated[str, Field(min_length=1, max_length=180)]
Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class RepositoryScope(Strict):
    editable_paths: list[PathName] | None = Field(default=None, max_length=24)


class RepositoryCandidate(RepositoryScope):
    base: Revision
    edits: list[dict] = Field(max_length=24)


class RepositoryQuery(RepositoryCandidate):
    kind: Literal["read", "search", "symbols", "dependencies", "diff"]
    path: PathName | None = None
    query: str | None = Field(default=None, min_length=1, max_length=160)
    offset: int = Field(default=0, ge=0, le=262144)


class RepositoryProof(Strict):
    candidate_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
    base_revision: Revision
    candidate_revision: Revision


def scope_for(files, requested):
    existing = editable_sources(files)
    if requested is None:
        return existing
    selected = set(requested)
    if len(selected) != len(requested) or any(
        not eligible_source_path(path) or path in files and path not in existing for path in selected
    ):
        raise ExecutionError("scope_denied", "The requested edit scope includes an ineligible repository path")
    return selected


def dependency_summary(files, visible):
    # Only expose package names from root manifests. Direct references can contain private URLs.
    manifests = {name: files[name] for name in ("pyproject.toml", "requirements.txt", "package.json") if name in files}
    result = dependencies(manifests)
    for manifest in result["manifests"]:
        for entry in manifest.get("dependencies", []):
            entry.pop("requirement")
        if "dependencies" in manifest:
            manifest["dependencies"] = [
                item for item in manifest["dependencies"]
                if re.fullmatch(r"[A-Za-z0-9@][A-Za-z0-9@/_.-]{0,127}", item["name"])
                and re.fullmatch(r"[A-Za-z0-9:_-]{1,60}", item["group"])
            ]
    # The policy-qualified modules support only local from-imports. Show their relationships
    # even when the repository has no package manifest.
    local = []
    for path, content in visible.items():
        imports = sorted({node.module for node in ast.parse(content).body if isinstance(node, ast.ImportFrom)})
        if imports:
            local.append({"path": path, "imports": imports[:16], "truncated": len(imports) > 16})
    result["local_imports"] = local[:48]
    result["truncated"] |= len(local) > 48 or any(row["truncated"] for row in local[:48])
    return result


def inspect(files, base, arguments):
    value = RepositoryScope.model_validate(arguments)
    visible = visible_sources(files)
    guide = files.get("AGENTS.md")
    guidance = None if guide is None else {
        "path": "AGENTS.md", "text": guide[:2000].decode("utf-8", errors="ignore"), "truncated": len(guide) > 2000,
    }
    dependency_info = dependency_summary(files, visible)
    return {
        "base": base,
        "source_sha256": fingerprint(files),
        "candidate_revision": base,
        "files": [{"path": path, "sha256": digest(content), "bytes": len(content)} for path, content in sorted(visible.items())],
        "editable_paths": sorted(scope_for(files, value.editable_paths)),
        "symbols": search(visible, "*", "symbol")["matches"][:24],
        "dependencies": dependency_info["manifests"],
        "local_imports": dependency_info["local_imports"],
        "checks": {"files": sum(is_public_test_path(name) for name in files)},
        "guidance": guidance,
    }


def explore(original, candidate, value):
    visible = visible_sources(candidate)
    if value.kind == "read":
        if value.path not in visible or value.query is not None:
            raise ExecutionError("scope_denied", "Choose a file from the visible source inventory")
        content = visible[value.path].decode("utf-8")
        end = value.offset + 4000
        return {"path": value.path, "content": content[value.offset:end],
                "next_offset": end if end < len(content) else None}
    if value.offset or value.path is not None:
        raise ExecutionError("invalid_arguments", "Offsets and file selection apply only to source reads")
    if value.kind in ("symbols", "search"):
        query = "*" if value.kind == "symbols" and value.query is None else value.query
        return search(visible, query, "symbol" if value.kind == "symbols" else "text")
    if value.query is not None:
        raise ExecutionError("invalid_arguments", "A query is only valid for text or symbol search")
    if value.kind == "dependencies":
        return dependency_summary(candidate, visible)
    changes = []
    remaining = 12000
    for path in sorted(visible):
        if original.get(path) == candidate[path]:
            continue
        row = _bounded_diff(path, original.get(path), candidate[path])
        patch = row["diff"]
        row["diff"] = patch[:remaining]
        row["truncated"] |= len(patch) > remaining
        remaining -= len(row["diff"])
        changes.append(row)
    return {"changes": changes, "truncated": any(row["truncated"] for row in changes),
            "source_sha256": fingerprint(candidate)}


def test_snapshot(candidate):
    """Only ordinary source and sealed, conventionally discoverable public tests enter OCI."""
    tests = {name: data for name, data in candidate.items() if is_public_test_path(name)}
    if not tests:
        raise ExecutionError("checks_unavailable", "The repository needs existing public Python unittest files")
    if any(PurePosixPath(name).match("test*.py") and name not in tests for name in candidate):
        raise ExecutionError("checks_unavailable", "The project contains a test outside the supported discovery profile")
    parents = {name.partition("/")[0] if "/" in name else "" for name in tests}
    start = next(iter(parents)) if len(parents) == 1 and "" not in parents else ""
    files = {**visible_sources(candidate), **tests}
    directories = {parent for name in tests for parent in PurePosixPath(name).parents if str(parent) != "."}
    for directory in directories:
        marker = str(directory / "__init__.py")
        if marker not in candidate:
            if str(directory) == start:
                continue
            raise ExecutionError("checks_unavailable", "A public test directory is outside unittest discovery")
        # Package hooks may customize discovery. Refuse them instead of bypassing their checks.
        try:
            tree = ast.parse(candidate[marker].decode("utf-8"))
        except (SyntaxError, RecursionError, ValueError):
            raise ExecutionError("checks_unavailable", "Invalid public test package marker") from None
        if any(not isinstance(node, ast.Pass) and not (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
        ) for node in tree.body):
            raise ExecutionError("checks_unavailable", "Executable test package hooks require separate review")
        files[marker] = candidate[marker]
    argv = ("python", "-m", "unittest", "discover")
    return files, (*argv, "-s", start) if start else argv


_SUMMARY = re.compile(
    r"^-{70}\nRan (\d{1,7}) tests? in \d+(?:\.\d+)?s\n\s*\n(OK|FAILED)"
    r"(?: \(([^()\n]{1,120})\))?\s*\Z", re.MULTILINE
)
_COUNTS = {"failures": "failures", "errors": "errors", "skipped": "skipped",
           "expected failures": "expected_failures", "unexpected successes": "unexpected_successes"}


_FAILURE = re.compile(r"^(?:FAIL|ERROR): (test[A-Za-z0-9_]{0,90}) \(([A-Za-z0-9_.]+)\)$", re.MULTILINE)
_FRAME = re.compile(r'^  File "/workspace/([^"\r\n]{1,180})", line ([1-9][0-9]{0,5}), in [\w<>]+$', re.MULTILINE)
_EXCEPTION = re.compile(
    r"^(AssertionError|TypeError|ValueError|IndexError|KeyError|NameError|AttributeError|"
    r"ZeroDivisionError|OverflowError|RuntimeError|ImportError|ModuleNotFoundError|SyntaxError)(?::|$)", re.MULTILINE
)


def _docstring(node):
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def declared_cases(staged, argv):
    """Enumerate frozen case IDs without importing a test or executing its discovery hooks."""
    def unsupported():
        raise ExecutionError("checks_unavailable", "Public tests require static unittest.TestCase discovery")

    public = set()
    for path, content in staged.items():
        if not is_public_test_path(path):
            continue
        module_path = PurePosixPath(path).with_suffix("")
        if argv[-2] == "-s":
            module_path = module_path.relative_to(argv[-1])
        module = ".".join(module_path.parts)
        try:
            tree = ast.parse(content.decode("utf-8"))
        except (ValueError, RecursionError, SyntaxError):
            unsupported()
        names = set()
        bases = set()
        module_cases = set()
        for node in tree.body:
            if _docstring(node):
                continue
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                # A wildcard or a foreign TestCase import changes which cases the loader sees.
                if isinstance(node, ast.ImportFrom) and (
                    node.level or not node.module or not (
                        node.module == "unittest" and all(alias.name == "TestCase" for alias in node.names)
                        or node.module.replace(".", "/") + ".py" in staged
                        and eligible_source_path(node.module.replace(".", "/") + ".py")
                    )
                ):
                    unsupported()
                for alias in node.names:
                    name = alias.asname or alias.name.split(".")[0]
                    if name == "*" or name.startswith("__") or name == "load_tests" or name in names:
                        unsupported()
                    names.add(name)
                    if isinstance(node, ast.Import) and alias.name == "unittest":
                        bases.add(name + ".TestCase")
                    elif isinstance(node, ast.ImportFrom) and node.module == "unittest":
                        bases.add(name)
                continue
            if (isinstance(node, ast.If) and not node.orelse and isinstance(node.test, ast.Compare)
                    and ast.unparse(node.test) == "__name__ == '__main__'"):
                continue  # This block cannot execute when unittest imports the file.
            if (not isinstance(node, ast.ClassDef) or node.decorator_list or node.keywords or node.type_params
                    or len(node.bases) != 1 or ast.unparse(node.bases[0]) not in bases
                    or node.name in names or node.name == "load_tests" or node.name.startswith("__")):
                unsupported()
            names.add(node.name)
            methods = set()
            for method in node.body:
                if _docstring(method):
                    continue
                if (not isinstance(method, ast.FunctionDef) or method.decorator_list or method.type_params
                        or method.name in methods or not method.name.startswith("test")
                        or method.args.defaults or method.args.kw_defaults or method.args.kwonlyargs
                        or method.args.vararg or method.args.kwarg
                        or len(method.args.args) != 1 or method.args.posonlyargs
                        or method.args.args[0].annotation or method.returns and ast.unparse(method.returns) != "None"):
                    unsupported()
                methods.add(method.name)
                module_cases.add((method.name, f"{module}.{node.name}"))
            if not methods:
                unsupported()
        if not module_cases:
            unsupported()
        public.update(module_cases)
    return public


def failure_details(stderr, staged, public):
    headings = list(_FAILURE.finditer(stderr))
    if not headings:
        return []
    source_lines = {path: len(content.splitlines()) for path, content in staged.items() if eligible_source_path(path)}
    details = []
    for index, heading in enumerate(headings):
        case = heading[2].removesuffix("." + heading[1])
        if (heading[1], case) not in public:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(stderr)
        block = stderr[heading.end():end]
        if "Traceback (most recent call last):" not in block:
            continue
        frames = []
        for path, number in _FRAME.findall(block):
            line = int(number)
            if line <= source_lines.get(path, 0):
                frames.append({"path": path, "line": line})
        classes = _EXCEPTION.findall(block)
        details.append({"test": heading[1], "exception": classes[-1] if classes else "unknown", "frames": frames[-3:]})
        if len(details) == 4:
            break
    return details


def check_result(result, argv, candidate, staged, public):
    counts = {name: 0 for name in ("run", *_COUNTS.values())}
    match = _SUMMARY.search(result.stderr[-4096:])
    valid = False
    if match:
        counts["run"] = int(match[1])
        seen = set()
        for part in match[3].split(", ") if match[3] else ():
            key, _, value = part.partition("=")
            if key not in _COUNTS or key in seen or not re.fullmatch(r"[0-9]{1,7}", value):
                break
            seen.add(key)
            counts[_COUNTS[key]] = int(value)
        else:
            valid = True
    ok = valid and result.exit_code == 0 and match[2] == "OK" and counts["run"] == len(public) > 0 and not any(
        counts[key] for key in _COUNTS.values()
    )
    # Public test identities, eligible frames and built-in error classes provide a bounded repair hint.
    details = failure_details(result.stderr[:65536], staged, public) if not ok else []
    diagnostic = "passed" if ok else "tests_failed"
    if not valid:
        diagnostic = "missing_test_summary"
    elif counts["run"] != len(public):
        diagnostic = "test_inventory_mismatch"
    return {"ok": bool(ok), "source_sha256": fingerprint(candidate), "tests": counts,
            "argv": list(argv), "exit_code": result.exit_code, "duration_ms": result.duration_ms,
            "diagnostic": diagnostic, "declared_cases": len(public),
            "failure_tests": [item["test"] for item in details], "failure_details": details}


def verify(sandbox, candidate, wheels, cancel):
    snapshot, argv = test_snapshot(candidate)
    public = declared_cases(snapshot, argv)
    result = sandbox.run(snapshot, argv, timeout=22, cancel=cancel, artifacts=(), wheels=wheels or None)
    return check_result(result, argv, candidate, snapshot, public)


def dispatch_repository(operation, workspace, dependency_cache, sandbox, args, cancel):
    wheels = dependency_cache.wheels()
    if operation in {"repository.review", "repository.adopt", "repository.rollback"}:
        proof = RepositoryProof.model_validate(args).model_dump()
        if operation == "repository.rollback":
            return workspace.rollback_verified(proof, wheels)
        if operation == "repository.adopt":
            return workspace.adopt_verified(proof, None, wheels)
        return workspace.review_verified(proof, None, wheels)
    if operation not in {"repository.inspect", "repository.explore", "repository.verify"}:
        raise ExecutionError("capability_denied", "The repository capability is unavailable")
    original = workspace.snapshot()
    base = source_revision(original, wheels)
    if operation == "repository.inspect":
        return inspect(original, base, args)
    schema = RepositoryQuery if operation == "repository.explore" else RepositoryCandidate
    value = schema.model_validate(args)
    if value.base != base:
        raise ExecutionError("conflict", "Source or approved dependencies changed after inspection")
    allowed = scope_for(original, value.editable_paths)
    try:
        candidate = prepare_repository_edits(original, value.edits, allowed) if value.edits else original
    except ExecutionError as error:
        if error.code == "conflict":
            raise ExecutionError("invalid_edit", "An exact edit does not match the current candidate") from None
        raise
    candidate_revision = source_revision(candidate, wheels)
    if operation == "repository.explore":
        return dict(explore(original, candidate, value), candidate_revision=candidate_revision)
    result = verify(sandbox, candidate, wheels, cancel)
    wheels = dependency_cache.wheels()
    if source_revision(workspace.snapshot(), wheels) != base:
        raise ExecutionError("conflict", "Source or approved dependencies changed during verification")
    result.update(base=base, candidate_revision=candidate_revision)
    if result["ok"] and value.edits:
        if cancel is not None and cancel.is_set():
            raise ExecutionError("cancelled", "The repository check was cancelled")
        proof = {"candidate_id": uuid.uuid4().hex, "base_revision": base,
                 "candidate_revision": candidate_revision}
        result["adoption"] = workspace.remember_verified(proof, candidate, wheels)
    return result
