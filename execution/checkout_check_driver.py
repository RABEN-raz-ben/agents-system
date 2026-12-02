"""Trusted entry for an operator-registered pinned checkout, executed only inside OCI."""

import importlib
from importlib.machinery import NamespaceLoader, SourceFileLoader
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from types import CodeType, FunctionType, ModuleType
import unittest


def candidate_function(root, filename, symbol):
    """Resolve a qualified export to the exact declaration compiled from the checked Git tree."""
    root = root.resolve(strict=True)
    target = root / filename
    if target != target.resolve(strict=True) or not target.is_relative_to(root) or target.suffix != ".py":
        raise ValueError("Invalid probe path")
    components = target.relative_to(root).with_suffix("").parts
    if not all(part.isidentifier() for part in (*components, symbol)):
        raise ValueError("Invalid probe name")

    # Capture the declaration before any package initialization can run.
    original = target.read_bytes()
    program = compile(original, str(target), "exec", dont_inherit=True)
    definitions = [c for c in program.co_consts if isinstance(c, CodeType) and c.co_qualname == symbol]
    if len(definitions) != 1:
        raise ValueError("The registered function needs a unique top-level definition")
    expected_code = definitions[0]

    def check_spec(spec, source, package_dir):
        if spec is None:
            raise ValueError("Candidate import is unavailable")
        if source is not None:
            if (source != source.resolve(strict=True) or type(spec.loader) is not SourceFileLoader
                    or spec.origin != str(source) or spec.loader.path != str(source)):
                raise ValueError("Import resolved outside the candidate source")
        elif spec.origin is not None or type(spec.loader) not in (type(None), NamespaceLoader):
            raise ValueError("Expected a candidate namespace package")
        if package_dir is not None:
            if tuple(spec.submodule_search_locations or ()) != (str(package_dir),):
                raise ValueError("Import resolves through a different package directory")
        elif spec.submodule_search_locations is not None:
            raise ValueError("The selected source resolves as a package")

    for length in range(1, len(components) + 1):
        name = ".".join(components[:length])
        directory = root.joinpath(*components[:length]) if length < len(components) else None
        source = directory / "__init__.py" if directory else target
        if directory and not source.exists():
            source = None
        check_spec(find_spec(name), source, directory)
        module = importlib.import_module(name)
        if type(module) is not ModuleType:
            raise ValueError("Unexpected registered module")
        check_spec(module.__spec__, source, directory)
        if directory is not None and tuple(vars(module).get("__path__", ())) != (str(directory),):
            raise ValueError("Loaded package points outside the candidate tree")
        if source is not None and vars(module).get("__file__") != str(source):
            raise ValueError("Loaded module differs from the candidate file")

    fn = vars(module).get(symbol)
    if (type(fn) is not FunctionType or fn.__globals__ is not vars(module) or fn.__module__ != name
            or fn.__name__ != symbol or fn.__qualname__ != symbol or fn.__code__.co_filename != str(target)
            or fn.__code__.co_firstlineno != expected_code.co_firstlineno or fn.__code__ != expected_code
            or target.read_bytes() != original):
        raise ValueError("Loaded callable differs from the registered candidate declaration")
    return fn


def main():
    lane, expected_tree, *extras = sys.argv[1:]
    # Make Git-based project checks possible without exposing host refs, remotes,
    # hooks or credentials. Refuse to test if the staged bytes/modes differ.
    git = ("git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false",
           "-c", "user.name=Checkout verifier", "-c", "user.email=checkout@localhost")
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    for args in (("init", "--quiet", "--template=", "--initial-branch=main"), ("add", "--force", "--all")):
        subprocess.run((*git, *args), check=True, env=env, stdout=subprocess.DEVNULL, timeout=15)
    tree = subprocess.check_output((*git, "write-tree"), text=True, env=env, timeout=15).strip()
    if tree != expected_tree:
        raise SystemExit("The complete checkout differs from the approved Git tree")
    subprocess.run((*git, "commit", "--quiet", "--allow-empty", "-m", "Verified checkout"),
                   check=True, env=env, timeout=15)
    root = Path.cwd()
    sys.path.insert(0, str(root))
    if lane == "registered-node":
        code, *arguments = extras
        return subprocess.run(("node", "-e", code, *arguments), check=False).returncode
    if lane == "protected-function":
        filename, symbol, inputs = extras
        try:
            fn = candidate_function(root, filename, symbol)
        except (ImportError, AttributeError, OSError, TypeError, ValueError, SyntaxError):
            return 1
        result = [fn(*args) for args in json.loads(inputs)]
        payload = json.dumps(result, allow_nan=False, separators=(",", ":"))
        if len(payload) > 16384:
            return 1
        print(payload)
        return 0
    if lane in ("unit", "integration"):
        from scripts.test_offline import discover_lanes
        suite = discover_lanes()[lane]
    elif lane == "discover":
        suite = unittest.defaultTestLoader.discover(str(root))
    else:
        raise SystemExit("Unsupported checkout check")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() and not result.skipped else 1


if __name__ == "__main__":
    sys.exit(main())
