"""Local Git operations on repositories initialized and owned by the broker."""

from __future__ import annotations

import configparser
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

from security.credential_material import contains_credential_material

from .protocol import digest, source_path


_TRANSIENT = (".tmp", ".bak", ".swp", ".pyc", ".log")
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
_MAX_OUTPUT = 32 * 1024
_MAX_GIT_BYTES = 64 * 1024 * 1024
_MAX_GIT_ENTRIES = 8192
_MAX_WORKTREES = 4
_MAX_BRANCHES = 32
_DEADLINE = 10
_GIT_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
_CORE_CONFIG = {
    "repositoryformatversion": {"0"}, "filemode": {"true", "false"}, "bare": {"false"},
    "logallrefupdates": {"true"}, "ignorecase": {"true", "false"}, "precomposeunicode": {"true", "false"},
}
_CONFIG = (
    "core.hooksPath=/dev/null", "core.fsmonitor=false", "core.untrackedCache=false", "core.autocrlf=false",
    "core.attributesFile=/dev/null", "core.excludesFile=/dev/null", "protocol.allow=never", "gc.auto=0",
    "maintenance.auto=false", "commit.gpgSign=false", "user.name=Relay Workspace", "user.email=relay@localhost",
)


def worktree_name(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value) or value == "head":
        raise ValueError("Invalid local branch or worktree name")
    return value


def _trusted_file(path, limit, *, with_stat=False):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise PermissionError("Invalid broker Git metadata")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise PermissionError("Invalid broker Git metadata")
        return (data, info) if with_stat else data
    finally:
        os.close(fd)


