"""Select fixed development actions from data in a bounded managed snapshot."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
import re
import sys
from typing import Callable

from .development_lock import resolve
from .protocol import ExecutionError, MAX_FILES, MAX_FILE_BYTES, MAX_PROJECT_BYTES, validate_tree_paths


MAX_ACTION_COMMANDS = 12
MAX_SOURCES_PER_KIND = 8
MAX_CONFIG = 32 * 1024
SUFFIX_LANGUAGES = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".jsx": "JSX", ".ts": "TypeScript", ".tsx": "TSX", ".html": "HTML", ".css": "CSS",
    ".rs": "Rust", ".go": "Go", ".java": "Java", ".rb": "Ruby", ".php": "PHP",
    ".c": "C", ".cpp": "C++", ".cs": "C#", ".kt": "Kotlin", ".swift": "Swift",
    ".vue": "Vue", ".svelte": "Svelte",
}
WEB = {"HTML", "CSS", "JavaScript"}
FRAMEWORKS = {
    "bottle": "Bottle", "flask": "Flask", "django": "Django", "fastapi": "FastAPI",
    "react": "React", "react-dom": "React", "next": "Next.js", "vue": "Vue",
    "nuxt": "Nuxt", "angular": "Angular", "@angular/core": "Angular",
    "svelte": "Svelte", "@sveltejs/kit": "SvelteKit", "express": "Express",
    "vite": "Vite", "webpack": "webpack",
}
CONFIG_SIGNALS = {
    "angular.json": "Angular", "next.config": "Next.js", "nuxt.config": "Nuxt",
    "svelte.config": "Svelte", "vue.config": "Vue", "vite.config": "Vite",
    "webpack.config": "webpack",
}
PACKAGE_FIELDS = {"dependencies", "devDependencies", "peerDependencies", "optionalDependencies",
                  "bundledDependencies", "bundleDependencies", "overrides", "resolutions"}
OTHER_LOCKS = {"yarn.lock", "pnpm-lock.yaml", "pnpm-workspace.yaml", "bun.lock", "bun.lockb",
               "npm-shrinkwrap.json", "deno.json", "deno.jsonc", "deno.lock", "lerna.json", "nx.json"}
FOREIGN_MANIFESTS = {"Cargo.toml": "Rust", "Cargo.lock": "Rust", "go.mod": "Go", "go.sum": "Go",
                     "pom.xml": "Java", "Gemfile": "Ruby", "composer.json": "PHP", "Package.swift": "Swift"}
NODE_BUILTINS = set("""
    assert assert/strict async_hooks buffer child_process cluster console constants crypto
    dgram diagnostics_channel dns domain events fs http http2 https module net os path
    perf_hooks process punycode querystring readline repl stream string_decoder timers tls
    tty url util v8 vm wasi worker_threads zlib
""".split())
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\b(?:import|require)\s*(?:\(\s*)?)['"]([^'"\s]{1,180})['"]""")
TEST_JS = re.compile(r"(?:^|/)(?:test/[^/]+|[^/]+\.test|test_[^/]+)\.(?:mjs|cjs|js)$")


def _problem(code):
    raise ExecutionError(code, "Development source exceeds the supported profile")


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate key")
        result[name] = value
    return result


def _json(data):
    if len(data) > MAX_CONFIG:
        _problem("manifest_limit")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        _problem("invalid_manifest")
    if not isinstance(value, dict):
        _problem("invalid_manifest")
    return value


@dataclass
class Sources:
    files: dict[str, bytes]
    languages: set[str] = field(default_factory=set)
    frameworks: set[str] = field(default_factory=set)
    py: list[str] = field(default_factory=list)
    js: list[str] = field(default_factory=list)
    ts: list[str] = field(default_factory=list)
    html: list[str] = field(default_factory=list)
    js_tests: list[str] = field(default_factory=list)
    py_tests: list[str] = field(default_factory=list)
    test_root: str = "."
    bottle_pin: bool = False
    bottle_entry: bool = False
    node: bool = False
    node_runtime: bool = False
    notes: set[str] = field(default_factory=set)
    issues: set[str] = field(default_factory=set)


