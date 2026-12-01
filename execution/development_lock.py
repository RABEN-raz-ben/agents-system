"""Resolve a bounded Python snapshot to reviewed, exact wheels without I/O."""

from dataclasses import dataclass
from pathlib import PurePosixPath
import re
import tomllib
from types import MappingProxyType

from .protocol import ExecutionError, MAX_FILES


@dataclass(frozen=True)
class Wheel:
    """Trusted catalog entry. Requires lists exact, unconditional runtime dependencies."""

    name: str
    version: str
    filename: str
    url: str
    sha256: str
    size: int
    requires: tuple[tuple[str, str], ...] = ()


CATALOG = MappingProxyType({
    ("bottle", "0.13.4"): Wheel(
        name="bottle", version="0.13.4", filename="bottle-0.13.4-py2.py3-none-any.whl",
        url="https://files.pythonhosted.org/packages/83/f6/b55ec74cfe68c6584163faa311503c20b0da4c09883a41e8e00d6726c954/bottle-0.13.4-py2.py3-none-any.whl",
        sha256="045684fbd2764eac9cdeb824861d1551d113e8b683d8d26e296898d3dd99a12e", size=103807,
    ),
})

# Matches the project's approved wheel cache and networkless staging limits.
MAX_WHEELS = 4
MAX_WHEEL_BYTES = 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024
MAX_LINES = 256
MAX_LINE_BYTES = 512
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,94}[A-Za-z0-9])?"
_VERSION = r"[0-9][A-Za-z0-9._!+-]{0,62}"
_PIN = re.compile(rf"({_NAME})==({_VERSION})")
_LOCK = re.compile(rf"({_NAME})==({_VERSION})[ \t]+--hash=sha256:([0-9a-f]{{64}})")
_PYPI_DIR = r"https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}/"
_ALTERNATE = {
    "setup.py", "setup.cfg", "pipfile", "pipfile.lock", "uv.lock", "uv.toml", "poetry.lock", "pdm.lock",
    "pdm.toml", "hatch.toml", "environment.yml", "environment.yaml", "conda-lock.yml", "pixi.toml", "pixi.lock",
}
_METADATA = {"name", "version", "description", "readme", "authors", "maintainers", "license", "license-files",
             "keywords", "classifiers", "urls", "dependencies", "optional-dependencies", "dynamic"}


def _unsupported():
    raise ExecutionError("unsupported_manifest", "Use the root requirements manifest and its reviewed wheel lock")


def _invalid():
    raise ExecutionError("invalid_lock", "The requirements manifest and SHA-256 lock must contain matching exact pins")


def _unapproved():
    raise ExecutionError("unapproved_dependency", "The dependency or its version lacks a reviewed wheel")


def _text(content):
    if not isinstance(content, bytes):
        _invalid()
    if len(content) > MAX_MANIFEST_BYTES:
        raise ExecutionError("limit", "Dependency manifest exceeds its byte limit")
    try:
        return content.decode("utf-8")
    except UnicodeError:
        _invalid()


def _supported_manifests(files):
    if not isinstance(files, dict) or len(files) > MAX_FILES:
        raise ExecutionError("limit", "Dependency inspection requires a bounded project snapshot")
    for path in files:
        if not isinstance(path, str) or len(path) > 180:
            _unsupported()
        parts = PurePosixPath(path.casefold()).parts
        if not parts:
            _unsupported()
        name = parts[-1]
        if name in {"requirements.txt", "requirements.lock", "pyproject.toml"}:
            if path != name:
                _unsupported()
        elif (name in _ALTERNATE or re.fullmatch(r"pylock(?:\..+)?\.toml", name)
              or re.fullmatch(r"(?:requirements|constraints).*\.(?:txt|in|lock)", name)
              or any(part in {"requirements", "constraints"} for part in parts[:-1]) and name.endswith((".txt", ".in"))):
            _unsupported()
    if "pyproject.toml" not in files:
        return
    try:
        pyproject = tomllib.loads(_text(files["pyproject.toml"]))
    except (ValueError, RecursionError):
        _unsupported()
    project = pyproject.get("project", {})
    tool = pyproject.get("tool", {})
    if (pyproject.keys() - {"project", "tool"} or not isinstance(project, dict) or project.keys() - _METADATA
            or project.get("dependencies", []) != [] or project.get("optional-dependencies", {}) != {}
            or project.get("dynamic", []) != [] or tool != {}):
        _unsupported()


def _pins(content, *, locked):
    lines = _text(content).replace("\r\n", "\n").split("\n")
    if len(lines) > MAX_LINES or any(len(line.encode()) > MAX_LINE_BYTES for line in lines):
        raise ExecutionError("limit", "Dependency manifest exceeds its line limit")
    result = {}
    for line in lines:
        if any(ord(char) < 32 and char != "\t" for char in line):
            _invalid()
        line = line.strip(" \t")
        if not line or line.startswith("#"):
            continue
        entry = (_LOCK if locked else _PIN).fullmatch(line)
        if not entry:
            _invalid()
        name = re.sub(r"[-_.]+", "-", entry[1]).lower()
        if name in result:
            _invalid()
        result[name] = (entry[2], entry[3] if locked else None)
        if len(result) > MAX_WHEELS:
            raise ExecutionError("limit", "At most four reviewed wheels can be staged per project")
    return result


def _wheel(name, version):
    wheel = CATALOG.get((name, version))
    if wheel is None or (wheel.name, wheel.version) != (name, version):
        _unapproved()
    filename = re.escape(name.replace("-", "_") + "-" + version) + r"-(?:py3|py2\.py3)-none-any\.whl"
    if (not re.fullmatch(filename, wheel.filename)
            or not re.fullmatch(_PYPI_DIR + re.escape(wheel.filename), wheel.url)
            or not re.fullmatch(r"[0-9a-f]{64}", wheel.sha256)
            or type(wheel.size) is not int or not 0 < wheel.size <= MAX_WHEEL_BYTES):
        _unapproved()
    return wheel


def resolve(files):
    """Return catalog-derived acquisition rows. Each manifest pin includes every transitive pin."""
    _supported_manifests(files)
    if "requirements.lock" in files and "requirements.txt" not in files:
        _invalid()
    declared = _pins(files.get("requirements.txt", b""), locked=False)
    locked = _pins(files.get("requirements.lock", b""), locked=True)
    if declared.keys() != locked.keys():
        _invalid()
    rows = []
    for name, (version, _) in sorted(declared.items()):
        locked_version, checksum = locked[name]
        if locked_version != version:
            _invalid()
        wheel = _wheel(name, version)
        if checksum != wheel.sha256:
            raise ExecutionError("digest_mismatch", "The lock digest differs from the reviewed wheel")
        # Every declared wheel is checked. Requiring every direct edge at its exact
        # reviewed version establishes closure without contacting a package resolver.
        for required_name, required_version in wheel.requires:
            _wheel(required_name, required_version)
            if declared.get(required_name) != (required_version, None):
                _invalid()
        rows.append({"name": wheel.name, "version": wheel.version, "filename": wheel.filename,
                     "url": wheel.url, "sha256": wheel.sha256, "size": wheel.size})
    return rows
