"""One-way, credential-free handoff from reviewed schedules to the separate lab."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from memory.task_observations import validate_observations
from .triggers import instant

PROFILES = frozenset({"improvement", "controlled-improvement", "model-evaluation", "model-discovery",
                      "tool-discovery", "dependency-advisories", "code-quality",
                      "dynamic-standard", "dynamic-deep"})
_ID = re.compile(r"[0-9a-f]{32}")
_PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
_SIGNAL = re.compile(r"[a-z][a-z0-9_]{0,47}")
MAX_RECEIPT = 4096
MAX_PENDING = 128
DEFAULT_LIMITS = {"max_candidates": 2, "wall_seconds": 60, "cpu_seconds": 20, "max_cost_usd": 0}
_LIMITS = {"max_candidates": (1, 2), "wall_seconds": (1, 120), "cpu_seconds": (1, 60), "max_cost_usd": (0, 0)}
_FIELDS = {"version", "id", "profile", "project", "schedule_id", "issued_at", "failure_signals"}
RESEARCH_SOURCES = frozenset({"hf-qwen-embeddings", "hf-baai-embeddings", "github-relay-dependencies",
                              "github-ruff-project", "github-ruff-release"})


def validate_research_sources(value):
    if (type(value) is not list or len(value) > 2 or any(type(k) is not str or k not in RESEARCH_SOURCES for k in value)
            or len(set(value)) != len(value)):
        raise ValueError("Choose at most two distinct named public metadata sources")
    return list(value)


def validate_limits(value):
    if (type(value) is not dict or value.keys() != _LIMITS.keys() or any(
        type(value[k]) is not int or not minimum <= value[k] <= maximum
        for k, (minimum, maximum) in _LIMITS.items()
    )):
        raise ValueError("Invalid controlled improvement limits")
    return dict(value)


def effective_limits(requested, operator=None):
    requested = validate_limits(requested)
    operator = validate_limits(DEFAULT_LIMITS if operator is None else operator)
    return {key: min(value, operator[key]) for key, value in requested.items()}


def validated(value):
    if type(value) is not dict or type(value.get("version")) is not int or value["version"] not in (1, 2):
        raise ValueError("Invalid lab request envelope")
    controlled = value["version"] == 2
    required = _FIELDS | {"limits", "observations"} if controlled else _FIELDS
    if not required <= value.keys() <= (required | {"research_sources"} if controlled else required):
        raise ValueError("Invalid lab request envelope")
    if (not all(isinstance(value[key], str) for key in ("id", "profile", "project", "schedule_id", "issued_at"))
            or not _ID.fullmatch(value["id"]) or not _ID.fullmatch(value["schedule_id"])
            or not _PROJECT.fullmatch(value["project"]) or value["profile"] not in PROFILES
            or controlled != (value["profile"] == "controlled-improvement")):
        raise ValueError("Invalid lab request scope")
    instant(value["issued_at"])
    counts = value["failure_signals"]
    if (type(counts) is not dict or len(counts) > 16 or any(
            type(key) is not str or not _SIGNAL.fullmatch(key) or type(number) is not int or not 1 <= number <= 100
            for key, number in counts.items())):
        raise ValueError("Invalid lab request signals")
    if controlled:
        if counts:
            raise ValueError("Controlled requests carry typed observations")
        validate_limits(value["limits"])
        validate_research_sources(value.get("research_sources", []))
        validate_observations(value["observations"], max_rows=8)
    return value


class LabOutbox:
    def __init__(self, root):
        self.root = Path(root)
        if not self.root.is_absolute():
            raise ValueError("Use an absolute path for the lab outbox")

    @contextmanager
    def _directory(self):
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise PermissionError("The lab outbox must be owned by the service with mode 0700")
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _binding(fd):
        info = os.fstat(fd)
        return sha256(f"{info.st_dev}:{info.st_ino}".encode()).hexdigest()

    def binding(self):
        with self._directory() as fd:
            return self._binding(fd)

    @staticmethod
    def _names(fd):
        with os.scandir(fd) as contents:
            names = []
            for index, entry in enumerate(contents):
                if index >= MAX_PENDING * 2:
                    raise ValueError("The lab outbox directory exceeds its entry limit")
                name = entry.name
                if name.endswith(".json") and _ID.fullmatch(name[:-5]):
                    names.append(name)
            return sorted(names)

    @staticmethod
    def _read(fd, name):
        file = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(file, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_RECEIPT):
                raise PermissionError("Invalid lab outbox file")
            raw = stream.read(MAX_RECEIPT + 1)
        if len(raw) > MAX_RECEIPT:
            raise ValueError("Lab request exceeds its byte limit")
        value = validated(json.loads(raw))
        if name != value["id"] + ".json":
            raise ValueError("Lab request identity does not match its filename")
        return value

    def publish(self, value, *, binding):
        value = validated(value)
        raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
        if len(raw) > MAX_RECEIPT:
            raise ValueError("Lab request exceeds its byte limit")
        name = value["id"] + ".json"
        with self._directory() as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self._binding(fd) != binding:
                raise PermissionError("The reviewed lab outbox has changed")
            names = self._names(fd)
            if name in names:
                if self._read(fd, name) != value:
                    raise PermissionError("The request identity already has a different envelope")
                return
            if len(names) >= MAX_PENDING:
                raise ValueError("The lab outbox reached its pending limit")
            temporary = "." + uuid4().hex + ".tmp"
            file = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(file, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            finally:
                os.unlink(temporary, dir_fd=fd)
            os.fsync(fd)

    def read(self):
        with self._directory() as fd:
            for name in self._names(fd):
                fcntl.flock(fd, fcntl.LOCK_SH)
                try:
                    value = self._read(fd, name)
                except (OSError, ValueError, RecursionError):
                    # Another consumer can remove a listed request. Invalid entries stay quarantined.
                    continue
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                yield value

    def acknowledge(self, value):
        name = validated(value)["id"] + ".json"
        with self._directory() as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                if self._read(fd, name) == value:
                    os.unlink(name, dir_fd=fd)
                    os.fsync(fd)
            except FileNotFoundError:
                pass
