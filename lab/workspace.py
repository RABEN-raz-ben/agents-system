"""Build and measure one file from a reviewed Relay revision in disposable workspaces."""

from __future__ import annotations

import ast
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory


TARGET = "memory/retrieval.py"
_COMMIT = re.compile(r"[a-f0-9]{40}")
_CASE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}")
_MAX_SOURCE = 32_000
_MAX_TREE = 16 * 1024 * 1024
_MAX_ENTRIES = 4096
_MAX_INPUT = 180_000
_MAX_RANKINGS = 70_000
_GIT_ENV = {
    "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    "LANG": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "file",
    "GIT_OPTIONAL_LOCKS": "0",
}
_RUNNER = b"""
import json
from pathlib import Path

from candidate import index_terms, rank

cases = json.loads(Path("observations.json").read_text(encoding="utf-8"))
out = {}
for case in cases:
    rows = [(doc["id"], term, weight) for doc in case["documents"]
            for term, weight in index_terms(doc["title"], doc["content"])]
    out[case["id"]] = [identifier for identifier, _ in rank(rows, case["query"], case.get("limit", 3))]
Path("rankings.json").write_text(json.dumps(out), encoding="utf-8")
"""


def _digest(value):
    return sha256(value).hexdigest()


def _source(data):
    if isinstance(data, str):
        try:
            data = data.encode("utf-8")
        except UnicodeError:
            raise ValueError("Candidate source must be UTF-8") from None
    if type(data) is not bytes or not 1 <= len(data) <= _MAX_SOURCE or b"\0" in data:
        raise ValueError("Candidate source is outside the byte limit")
    try:
        ast.parse(data.decode("utf-8"), filename=TARGET)
    except (UnicodeError, SyntaxError, RecursionError):
        raise ValueError("Candidate source is not valid UTF-8 Python") from None
    return data


def _private_directory(path, *, create=True):
    target = Path(path).absolute()
    if create:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("The lab workspace must be private to its owner")
    finally:
        os.close(descriptor)
    return target.resolve()