def _inventory(s):
    files = s.files
    if (not isinstance(files, dict) or len(files) > MAX_FILES or
            any(not isinstance(v, bytes) or len(v) > MAX_FILE_BYTES for v in files.values()) or
            sum(map(len, files.values())) > MAX_PROJECT_BYTES):
        _problem("snapshot_limit")
    validate_tree_paths(files)
    for path in sorted(files):
        p = PurePosixPath(path)
        language = SUFFIX_LANGUAGES.get(p.suffix.lower())
        if language:
            s.languages.add(language)
        if language == "Python":
            s.py.append(path)
        elif language == "JavaScript":
            s.js.append(path)
        elif language == "TypeScript":
            s.ts.append(path)
        elif language == "HTML":
            s.html.append(path)
        if p.name in FOREIGN_MANIFESTS:
            s.languages.add(FOREIGN_MANIFESTS[p.name])
            s.issues.add("unsupported_manifest")
        if p.name in OTHER_LOCKS:
            s.issues.add("unsupported_package_manager")
        if p.name in {"package.json", "package-lock.json", "tsconfig.json", "pyproject.toml",
                      "requirements.txt", "requirements.lock"} and p.name != path:
            s.issues.add("nested_project_manifest")
        for marker, framework in CONFIG_SIGNALS.items():
            if p.name == marker or p.name.startswith(marker + "."):
                s.frameworks.add(framework)
        if p.suffix == ".vue":
            s.frameworks.add("Vue")
        if p.suffix == ".svelte":
            s.frameworks.add("Svelte")
    if any(len(paths) > MAX_SOURCES_PER_KIND for paths in (s.js, s.ts, s.html)):
        s.issues.add("source_count_limit")


def _packages(s):
    package = None
    if "package.json" in s.files:
        package = _json(s.files["package.json"])
        if "workspaces" in package:
            s.issues.add("workspace_manifest")
        for field_name in PACKAGE_FIELDS:
            if field_name not in package:
                continue
            items = package[field_name]
            if not isinstance(items, (list, dict)):
                s.issues.add("invalid_manifest")
            elif items:
                s.issues.add("unsupported_npm_dependencies")
                s.frameworks.update(FRAMEWORKS[name] for name in items if isinstance(name, str) and name in FRAMEWORKS)
        if package.get("scripts"):
            s.notes.add("project_scripts_ignored")
        if package.get("imports"):
            s.issues.add("unsupported_package_configuration")
        manager = package.get("packageManager")
        if manager is not None and (
                not isinstance(manager, str) or not re.fullmatch(r"npm(?:@[0-9]+(?:\.[0-9]+){0,2})?", manager)):
            s.issues.add("unsupported_package_manager")
    if "package-lock.json" in s.files:
        lock = _json(s.files["package-lock.json"])
        packages = lock.get("packages")
        if isinstance(packages, dict):
            for path in packages:
                name = path.rpartition("node_modules/")[2]
                if name in FRAMEWORKS:
                    s.frameworks.add(FRAMEWORKS[name])
        root = packages.get("", {}) if isinstance(packages, dict) else {}
        if (package is None or type(lock.get("lockfileVersion")) is not int or
                lock["lockfileVersion"] not in {2, 3} or not isinstance(packages, dict) or
                packages.keys() - {""} or not isinstance(root, dict) or
                any(root.get(name) for name in PACKAGE_FIELDS | {"workspaces", "resolved", "link", "integrity"}) or
                any(lock.get(name) for name in PACKAGE_FIELDS) or any(
                    key in package and key in section and package[key] != section[key]
                    for key in ("name", "version") for section in (root, lock))):
            s.issues.add("unsupported_npm_lock")
    s.node_runtime = any(PurePosixPath(path).name in {"server.js", "server.cjs", "server.mjs"} for path in s.js)
    s.node = package is not None or s.node_runtime
    if package is not None and not s.js and not s.ts:
        s.languages.add("JavaScript")


def _imports(s):
    local_python = {PurePosixPath(path).stem for path in s.py}
    local_python.update(PurePosixPath(path).parts[0] for path in s.py if "/" in path)
    for path in s.py:
        try:
            tree = ast.parse(s.files[path].decode("utf-8"))
        except (SyntaxError, ValueError, RecursionError):
            # Syntax errors belong in the isolated build result. No project imports run here.
            continue
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names.add(node.module.partition(".")[0])
        s.frameworks.update(FRAMEWORKS[name] for name in names if name in FRAMEWORKS)
        if names - sys.stdlib_module_names - local_python - {"bottle", "__future__"}:
            s.issues.add("unsupported_python_import")
        if path == "app.py":
            s.bottle_entry = "bottle" in names
    for path in [*s.js, *s.ts]:
        try:
            text = s.files[path].decode("utf-8")
        except UnicodeError:
            _problem("invalid_source_text")
        imports = set(JS_IMPORT.findall(text))
        for name in imports:
            if name.startswith(("./", "../")):
                continue
            if name.startswith("node:") or name.partition("/")[0] in NODE_BUILTINS:
                s.node = True
                if not TEST_JS.search(path):
                    s.node_runtime = True
                continue
            package = "/".join(name.split("/")[:2]) if name.startswith("@") else name.split("/")[0]
            if package in FRAMEWORKS:
                s.frameworks.add(FRAMEWORKS[package])
            s.issues.add("unsupported_js_import")
        if path in s.js and TEST_JS.search(path) and "node:test" in imports:
            s.js_tests.append(path)


