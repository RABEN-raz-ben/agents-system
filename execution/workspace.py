"""Broker-held source trees. Build processes receive copies and cannot edit these trees."""

from __future__ import annotations

import difflib
import fcntl
import hashlib
import os
import re
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .protocol import (ExecutionError, MAX_FILE_BYTES, MAX_FILES, MAX_PROJECT_BYTES, MAX_TREE_ENTRIES,
                       source_path, validate_tree_paths)
from .source_index import dependencies, search
from .repository_adoption import AdoptionHistory
from .workspace_git import WorkspaceGit, worktree_name


MAX_DIFF_BYTES = 32 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _text_bytes(value: str) -> bytes:
    if not isinstance(value, str) or "\x00" in value or len(value) > MAX_FILE_BYTES:
        raise ValueError("Expected bounded UTF-8 source text")
    encoded = value.encode("utf-8")
    if len(encoded) > MAX_FILE_BYTES:
        raise ValueError("Source file exceeds its byte limit")
    return encoded


def _bounded_diff(path: str, before: bytes | None, after: bytes) -> dict:
    old = (before or b"").decode("utf-8").splitlines(keepends=True)
    new = after.decode("utf-8").splitlines(keepends=True)
    if len(old) + len(new) > 4000:
        return {"path": path, "diff": "", "truncated": True}
    lines = difflib.unified_diff(old, new, fromfile=f"a/{path}" if before is not None else "/dev/null",
                                 tofile=f"b/{path}")
    data = bytearray()
    for line in lines:
        encoded = (line if line.endswith("\n") else line + "\n\\ No newline at end of file\n").encode("utf-8")
        if len(data) + len(encoded) > MAX_DIFF_BYTES:
            return {"path": path, "diff": data.decode("utf-8"), "truncated": True}
        data.extend(encoded)
    return {"path": path, "diff": data.decode("utf-8"), "truncated": False}


