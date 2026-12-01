"""Shared validation for the private broker socket and source proposals."""

import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict, Field
from typing import Annotated, Literal

VERSION = 1
FRAME_LIMIT = 480_000
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
SHA = re.compile(r"[a-f0-9]{64}")
_SOURCE_PART = re.compile(r"[A-Za-z0-9_@][A-Za-z0-9_@.+-]{0,95}")
_DEPLOY_DOTFILES = {
    ".dockerignore", ".editorconfig", ".env.example", ".flake8", ".gitattributes", ".github", ".gitignore",
    ".prettierignore", ".prettierrc", ".prettierrc.json", ".stylelintrc", ".stylelintrc.json",
}
_EXCLUDED_PARTS = {"node_modules", "__pycache__", "venv", "tokens", "secrets", "vendor", "id_rsa", "id_ed25519"}
_PRIVATE_SUFFIXES = (".pem", ".key", ".pfx", ".sqlite", ".sqlite3")
MAX_CHANGE_BYTES = 64_000
MAX_FILE_BYTES = 256 * 1024
MAX_PROJECT_BYTES = 4 * 1024 * 1024
MAX_FILES = 256
MAX_TREE_ENTRIES = 1024


class ExecutionError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Envelope(Strict):
    version: Literal[1]
    project: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")]
    operation: Annotated[str, Field(pattern=r"^[a-z][a-z_.]{0,47}$")]
    arguments: dict


class SourceEdit(Strict):
    path: Annotated[str, Field(min_length=1, max_length=180)]
    content: Annotated[str, Field(max_length=32000)]
    expected_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None


class Candidate(Strict):
    base: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    edits: list[SourceEdit] = Field(max_length=24)
    worktree: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")] | None = None


def encode(value):
    data = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
    if len(data) + 1 > FRAME_LIMIT:
        raise ExecutionError("limit", "The execution broker message exceeds its byte limit")
    return data + b"\n"


def source_path(path):
    if not isinstance(path, str) or not 1 <= len(path) <= 180:
        raise ExecutionError("invalid_path", "Invalid source path")
    parts = path.split("/")
    if len(parts) > 8 or any(
        not (part in _DEPLOY_DOTFILES or _SOURCE_PART.fullmatch(part))
        or part.casefold() in _EXCLUDED_PARTS or part.casefold().endswith(_PRIVATE_SUFFIXES)
        or part.endswith(".") for part in parts
    ):
        raise ExecutionError("invalid_path", "The source path is outside the permitted project tree")
    return path


def validate_tree_paths(paths):
    entries = {}
    for path in paths:
        parts = source_path(path).split("/")
        for depth in range(1, len(parts) + 1):
            name = "/".join(parts[:depth])
            entry = (name, depth == len(parts))
            if entries.setdefault(name.casefold(), entry) != entry:
                raise ExecutionError("conflict", "Source paths conflict by case or entry type")
        if len(entries) > MAX_TREE_ENTRIES:
            raise ExecutionError("limit", "The source tree has too many entries")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(snapshot):
    # Hash paths and per-file hashes in canonical order.
    metadata = [(path, digest(content)) for path, content in sorted(snapshot.items())]
    return digest(json.dumps(metadata, separators=(",", ":"), ensure_ascii=True).encode())


def source_revision(files, wheels):
    return digest((fingerprint(files) + fingerprint(wheels)).encode())


def apply_edits(files, edits):
    candidate = dict(files)
    seen = set()
    total = 0
    for edit in edits:
        path = source_path(edit.path)
        case_key = path.casefold()
        if case_key in seen or any(name.casefold() == case_key and name != path for name in files):
            raise ExecutionError("conflict", "Two source edits target the same portable path")
        seen.add(case_key)
        previous = files.get(path)
        actual = digest(previous) if previous is not None else None
        if actual != edit.expected_sha256:
            raise ExecutionError("conflict", "The proposed edit does not match the current source revision")
        content = edit.content.encode("utf-8")
        if b"\0" in content:
            raise ExecutionError("invalid_source", "Invalid source text")
        total += len(content)
        if total > MAX_CHANGE_BYTES:
            raise ExecutionError("limit", "The proposed source changes exceed the byte limit")
        candidate[path] = content
    if len(candidate) > MAX_FILES or sum(map(len, candidate.values())) > MAX_PROJECT_BYTES:
        raise ExecutionError("limit", "The candidate exceeds the project limits")
    validate_tree_paths(candidate)
    return candidate