def _test_layout(s):
    tests = [path for path in s.py if PurePosixPath(path).name.startswith("test")]
    if not tests:
        return
    parents = {path.split("/", 1)[0] if "/" in path else "." for path in tests}
    if len(parents) == 1 and parents <= {"test", "tests"}:
        s.test_root = next(iter(parents))
    for path in tests:
        relative = PurePosixPath(path).relative_to(s.test_root)
        for parent in relative.parents:
            if str(parent) != "." and str(PurePosixPath(s.test_root, parent, "__init__.py")) not in s.files:
                s.notes.add("unsupported_test_layout")
                return
    s.py_tests = tests


class _HTMLAssets(HTMLParser):
    external = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script":
            value = attributes.get("src")
        elif tag == "link" and "stylesheet" in (attributes.get("rel") or "").lower().split():
            value = attributes.get("href")
        else:
            return
        if value and re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", value.strip(), re.I):
            self.external = True


def _assets(s):
    for path in s.html:
        parser = _HTMLAssets()
        try:
            parser.feed(s.files[path].decode("utf-8"))
            parser.close()
        except (ValueError, AssertionError):
            _problem("invalid_source_text")
        if parser.external:
            s.issues.add("external_web_asset")


def _python(s):
    manifest = s.files.get("requirements.txt", b"")
    if len(manifest) <= MAX_CONFIG:
        for raw in manifest.splitlines():
            match = re.match(br"^\s*([A-Za-z0-9_-]+)", raw)
            if match and (name := match[1].decode("ascii").lower()) in FRAMEWORKS:
                s.frameworks.add(FRAMEWORKS[name])
    wheels = resolve(s.files)
    s.bottle_pin = any(wheel["name"] == "bottle" for wheel in wheels)
    if s.bottle_pin:
        s.frameworks.add("Bottle")
    search_roots = {PurePosixPath("."), PurePosixPath(s.test_root)}
    for path in s.py:
        file = PurePosixPath(path)
        for base in search_roots:
            if not file.is_relative_to(base):
                continue
            relative = file.relative_to(base)
            module = relative.parts[0] if len(relative.parts) > 1 else relative.stem
            if module in sys.stdlib_module_names or module in {"sitecustomize", "usercustomize"}:
                s.issues.add("runtime_module_shadowed")
            if module == "bottle" and s.bottle_pin:
                s.issues.add("dependency_shadowed")


def _typescript(s):
    if not s.ts and "tsconfig.json" not in s.files:
        return
    if not s.ts or "tsconfig.json" not in s.files:
        s.issues.add("typescript_config_required")
        return
    config = _json(s.files["tsconfig.json"])
    options = config.get("compilerOptions", {})
    if config.keys() - {"compilerOptions", "files", "include"} or not isinstance(options, dict):
        s.issues.add("unsupported_typescript_config")
        return
    permitted = {
        "strict": {True, False}, "noEmit": {True}, "skipLibCheck": {True, False},
        "target": {"es5", "es6", "es2015", "es2016", "es2017", "es2018", "es2019", "es2020"},
        "module": {"commonjs", "es6", "es2015", "es2020", "esnext"},
    }
    for name, value in options.items():
        if name not in permitted or type(value) not in (bool, str) or (
                value.lower() if isinstance(value, str) else value) not in permitted[name]:
            s.issues.add("unsupported_typescript_config")
    inputs = config.get("files", s.ts)
    if (not isinstance(inputs, list) or not all(isinstance(item, str) for item in inputs) or
            sorted(inputs) != s.ts or config.get("include", ["**/*.ts"]) != ["**/*.ts"]):
        s.issues.add("unsupported_typescript_config")
    else:
        s.notes.add("typescript_typecheck_only")