def _regular_source(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_SOURCE:
            raise ValueError("The reviewed target is not a bounded regular source file")
        return _source(file.read(_MAX_SOURCE + 1))


@dataclass(frozen=True)
class PreparedCandidate:
    base_commit: str
    baseline_source: bytes
    candidate_source: bytes
    patch: bytes
    worktree: Path

    def receipt(self):
        return {
            "base_commit": self.base_commit,
            "target": TARGET,
            "baseline_sha256": _digest(self.baseline_source),
            "candidate_sha256": _digest(self.candidate_source),
            "patch_sha256": _digest(self.patch),
            "workspace": "detached-private-worktree",
        }

    def as_dict(self):
        return {**self.receipt(), "worktree": str(self.worktree)}


class CandidateWorkspace:
    """A private shallow Git repository keeps all writes away from the original checkout."""

    def __init__(self, repository, trusted_commit, root):
        if not isinstance(trusted_commit, str) or not _COMMIT.fullmatch(trusted_commit):
            raise ValueError("Pin the lab to a full locally reviewed Git commit")
        self.repository = Path(repository).resolve(strict=True)
        self.commit = trusted_commit
        self.root = _private_directory(root)
        self.git = shutil.which("git", path=_GIT_ENV["PATH"])
        if not self.git:
            raise RuntimeError("Git is required for isolated candidate source")

    def _git(self, directory, *args):
        invocation = [self.git, "-c", "core.hooksPath=" + os.devnull,
                      "-c", "protocol.file.allow=always", "-c", "submodule.recurse=false",
                      "-C", str(directory), *args]
        try:
            result = subprocess.run(invocation, env=_GIT_ENV, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError("The local Git candidate operation did not complete") from None
        return result.stdout

    def _review_tree(self):
        raw = self._git(self.repository, "ls-tree", "-r", "-z", "-l", self.commit)
        entries = raw.rstrip(b"\0").split(b"\0")
        if len(entries) > _MAX_ENTRIES:
            raise ValueError("The reviewed source tree exceeds its entry limit")
        total, target = 0, False
        for entry in entries:
            fields, separator, path = entry.partition(b"\t")
            if not separator:
                raise ValueError("Invalid reviewed Git source tree")
            mode, kind, _, size = fields.split()
            if kind == b"commit":
                # Gitlinks have no materialized source and submodule recursion stays disabled.
                continue
            if kind != b"blob" or not size.isdigit():
                raise ValueError("Invalid reviewed Git tree entry")
            total += int(size)
            if path == TARGET.encode("ascii"):
                target = mode in {b"100644", b"100755"} and int(size) <= _MAX_SOURCE
        if total > _MAX_TREE or not target:
            raise ValueError("Reviewed source exceeds the lab scope or size limit")

    def baseline(self):
        self._review_tree()
        return _source(self._git(self.repository, "show", f"{self.commit}:{TARGET}"))

    @contextmanager
    def prepare(self, replacement_source):
        candidate = _source(replacement_source)
        baseline = self.baseline()
        if baseline == candidate:
            raise ValueError("A candidate must make a measurable source change")
        with TemporaryDirectory(prefix="candidate-", dir=self.root) as directory:
            workspace = Path(directory)
            bare = workspace / "objects.git"
            tree = workspace / "tree"
            self._git(workspace, "init", "--bare", "--template=", str(bare))
            self._git(bare, "fetch", "--depth=1", "--no-tags", "--no-recurse-submodules",
                      "--no-write-fetch-head", str(self.repository), self.commit)
            self._git(bare, "worktree", "add", "--detach", str(tree), self.commit)
            if _regular_source(tree / TARGET) != baseline:
                raise RuntimeError("The isolated Git worktree differs from the reviewed source")
            flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_TRUNC
            descriptor = os.open(tree / TARGET, flags)
            with os.fdopen(descriptor, "wb") as file:
                file.write(candidate)
            if self._git(tree, "status", "--porcelain=v1", "-z", "--untracked-files=all") != b" M " + TARGET.encode() + b"\0":
                raise RuntimeError("Candidate modified files outside the reviewed source scope")
            patch = self._git(tree, "diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--", TARGET)
            if not patch or len(patch) > 2 * _MAX_SOURCE + 4096:
                raise RuntimeError("Unable to prepare bounded candidate patch evidence")
            yield PreparedCandidate(self.commit, baseline, candidate, patch, tree)


def _bounded_text(value, limit):
    if type(value) is not str or "\0" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeError:
        return False


def _identifier(value):
    return type(value) is str and _CASE.fullmatch(value) is not None


def _observations(cases):
    if type(cases) is not list or not 1 <= len(cases) <= 64:
        raise ValueError("Provide a bounded list of retrieval observations")
    identifiers = {}
    for case in cases:
        if (type(case) is not dict or set(case) - {"limit"} != {"id", "query", "documents"}
                or not _identifier(case["id"]) or case["id"] in identifiers
                or not _bounded_text(case["query"], 1600) or not case["query"].strip()
                or type(case["documents"]) is not list or not 1 <= len(case["documents"]) <= 32):
            raise ValueError("Candidate input must contain queries and documents without answer keys")
        limit = case.get("limit", 3)
        if type(limit) is not int or not 1 <= limit <= 5:
            raise ValueError("Retrieval ranking limit exceeds its range")
        document_ids = set()
        for doc in case["documents"]:
            if (type(doc) is not dict or set(doc) != {"id", "title", "content"}
                    or not _identifier(doc["id"]) or doc["id"] in document_ids
                    or not _bounded_text(doc["title"], 320) or not _bounded_text(doc["content"], 4000)):
                raise ValueError("Invalid document observation")
            document_ids.add(doc["id"])
        identifiers[case["id"]] = (document_ids, limit)
    payload = json.dumps(cases, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > _MAX_INPUT:
        raise ValueError("Candidate observations exceed their byte limit")
    return payload, identifiers


def _no_duplicates(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate candidate result")
    return values


def verify_retrieval(sandbox, source, cases, *, timeout=25):
    """Measure candidate-owned rankings. Grading remains with the trusted caller."""
    if type(timeout) is not int or not 1 <= timeout <= 45:
        raise ValueError("Candidate verification exceeds its time ceiling")
    payload, expected = _observations(cases)
    result = sandbox.run({"candidate.py": _source(source), "observations.json": payload, "runner.py": _RUNNER},
                         ("python", "runner.py"), artifacts=("rankings.json",), timeout=timeout)
    if result.exit_code or set(result.artifacts) != {"rankings.json"}:
        raise RuntimeError("The isolated retrieval candidate did not produce rankings")
    raw = result.artifacts["rankings.json"]
    if type(raw) is not bytes or len(raw) > _MAX_RANKINGS:
        raise ValueError("Candidate rankings exceed their byte limit")
    try:
        rankings = json.loads(raw, object_pairs_hook=_no_duplicates)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Candidate returned invalid rankings JSON") from None
    if type(rankings) is not dict or set(rankings) != set(expected):
        raise ValueError("Candidate results did not cover the evaluation observations")
    for case, ranking in rankings.items():
        document_ids, limit = expected[case]
        if (type(ranking) is not list or len(ranking) > limit
                or any(not _identifier(value) or value not in document_ids for value in ranking)
                or len(ranking) != len(set(ranking))):
            raise ValueError("Candidate returned invalid ranked document IDs")
    return {"rankings": rankings, "duration_ms": result.duration_ms, "image": getattr(sandbox, "image", None)}


def evaluate_retrieval(sandbox, source, cases, *, timeout=25):
    return verify_retrieval(sandbox, source, cases, timeout=timeout)["rankings"]


def draft_review(candidate, evidence, *, generated=False):
    """Render an offline PR description. Publication remains an operator action."""
    receipt = candidate.receipt()
    data = json.dumps(evidence, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    if len(data.encode()) > 48_000:
        raise ValueError("Review evidence exceeds its size limit")
    scope = ("Review the generated text normalizer for the pinned lexical retrieval module." if generated else
             "Scope: preserve Hebrew words across pointed and unpointed note search.")
    return "\n".join([
        "# Candidate for Relay review", "", scope,
        "", f"Reviewed base: `{receipt['base_commit']}`", f"Source file: `{receipt['target']}`",
        f"Candidate SHA-256: `{receipt['candidate_sha256']}`", f"Patch SHA-256: `{receipt['patch_sha256']}`",
        "", "## Independent evaluation", "", "<pre>",
        data.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), "</pre>",
        "", "## Review and rollback", "",
        "Review the exact patch and independent evidence. Revert this source patch to restore the reviewed baseline.",
        "An operator owns Git commit, publication, deployment and state rollback.", "",
    ])