def _collect_process(process):
    deadline = time.monotonic() + _DEADLINE
    data = bytearray()
    truncated = False
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ, True)
        selector.register(process.stderr, selectors.EVENT_READ, False)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Local Git action exceeded its time limit")
            for key, _ in selector.select(remaining):
                chunk = os.read(key.fd, 8192)
                if not chunk:
                    selector.unregister(key.fileobj)
                elif key.data:
                    space = _MAX_OUTPUT - len(data)
                    data.extend(chunk[:space])
                    truncated = truncated or len(chunk) > space
    try:
        process.wait(timeout=max(0.01, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise TimeoutError("Local Git action exceeded its time limit") from None
    return data.decode("utf-8", errors="replace"), truncated


class WorkspaceGit:
    def __init__(self, root: Path, tree: Path, worktrees: Path):
        self.directory = root / "git"
        self.source = tree
        self.worktrees = worktrees

    def _run(self, args, *, worktree=None, init=False, allowed=(0,)):
        binary = shutil.which("git", path=_GIT_PATH)
        if binary is None:
            raise RuntimeError("The broker host does not have Git installed")
        cwd = self.source if worktree is None else self.existing_worktree(worktree)
        env = {
            "PATH": _GIT_PATH, "HOME": "/nonexistent", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_REPLACE_OBJECTS": "1", "GIT_LITERAL_PATHSPECS": "1", "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        if not init:
            directory = self.directory if worktree is None else self.directory / "worktrees" / worktree
            env.update(GIT_DIR=str(directory), GIT_WORK_TREE=str(cwd))
        settings = [word for value in _CONFIG for word in ("-c", value)]
        with subprocess.Popen([binary, "--no-pager", *settings, *args], cwd=cwd, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=True) as process:
            try:
                output, truncated = _collect_process(process)
            finally:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
            if process.returncode not in allowed:
                raise ValueError("Local Git action could not be completed")
            return {"stdout": output, "truncated": truncated, "exit_code": process.returncode}

    def _metadata_size(self):
        total, count = 0, 0
        root = self.directory.lstat()
        if not stat.S_ISDIR(root.st_mode) or root.st_uid != os.getuid():
            raise PermissionError("Invalid broker Git directory")
        for current, dirs, files in os.walk(self.directory, followlinks=False):
            path = Path(current)
            for name in (*dirs, *files):
                count += 1
                info = (path / name).lstat()
                if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
                    raise PermissionError("Git metadata contains an unsupported entry")
                total += info.st_size
                if count > _MAX_GIT_ENTRIES or total > _MAX_GIT_BYTES:
                    raise ValueError("Project Git storage limit reached")
        return total

    def _ensure_repository(self):
        if not os.path.lexists(self.directory):
            if os.path.lexists(self.source / ".git"):
                raise PermissionError("Only broker-created Git repositories are permitted")
            self._run(("init", "--quiet", "--template=", "--initial-branch=main",
                       f"--separate-git-dir={self.directory}"), init=True)
        size = self._metadata_size()
        config = configparser.ConfigParser(interpolation=None)
        try:
            config.read_string(_trusted_file(self.directory / "config", 8192).decode("utf-8"))
        except (UnicodeError, configparser.Error):
            raise PermissionError("Invalid broker Git configuration") from None
        if (config.sections() != ["core"] or config.defaults() or
                any(key not in _CORE_CONFIG or value not in _CORE_CONFIG[key] for key, value in config["core"].items())):
            raise PermissionError("Custom repository Git configuration is denied")
        for forbidden in ("config.worktree", "objects/info/alternates", "objects/info/http-alternates"):
            if os.path.lexists(self.directory / forbidden):
                raise PermissionError("Alternate Git metadata is denied")
        if not (b"gitdir: " + os.fsencode(self.directory.resolve()) + b"\n"
                == _trusted_file(self.source / ".git", 4096)):
            raise PermissionError("Source Git metadata does not match this project")
        return size

    def existing_worktree(self, name):
        path = self.worktrees / worktree_name(name)
        parent = self.directory / "worktrees"
        meta = parent / name
        try:
            for directory in (self.worktrees, self.directory, parent):
                if not stat.S_ISDIR(directory.lstat().st_mode):
                    raise PermissionError("Invalid broker Git worktree parent")
            info = path.lstat()
            metadata = meta.lstat()
        except FileNotFoundError:
            raise KeyError("Worktree unavailable") from None
        if not stat.S_ISDIR(info.st_mode) or not stat.S_ISDIR(metadata.st_mode):
            raise PermissionError("Invalid broker Git worktree")
        expected = b"gitdir: " + os.fsencode(meta.resolve()) + b"\n"
        if (_trusted_file(path / ".git", 4096) != expected or
                _trusted_file(meta / "commondir", 64) != b"../..\n" or
                os.path.lexists(meta / "config.worktree")):
            raise PermissionError("Worktree metadata does not match this project")
        return path

    def _branches(self, worktree):
        branches = self._run(("for-each-ref", "--format=%(refname:short)", "refs/heads"), worktree=worktree)
        if branches["truncated"]:
            raise ValueError("Project Git branch limit reached")
        return [worktree_name(name) for name in branches["stdout"].splitlines()]

    def invoke(self, operation, args, worktree, files):
        if operation == "git.prepare" and not self.directory.is_dir():
            raise ValueError("Prepare delivery from an existing broker-owned Git repository")
        used = self._ensure_repository()
        if operation == "git.status":
            result = self._run(("status", "--porcelain=v1", "--branch", "--untracked-files=all"), worktree=worktree)
            return result
        if operation == "git.diff":
            staged = args.get("staged", False)
            if type(staged) is not bool:
                raise ValueError("The staged flag must be a boolean")
            command = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--color=never")
            return self._run(command + (("--cached",) if staged else ()), worktree=worktree)
        if operation == "git.prepare":
            return self._prepare(args["paths"], worktree, files)
        if operation == "git.commit" and "review" in args:
            review = args["review"]
            if not isinstance(review, dict):
                raise ValueError("Expected a reviewed delivery manifest")
            prepared = self._prepare(review.get("paths"), worktree, files)
            if prepared["review"] != review:
                raise ValueError("Delivery review changed. Inspect the current branch and files")
            return self._commit(args["message"], worktree, files, used, selected=review["paths"])
        if operation == "git.commit":
            return self._commit(args["message"], worktree, files, used)
        branches = self._branches(worktree)
        if operation == "git.branch" and "name" not in args:
            return {"branches": branches}
        name = worktree_name(args["name"])
        if name not in branches and len(branches) >= _MAX_BRANCHES:
            raise ValueError("Project Git branch limit reached")
        if operation == "git.branch":
            self._run(("branch", name), worktree=worktree)
            return {"branch": name}
        target = self.worktrees / name
        if os.path.lexists(target) or os.path.lexists(self.directory / "worktrees" / name):
            raise FileExistsError("Worktree already exists")
        if sum(1 for _ in self.worktrees.iterdir()) >= _MAX_WORKTREES:
            raise ValueError("Project Git worktree limit reached")
        command = ("worktree", "add", "--quiet")
        if name in branches:
            command += (str(target), name)
        else:
            command += ("-b", name, str(target))
        self._run(command, worktree=worktree)
        self.existing_worktree(name)
        return {"worktree": name, "branch": name}

    def _prepare(self, paths, worktree, files):
        from tools.engineering_skills import skill_pin
        from .workspace import _bounded_diff

        if not isinstance(paths, list) or not 1 <= len(paths) <= 24:
            raise ValueError("Select one to 24 changed paths")
        paths = sorted(source_path(path) for path in paths)
        if len(paths) != len(set(paths)) or not set(paths) <= files.keys():
            raise ValueError("Select distinct existing files in the broker snapshot")
        head = self._run(("rev-parse", "--verify", "--quiet", "HEAD"), worktree=worktree, allowed=(0, 1))
        branch = self._run(("symbolic-ref", "--short", "HEAD"), worktree=worktree)["stdout"].strip()
        revision = head["stdout"].strip() or None
        staged = self._run(("diff", "--cached", "--quiet", "--", *paths), worktree=worktree, allowed=(0, 1))
        if staged["exit_code"]:
            raise ValueError("Selected files have staged work. Review and preserve that index separately")
        changes = []
        size = 0
        for path in paths:
            content = files[path]
            if path.lower().endswith(_TRANSIENT) or contains_credential_material(content):
                raise ValueError("Selected file contains transient or credential material")
            known = bool(revision and self._run(("ls-tree", "--name-only", "HEAD", "--", path),
                                                 worktree=worktree)["stdout"])
            if known:
                diff = self._run(("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "HEAD", "--", path),
                                 worktree=worktree)
                patch = diff["stdout"]
            else:
                diff = _bounded_diff(path, None, content)
                patch = diff["diff"]
            if diff["truncated"]:
                raise ValueError("Selected diff exceeds the review limit")
            if known and not patch:
                raise ValueError("A selected file has no changes")
            size += len(patch.encode())
            if size > _MAX_OUTPUT or contains_credential_material(patch.encode()):
                raise ValueError("Selected diff exceeds the limit or contains credential material")
            changes.append({"path": path, "diff": patch})
        review = {"head": revision, "branch": branch, "paths": paths,
                  "digests": {p: digest(files[p]) for p in paths}, "skill": skill_pin("git-delivery")}
        return {"review": review, "changes": changes}

    def _commit(self, message, worktree, files, used, *, selected=None):
        if (not isinstance(message, str) or not message.strip() or len(message.encode("utf-8")) > 512
                or any(ord(char) < 32 or ord(char) == 127 for char in message)):
            raise ValueError("Use a single bounded Git commit message")
        if used + sum(map(len, files.values())) + 4 * 1024 * 1024 > _MAX_GIT_BYTES:
            raise ValueError("Project Git storage limit reached")
        names = self._run(("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--"), worktree=worktree)
        if names["truncated"]:
            raise ValueError("Git staging paths exceed the permitted size")
        allowed = sorted(set(names["stdout"].split("\x00")) & files.keys())
        if selected is not None:
            if not set(selected) <= set(allowed):
                raise ValueError("Selected paths are ignored or unavailable")
            tracked = self._run(("ls-files", "-z", "--", *selected), worktree=worktree)
            if tracked["truncated"]:
                raise ValueError("Git staging paths exceed the permitted size")
            new = sorted(set(selected) - set(tracked["stdout"].split("\x00")))
            if new:
                self._run(("add", "--intent-to-add", "--", *new), worktree=worktree)
            try:
                self._run(("commit", "--only", "--quiet", "--no-gpg-sign", "-m", message, "--", *selected),
                          worktree=worktree)
            except ValueError:
                if new:
                    self._run(("rm", "--cached", "--", *new), worktree=worktree)
                raise
            sha = self._run(("rev-parse", "--verify", "HEAD"), worktree=worktree)["stdout"].strip()
            return {"commit": sha, "files": selected}
        if allowed:
            self._run(("add", "--all", "--", *allowed), worktree=worktree)
        staged = self._run(("diff", "--cached", "--name-only", "--no-renames", "-z"), worktree=worktree)
        paths = set(staged["stdout"].split("\x00")) - {""}
        if staged["truncated"] or paths - files.keys():
            raise PermissionError("Git index contains source outside the approved project snapshot")
        if not paths:
            raise ValueError("No source changes to commit")
        self._run(("commit", "--quiet", "--no-gpg-sign", "-m", message), worktree=worktree)
        sha = self._run(("rev-parse", "--verify", "HEAD"), worktree=worktree)["stdout"].strip()
        return {"commit": sha, "files": sorted(paths)}