def _python_build(s):
    return [("python", "-m", "compileall", "-q", ".")]


def _javascript_build(s):
    return [("node", "--check", path) for path in s.js]


def _html_build(s):
    return [("dev-check-html", path) for path in s.html]


def _typescript_build(s):
    return [("tsc", "--noEmit")]


def _python_test(s):
    if not s.py_tests:
        return []
    cmd = ("python", "-m", "unittest", "discover")
    return [cmd if s.test_root == "." else (*cmd, "-s", s.test_root)]


def _javascript_test(s):
    return [("node", "--test", path) for path in s.js_tests]


def _python_lint(s):
    return [("dev-lint-py",)]


def _javascript_lint(s):
    return [("dev-lint-js", path) for path in s.js]


@dataclass(frozen=True)
class Adapter:
    """Registered by trusted application code. Repository files cannot register an adapter."""
    profile: str
    matches: Callable[[Sources], bool]
    build: tuple
    test: tuple
    lint: tuple
    server: tuple[str, str] | None = None

    def plan(self, action, source):
        factories = {"build": self.build, "test": self.test, "lint": self.lint}.get(action, ())
        return [cmd for make in factories for cmd in make(source)]


ADAPTERS = (
    Adapter("bottle-web", lambda s: s.bottle_pin and s.bottle_entry and "index.html" in s.html and bool(s.js)
            and not s.node_runtime and s.languages <= WEB | {"Python"} and s.frameworks == {"Bottle"},
            (_python_build, _javascript_build, _html_build), (_python_test, _javascript_test),
            (_python_lint, _javascript_lint), ("python", "app.py")),
    Adapter("python", lambda s: bool(s.py) and s.languages == {"Python"} and not s.frameworks and not s.bottle_pin,
            (_python_build,), (_python_test,), (_python_lint,)),
    Adapter("static", lambda s: "index.html" in s.html and s.languages <= WEB and not s.node_runtime and not s.frameworks,
            (_html_build, _javascript_build), (_javascript_test,), (_javascript_lint,), ("static", ".")),
    Adapter("node", lambda s: s.node and bool(s.js) and s.languages <= WEB and not s.frameworks,
            (_javascript_build,), (_javascript_test,), (_javascript_lint,)),
    Adapter("javascript", lambda s: s.languages == {"JavaScript"} and not s.node and not s.frameworks,
            (_javascript_build,), (), (_javascript_lint,)),
    Adapter("typescript", lambda s: bool(s.ts) and s.languages <= WEB | {"TypeScript"} and not s.frameworks,
            (_typescript_build, _javascript_build), (_javascript_test,), (_javascript_lint,)),
)


def _inspect(files):
    s = Sources(files)
    try:
        _inventory(s)
        _packages(s)
        _imports(s)
        _typescript(s)
        _test_layout(s)
        _assets(s)
        _python(s)
    except ExecutionError as error:
        s.issues.add(error.code)
    adapter = next((a for a in ADAPTERS if a.matches(s)), None) if not s.issues else None
    if adapter is None and not s.issues:
        s.issues.add("unsupported_project_layout")
    if adapter and any(len(adapter.plan(action, s)) > MAX_ACTION_COMMANDS for action in ("build", "test", "lint")):
        s.issues.add("command_count_limit")
        adapter = None
    return s, adapter


def detect(files: dict[str, bytes]) -> dict:
    source, adapter = _inspect(files)
    actions = [op for op in ("build", "test", "lint") if adapter and adapter.plan(op, source)]
    if adapter and adapter.server:
        actions.append("serve")
    return {"profile": adapter.profile if adapter else None, "status": "supported" if adapter else "unsupported",
            "languages": sorted(source.languages), "frameworks": sorted(source.frameworks),
            "diagnostics": sorted(source.issues | source.notes), "actions": actions}


def commands(files: dict[str, bytes], profile: str, action: str) -> list[tuple[str, ...]]:
    source, adapter = _inspect(files)
    if adapter is None or adapter.profile != profile or action not in ("build", "test", "lint"):
        _problem("unsupported_action")
    plan = adapter.plan(action, source)
    if not plan:
        _problem("unsupported_action")
    return plan


def server(files: dict[str, bytes], profile: str) -> tuple[str, str]:
    _, adapter = _inspect(files)
    if adapter is None or adapter.profile != profile or not adapter.server:
        _problem("unsupported_action")
    return adapter.server