class ProjectWorkspace:
    """A private project root selected by the broker, with separate Git worktrees."""

    def __init__(self, root):
        self.root = Path(root).absolute()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.tree = self.root / "source"
        self.worktrees = self.root / "worktrees"
        self.adoptions = AdoptionHistory(self)
        with self._locked():
            for directory in (self.tree, self.worktrees):
                directory.mkdir(mode=0o700, exist_ok=True)
                os.close(os.open(directory, DIR_FLAGS))
        self.git = WorkspaceGit(self.root, self.tree, self.worktrees)

    @contextmanager
    def _locked(self):
        project_fd = os.open(self.root, DIR_FLAGS)
        try:
            fd = os.open(".source.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=project_fd)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise PermissionError("Invalid broker workspace lock")
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError("Project workspace is busy") from None
                self.adoptions.recover()
                yield
            finally:
                os.close(fd)
        finally:
            os.close(project_fd)

    def _tree(self, worktree):
        if worktree is None:
            return self.tree
        return self.git.existing_worktree(worktree_name(worktree))

    @staticmethod
    def _require_spelling(parent, name):
        if any(entry != name and entry.casefold() == name.casefold() for entry in os.listdir(parent)):
            raise ValueError("Source path casing would conflict with another entry")

    @contextmanager
    def _parent(self, tree, path, *, create=False):
        parts = source_path(path).split("/")
        fd = os.open(tree, DIR_FLAGS)
        try:
            for part in parts[:-1]:
                self._require_spelling(fd, part)
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
            self._require_spelling(fd, parts[-1])
            yield fd, parts[-1]
        finally:
            os.close(fd)

    @staticmethod
    def _read(parent, name):
        fd = os.open(name, FILE_FLAGS, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise PermissionError("Source files must be regular files without extra links")
            if before.st_size > MAX_FILE_BYTES:
                raise ValueError("Source file exceeds its byte limit")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                data = handle.read(MAX_FILE_BYTES + 1)
            after = os.fstat(fd)
        finally:
            os.close(fd)
        if (len(data) > MAX_FILE_BYTES or len(data) != before.st_size
                or after.st_ctime_ns != before.st_ctime_ns or b"\x00" in data):
            raise ValueError("Source file is binary, oversized or changed while reading")
        data.decode("utf-8")
        return data

    def _read_path(self, tree, path):
        with self._parent(tree, path) as (fd, name):
            return self._read(fd, name)

    def _inventory(self, tree):
        found = {}
        entries_seen, total = 0, 0

        def visit(directory, prefix):
            nonlocal entries_seen, total
            with os.scandir(directory) as entries:
                for entry in entries:
                    entries_seen += 1
                    if entries_seen > MAX_TREE_ENTRIES:
                        raise ValueError("Project workspace entry limit reached")
                    path = prefix + entry.name
                    try:
                        source_path(path)
                    except ExecutionError:
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        child = os.open(entry.name, DIR_FLAGS, dir_fd=directory)
                        try:
                            visit(child, path + "/")
                        finally:
                            os.close(child)
                    elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                        if len(found) >= MAX_FILES or total + info.st_size > MAX_PROJECT_BYTES:
                            raise ValueError("Project workspace size limit reached")
                        data = self._read(directory, entry.name)
                        found[path] = data
                        total += len(data)

        fd = os.open(tree, DIR_FLAGS)
        try:
            visit(fd, "")
        finally:
            os.close(fd)
        validate_tree_paths(found)
        return dict(sorted(found.items())), entries_seen

    def _snapshot(self, tree):
        return self._inventory(tree)[0]

    def snapshot(self, *, worktree=None) -> dict[str, bytes]:
        with self._locked():
            return self._snapshot(self._tree(worktree))

    def review_verified(self, request, verified_files, wheels):
        with self._locked():
            return self.adoptions.handle("review", request, verified_files, wheels)

    def remember_verified(self, request, verified_files, wheels):
        with self._locked():
            return self.adoptions.handle("remember", request, verified_files, wheels)

    def adopt_verified(self, request, verified_files, wheels):
        with self._locked():
            return self.adoptions.handle("adopt", request, verified_files, wheels)

    def rollback_verified(self, request, wheels):
        with self._locked():
            return self.adoptions.handle("rollback", request, None, wheels)

    @staticmethod
    def _require_digest(current, expected):
        if expected is None:
            if current is not None:
                raise FileExistsError("Source file already exists")
            return
        if not isinstance(expected, str) or not _DIGEST.fullmatch(expected):
            raise ValueError("Expected a SHA-256 digest or null")
        if current is None or hashlib.sha256(current).hexdigest() != expected:
            raise ValueError("Source file changed since it was read")

    def _save(self, tree, path, data, expected):
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("Source file exceeds its byte limit")
        files, entries = self._inventory(tree)
        old = files.get(path)
        self._require_digest(old, expected)
        # Allow for every missing parent as well as one reserved entry for publication staging.
        needed = source_path(path).count("/") + 2 if old is None else 1
        if (entries + needed > MAX_TREE_ENTRIES or (old is None and len(files) >= MAX_FILES)
                or sum(map(len, files.values())) - len(old or b"") + len(data) > MAX_PROJECT_BYTES):
            raise ValueError("Project workspace size limit reached")
        with self._parent(tree, path, create=old is None) as (parent, name):
            staging = ".relay-" + uuid.uuid4().hex
            new_file = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                               dir_fd=parent)
            try:
                with os.fdopen(new_file, "wb") as file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                if old is None:
                    os.link(staging, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                else:
                    self._require_digest(self._read(parent, name), expected)
                    os.replace(staging, name, src_dir_fd=parent, dst_dir_fd=parent)
            finally:
                try:
                    os.unlink(staging, dir_fd=parent)
                except FileNotFoundError:
                    pass
        return {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "created": old is None}

    def _import(self, files):
        if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
            raise ValueError("Source import requires a bounded file map")
        with os.scandir(self.tree) as existing:
            if next(existing, None) is not None:
                raise FileExistsError("Import requires a fresh, empty source tree")

        validate_tree_paths(files)
        prepared = {}
        total = 0
        for path, text in files.items():
            data = _text_bytes(text)
            total += len(data)
            if total > MAX_PROJECT_BYTES:
                raise ValueError("Source import exceeds the project size limit")
            prepared[path] = data

        # Upload contents have already been validated. A private staging tree is published only
        # when the complete file map is present, preserving the empty tree on a partial failure.
        with TemporaryDirectory(prefix=".source-import-", dir=self.root) as temporary:
            staging = Path(temporary)
            for path, data in sorted(prepared.items()):
                destination = staging / path
                destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as output:
                    output.write(data)
                    output.flush()
                    os.fsync(output.fileno())
            os.replace(staging, self.tree)
        return {"files": len(prepared), "bytes": total}

    def invoke(self, operation, arguments) -> dict:
        """Dispatch one typed source or Git operation after the broker checks grants."""
        if not isinstance(arguments, dict):
            raise ValueError("Source arguments must be an object")
        operations = {
            "files.list": (set(), {"prefix"}), "files.read": ({"path"}, {"start", "limit"}),
            "files.write": ({"path", "content", "expected_sha256"}, set()),
            "files.import": ({"files"}, set()),
            "files.patch": ({"path", "expected_sha256", "find", "replace"}, set()),
            "files.diff": ({"path", "content", "expected_sha256"}, set()),
            "code.search": ({"query"}, {"kind"}), "code.dependencies": (set(), set()),
            "git.status": (set(), set()), "git.diff": (set(), {"staged"}),
            "git.branch": (set(), {"name"}), "git.commit": ({"message"}, {"review"}),
            "git.prepare": ({"paths"}, set()),
            "git.worktree": ({"name"}, set()),
        }
        if not isinstance(operation, str) or operation not in operations:
            raise ValueError("Unknown workspace operation")
        required, optional = operations[operation]
        if not required <= arguments.keys() <= required | optional | {"worktree"}:
            raise ValueError("Invalid workspace operation arguments")
        args = dict(arguments)
        worktree = args.pop("worktree", None)
        with self._locked():
            if operation == "files.import":
                if worktree is not None:
                    raise ValueError("Source import requires the primary project tree")
                return self._import(args["files"])
            tree = self._tree(worktree)
            if operation.startswith("git."):
                return self.git.invoke(operation, args, worktree, self._snapshot(tree))
            return self._invoke_source(tree, operation, args)

    def _invoke_source(self, tree, operation, args):
        if operation == "files.list":
            prefix = args.get("prefix", "")
            if prefix != "":
                source_path(prefix)
            return {"files": [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                              for path, data in self._snapshot(tree).items()
                              if not prefix or path == prefix or path.startswith(prefix + "/")]}
        if operation in {"code.search", "code.dependencies"}:
            files = self._snapshot(tree)
            return search(files, args["query"], args.get("kind", "text")) if operation == "code.search" else dependencies(files)
        path = args["path"]
        source_path(path)
        if operation == "files.read":
            data = self._read_path(tree, path)
            text = data.decode("utf-8")
            start, limit = args.get("start", 1), args.get("limit")
            if type(start) is not int or start < 1 or (limit is not None and (type(limit) is not int or not 1 <= limit <= 1000)):
                raise ValueError("Invalid source line range")
            if "start" in args or "limit" in args:
                lines = text.splitlines(keepends=True)
                text = "".join(lines[start - 1:start - 1 + (limit or 200)])
            return {"path": path, "content": text, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        expected = args["expected_sha256"]
        if operation == "files.patch":
            old = self._read_path(tree, path)
            if expected is None:
                raise ValueError("Patching requires the current file digest")
            self._require_digest(old, expected)
            find, replacement = _text_bytes(args["find"]), _text_bytes(args["replace"])
            if not find or old.count(find) != 1:
                raise ValueError("Patch must replace exactly one existing text match")
            return self._save(tree, path, old.replace(find, replacement, 1), expected)
        data = _text_bytes(args["content"])
        if operation == "files.diff":
            try:
                old = self._read_path(tree, path)
            except FileNotFoundError:
                old = None
            self._require_digest(old, expected)
            return _bounded_diff(path, old, data)
        return self._save(tree, path, data, expected)
