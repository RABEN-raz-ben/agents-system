"""Revision-bound ES module checks. The trusted driver and compiler run inside OCI."""

import json
from pathlib import PurePosixPath

from .development_profiles import TEST_JS, _json
from .protocol import ExecutionError, fingerprint
from .repository_edits import NODE_SUFFIXES, eligible_source_path, node_source_paths, node_test_path


def _unsupported(message):
    raise ExecutionError("checks_unavailable", message)


def possible_test(name):
    p = PurePosixPath(name)
    return p.suffix in {".js", ".cjs", ".mjs", ".ts", ".tsx", ".jsx", ".cts", ".mts"} and (
        TEST_JS.search(name) is not None or p.stem == "test" or p.stem.startswith("test-")
        or p.stem.endswith((".test", ".spec", "-test", "_test"))
        or any(part in {"test", "__tests__"} for part in p.parts[:-1]))


def inventory(files):
    """Reject omitted Node cases/configurations instead of substituting an easier check."""
    source = sorted(node_source_paths(files))
    tests = sorted(p for p in files if node_test_path(p))
    if not source or not tests or len(source) > 64 or len(tests) > 24:
        _unsupported("The Node profile requires bounded ES module sources and sealed .test.js or .test.mjs files")
    for name in files:
        p = PurePosixPath(name)
        if name in source or name in tests:
            continue
        if possible_test(name) or name.endswith(NODE_SUFFIXES) and eligible_source_path(name):
            _unsupported("The project contains an unsupported source or test layout")
        if p.name in {"package.json", "tsconfig.json"} and name != p.name:
            _unsupported("Nested Node project configuration requires separate review")
    package = _json(files["package.json"]) if "package.json" in files else {}
    if (any(name.endswith(".js") for name in [*source, *tests]) and package.get("type") != "module"
            or package.keys() & {"imports", "workspaces"}):
        _unsupported("The Node repository profile requires ordinary ES modules")
    scripts = package.get("scripts", {})
    if (not isinstance(scripts, dict) or any(k in scripts for k in ("pretest", "posttest"))
            or scripts.get("test", "node --test") != "node --test"):
        _unsupported("The declared test command requires a separately reviewed profile")
    if "tsconfig.json" in files:
        config = _json(files["tsconfig.json"])
        options = config.get("compilerOptions", {})
        permitted = {"strict": {True}, "noEmit": {True}, "skipLibCheck": {True},
                     "module": {"es2020", "esnext"}, "target": {"es2020"}, "moduleResolution": {"node"}}
        typed = sorted(name for name in source if name.endswith(".ts"))
        if (config.keys() - {"compilerOptions", "files", "include"} or not isinstance(options, dict)
                or any(name not in permitted or type(value) not in (str, bool)
                       or (value.lower() if isinstance(value, str) else value) not in permitted[name]
                       for name, value in options.items())
                or config.get("include", ["**/*.ts"]) != ["**/*.ts"]
                or not isinstance(config.get("files", typed), list)
                or any(not isinstance(name, str) for name in config.get("files", typed))
                or sorted(config.get("files", typed)) != typed):
            _unsupported("The TypeScript compiler configuration requires a separately reviewed profile")
    return {"source": source, "tests": tests}


def verify(sandbox, files, cancel):
    inputs = inventory(files)
    manifest = json.dumps(inputs, separators=(",", ":"))
    if len(manifest) > 12000:
        _unsupported("Node source inventory exceeds the fixed runner limit")
    staged = {name: files[name] for name in [*inputs["source"], *inputs["tests"]]}
    result = sandbox.run_development(staged, ("repository-node-test", manifest), timeout=45, cancel=cancel,
                                     artifacts=(), wheels=None)
    summary = {}
    try:
        summary = json.loads(result.stdout)
    except (ValueError, RecursionError):
        pass
    valid = (isinstance(summary, dict) and set(summary) == {"declared", "run", "failures", "failed"}
             and all(type(summary[key]) is int for key in ("declared", "run", "failures"))
             and 0 < summary["declared"] == summary["run"] <= 200 and 0 <= summary["failures"] <= summary["run"]
             and isinstance(summary["failed"], list) and len(summary["failed"]) == min(summary["failures"], 4)
             and all(isinstance(label, str) and 0 < len(label) <= 80 for label in summary["failed"])
             and result.exit_code == (1 if summary["failures"] else 0))
    ok = valid and not summary["failures"]
    counts = {"run": summary["run"] if valid else 0, "failures": summary["failures"] if valid else 0,
              "errors": 0 if valid else 1, "skipped": 0, "expected_failures": 0, "unexpected_successes": 0}
    return {"ok": ok, "source_sha256": fingerprint(files), "tests": counts, "argv": ["node", "--test"],
            "exit_code": result.exit_code, "duration_ms": result.duration_ms, "declared_cases": counts["run"],
            "diagnostic": "passed" if ok else "tests_failed" if valid else "node_profile_check_failed",
            "failure_tests": summary["failed"] if valid else [], "failure_details": []}
