"""Bounded source queries over a verified project snapshot."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import PurePosixPath


_MAX_HITS = 40
_CODE_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".go", ".rs", ".swift"}
_DECLARATION = re.compile(
    r"^\s*(?:(?:export|default|declare|async|pub|static|public|private|final)\s+)*"
    r"(?:function|class|interface|type|enum|const|let|var|func|fn|struct|trait)\s+([A-Za-z_$][\w$]*)"
)
_PYTHON_DECLARATION = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)")
_PACKAGE_FIELDS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
_PYTHON_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)$")


def _symbols(path, text):
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            pattern = _PYTHON_DECLARATION
        else:
            for node in ast.walk(tree):
                if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef)):
                    yield node.lineno, node.name, False
            return
    elif suffix in _CODE_SUFFIXES:
        pattern = _DECLARATION
    else:
        return
    for number, line in enumerate(text.splitlines(), 1):
        match = pattern.match(line)
        if match:
            yield number, match[1], True


def search(files, query, kind):
    if (not isinstance(query, str) or not query.strip() or len(query) > 160 or "\x00" in query
            or kind not in ("symbol", "text")):
        raise ValueError("Expected a bounded literal search query and valid search kind")
    needle = query.casefold()
    matches = []
    for path, data in files.items():
        text = data.decode("utf-8")
        if kind == "symbol":
            candidates = ({"path": path, "line": line, "symbol": name, "approximate": approx}
                          for line, name, approx in _symbols(path, text)
                          if query == "*" or needle in name.casefold())
        else:
            candidates = ({"path": path, "line": number, "text": line[:400]}
                          for number, line in enumerate(text.splitlines(), 1) if needle in line.casefold())
        for item in candidates:
            if len(matches) == _MAX_HITS:
                return {"matches": matches, "truncated": True}
            matches.append(item)
    return {"matches": matches, "truncated": False}


def _requirement(group, value):
    if not isinstance(value, str):
        return None
    match = _PYTHON_REQUIREMENT.match(value)
    if not match:
        return None
    return {"name": match[1][:180], "requirement": match[2][:240], "group": group[:120]}


def _manifest(path, content):
    basename = PurePosixPath(path).name
    if basename == "package.json":
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError("Expected an object")
        for field in _PACKAGE_FIELDS:
            entries = data.get(field, {})
            if isinstance(entries, dict):
                for package, version in entries.items():
                    if isinstance(version, str):
                        yield {"name": package[:180], "requirement": version[:240], "group": field}
    elif basename == "pyproject.toml":
        data = tomllib.loads(content)
        project = data.get("project", {})
        if not isinstance(project, dict):
            raise ValueError("Expected a project table")
        groups = [("dependencies", project.get("dependencies", []))]
        extras = project.get("optional-dependencies")
        if isinstance(extras, dict):
            groups.extend(("optional:dependencies" if group == "dependencies" else group, entries)
                          for group, entries in extras.items())
        for group, entries in groups:
            if isinstance(entries, list):
                for entry in entries:
                    parsed = _requirement(group, entry)
                    if parsed:
                        yield parsed
    else:
        for line in content.splitlines():
            parsed = _requirement("requirements", line.strip())
            if parsed:
                yield parsed


def dependencies(files):
    manifests = []
    for path, data in files.items():
        basename = PurePosixPath(path).name
        if basename not in {"package.json", "pyproject.toml"} and not (
            basename.startswith("requirements") and basename.endswith(".txt")
        ):
            continue
        if len(manifests) >= 16:
            return {"manifests": manifests, "truncated": True}
        entries = []
        try:
            for entry in _manifest(path, data.decode("utf-8")):
                entries.append(entry)
                if len(entries) > _MAX_HITS:
                    break
        except (ValueError, RecursionError):
            manifests.append({"path": path, "error": "Malformed dependency manifest"})
        else:
            manifests.append({"path": path, "dependencies": entries[:_MAX_HITS], "truncated": len(entries) > _MAX_HITS})
    return {"manifests": manifests, "truncated": False}
