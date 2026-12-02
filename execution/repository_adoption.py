"""Revision-bound adoption of broker-verified source in one managed workspace."""

from contextlib import closing, contextmanager
import difflib
import errno
import json
import os
import re
import sqlite3
import stat
import time

from .protocol import ExecutionError, MAX_TREE_ENTRIES, fingerprint, source_revision, validate_tree_paths


FIELDS = {"candidate_id", "base_revision", "candidate_revision"}
MAX_DIFF = 32 * 1024
MAX_HISTORY = 32
MAX_PENDING = 8
MAX_PENDING_BYTES = 32 * 1024 * 1024
MAX_HISTORY_BYTES = 64 * 1024 * 1024
REVIEW_SECONDS = 900
_SCHEMA = """CREATE TABLE IF NOT EXISTS adoption (
    id TEXT PRIMARY KEY, base TEXT NOT NULL, candidate TEXT NOT NULL,
    source_before TEXT NOT NULL, source_after TEXT NOT NULL,
    status TEXT NOT NULL, changes TEXT NOT NULL, directories TEXT NOT NULL
)"""
_PENDING_SCHEMA = """CREATE TABLE IF NOT EXISTS verification (
    id TEXT PRIMARY KEY, base TEXT NOT NULL, candidate TEXT NOT NULL,
    source_before TEXT NOT NULL, source_after TEXT NOT NULL,
    changes TEXT NOT NULL, expires REAL NOT NULL
)"""


def _conflict():
    raise ExecutionError("conflict", "The reviewed source or approved dependencies have changed")


def _review_diff(changes):
    output = bytearray()
    for path, old, new, _mode in changes:
        before, after = (old or "").splitlines(keepends=True), new.splitlines(keepends=True)
        if len(before) + len(after) > 4000:
            return output.decode(), True
        for line in difflib.unified_diff(before, after, fromfile="/dev/null" if old is None else f"a/{path}",
                                         tofile=f"b/{path}"):
            encoded = (line if line.endswith("\n") else line + "\n\\ No newline at end of file\n").encode()
            if len(output) + len(encoded) > MAX_DIFF:
                return output.decode(), True
            output.extend(encoded)
        if old is None and new == "":
            output.extend(f"Added empty file: {path}\n".encode())
            if len(output) > MAX_DIFF:
                return "", True
    return output.decode(), False


class AdoptionHistory:
    """A journal outside source and Git. The workspace flock covers every call."""

    def __init__(self, workspace):
        self.workspace = workspace
        self.database = workspace.root / "repository-adoption.sqlite3"
        self.staging = workspace.root / ".adoption-file"

    @contextmanager
    def _connect(self):
        if self.database.is_symlink():
            raise PermissionError("Invalid adoption ledger")
        fd = os.open(self.database, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077):
                raise PermissionError("Invalid adoption ledger")
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.database)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute(_SCHEMA)
            db.execute(_PENDING_SCHEMA)
            yield db

    def recover(self):
        if self.database.exists() or self.database.is_symlink():
            with self._connect() as db:
                pending = db.execute("SELECT * FROM adoption WHERE status IN ('adopting','rolling_back')").fetchone()
                if pending:
                    self._finish(db, pending)

    def _plan(self, current, files, entries):
        if current.keys() - files.keys():
            raise ExecutionError("invalid_arguments", "Verified source must retain the existing file paths")
        validate_tree_paths(files)
        changes, missing_dirs = [], set()
        for name, data in sorted(files.items()):
            before = current.get(name)
            if before == data:
                continue
            rel = self.workspace.tree
            for part in name.split("/")[:-1]:
                rel /= part
                try:
                    info = rel.lstat()
                except FileNotFoundError:
                    missing_dirs.add(str(rel.relative_to(self.workspace.tree)))
                    continue
                if not stat.S_ISDIR(info.st_mode):
                    _conflict()
            try:
                with self.workspace._parent(self.workspace.tree, name) as (parent, leaf):
                    mode = os.stat(leaf, dir_fd=parent, follow_symlinks=False).st_mode
            except FileNotFoundError:
                mode = None
            if (before is None) != (mode is None) or mode is not None and not stat.S_ISREG(mode):
                _conflict()
            changes.append([name, before.decode() if before is not None else None, data.decode(),
                            stat.S_IMODE(mode) if mode is not None else 0o600])
        added = sum(old is None for _, old, _, _ in changes)
        if entries + len(missing_dirs) + added > MAX_TREE_ENTRIES:
            raise ExecutionError("limit", "The adopted source would exceed the workspace entry limit")
        if not changes:
            raise ExecutionError("invalid_arguments", "The verified candidate contains no changes")
        return changes, sorted(missing_dirs)

    def _remember(self, db, request, current, files, entries):
        changes, _ = self._plan(current, files, entries)
        # Verification already ran against this source and wheel revision. A
        # lost reply can reuse the same pending review without extending it.
        with db:
            db.execute("DELETE FROM verification WHERE expires<=?", (time.time(),))
        pending = db.execute("SELECT id FROM verification WHERE base=? AND candidate=? "
                             "ORDER BY expires LIMIT 1",
                             (request["base_revision"], request["candidate_revision"])).fetchone()
        if pending is not None:
            return {**request, "candidate_id": pending["id"]}
        encoded = json.dumps(changes, ensure_ascii=False)
        count, used = db.execute("SELECT count(*), coalesce(sum(length(CAST(changes AS BLOB))),0) "
                                 "FROM verification").fetchone()
        if count >= MAX_PENDING or used + len(encoded.encode()) > MAX_PENDING_BYTES:
            raise ExecutionError("limit", "The project has reached its pending verification limit")
        with db:
            db.execute("INSERT INTO verification VALUES(?,?,?,?,?,?,?)", (
                request["candidate_id"], request["base_revision"], request["candidate_revision"],
                fingerprint(current), fingerprint(files), encoded, time.time() + REVIEW_SECONDS))
        return dict(request)

    def _adopt(self, db, row, current, entries, changes):
        if _review_diff(changes)[1]:
            raise ExecutionError("limit", "The complete source diff must fit the review limit")
        # A new excluded entry (for example a symlink) can occupy a proposed path
        # without changing the visible source fingerprint. Preflight it again.
        candidate = current | {path: new.encode() for path, _, new, _ in changes}
        if fingerprint(candidate) != row["source_after"]:
            _conflict()
        checked, directories = self._plan(current, candidate, entries)
        with db:
            db.execute("INSERT INTO adoption VALUES(?,?,?,?,?,'adopting',?,?)", (
                row["id"], row["base"], row["candidate"], row["source_before"], row["source_after"],
                json.dumps(checked, ensure_ascii=False), json.dumps(directories)))
            db.execute("DELETE FROM verification WHERE id=?", (row["id"],))
            db.execute("DELETE FROM adoption WHERE rowid IN (SELECT rowid FROM adoption "
                       "ORDER BY rowid DESC LIMIT -1 OFFSET ?)", (MAX_HISTORY,))
            total_bytes = "SELECT sum(length(CAST(changes AS BLOB))) FROM adoption"
            while db.execute(total_bytes).fetchone()[0] > MAX_HISTORY_BYTES:
                db.execute("DELETE FROM adoption WHERE rowid=(SELECT min(rowid) FROM adoption)")
        self._finish(db, db.execute("SELECT * FROM adoption WHERE id=?", (row["id"],)).fetchone())

    def _rollback(self, db, row):
        latest = db.execute("SELECT id FROM adoption WHERE status='adopted' ORDER BY rowid DESC LIMIT 1").fetchone()
        if latest["id"] != row["id"]:
            _conflict()
        with db:
            db.execute("UPDATE adoption SET status='rolling_back' WHERE id=?", (row["id"],))
        self._finish(db, db.execute("SELECT * FROM adoption WHERE id=?", (row["id"],)).fetchone())

    def handle(self, action, request, files, wheels):
        if (not isinstance(request, dict) or request.keys() != FIELDS
                or any(not isinstance(value, str) for value in request.values())
                or not re.fullmatch("[a-f0-9]{32}", request["candidate_id"])
                or not all(re.fullmatch("[a-f0-9]{64}", request[key]) for key in ("base_revision", "candidate_revision"))):
            raise ExecutionError("invalid_arguments", "Provide the reviewed candidate ID and both revisions")
        candidate_id = request["candidate_id"]
        base, candidate = request["base_revision"], request["candidate_revision"]
        current, entries = self.workspace._inventory(self.workspace.tree)
        current_revision = source_revision(current, wheels)
        with self._connect() as db:
            if action != "remember":
                with db:
                    db.execute("DELETE FROM verification WHERE expires<=?", (time.time(),))
            row = db.execute("SELECT * FROM adoption WHERE id=?", (candidate_id,)).fetchone()
            status = row["status"] if row is not None else "verified"
            if row is None:
                row = db.execute("SELECT * FROM verification WHERE id=?", (candidate_id,)).fetchone()
            if action == "remember":
                if base != current_revision or candidate != source_revision(files, wheels):
                    _conflict()
                if row is not None and (status != "verified" or (row["base"], row["candidate"]) != (base, candidate)):
                    _conflict()
                return self._remember(db, request, current, files, entries)
            if row is None:
                raise ExecutionError("review_expired", "The candidate needs fresh verification")
            if (row["base"], row["candidate"]) != (base, candidate):
                _conflict()
            if current_revision != (candidate if status == "adopted" else base):
                _conflict()
            if action == "export":
                if status != "adopted":
                    _conflict()
                return {"source_before": row["source_before"], "changes": json.loads(row["changes"])}
            if action == "review":
                diff, truncated = _review_diff(json.loads(row["changes"]))
                return {**request, "status": status, "diff": diff, "truncated": truncated}
            if action == "adopt":
                if status == "rolled_back":
                    _conflict()
                if status == "verified":
                    self._adopt(db, row, current, entries, json.loads(row["changes"]))
                return {**request, "status": "adopted"}
            if action == "rollback":
                if status == "verified":
                    raise ExecutionError("conflict", "Only an adopted change can be rolled back")
                if status == "adopted":
                    self._rollback(db, row)
                return {**request, "status": "rolled_back"}
            raise ValueError("Unsupported repository action")

    def _publish_file(self, name, before, after, mode):
        with self.workspace._parent(self.workspace.tree, name, create=after is not None) as (parent, leaf):
            try:
                existing = self.workspace._read(parent, leaf)
            except FileNotFoundError:
                existing = None
            if existing == after:
                return
            if existing != before:
                _conflict()
            if existing is not None:
                mode = stat.S_IMODE(os.stat(leaf, dir_fd=parent, follow_symlinks=False).st_mode)
            if after is None:
                os.unlink(leaf, dir_fd=parent)
            else:
                tmp = os.open(self.staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                try:
                    with os.fdopen(tmp, "wb") as file:
                        file.write(after)
                        file.flush()
                        os.fchmod(file.fileno(), mode)
                        os.fsync(file.fileno())
                    if before is None:
                        os.link(self.staging, leaf, dst_dir_fd=parent)
                    else:
                        os.replace(self.staging, leaf, dst_dir_fd=parent)
                finally:
                    self.staging.unlink(missing_ok=True)
            os.fsync(parent)

    def _finish(self, db, row):
        # Replay only a journaled decision. A different edit to a touched or
        # unrelated source file stops recovery before any further publication.
        self.staging.unlink(missing_ok=True)
        observed = self.workspace._snapshot(self.workspace.tree)
        before_image = observed.copy()
        changes = json.loads(row["changes"])
        rollback = row["status"] == "rolling_back"
        for name, old, new, _mode in changes:
            before = old.encode() if old is not None else None
            if before_image.get(name) not in (before, new.encode()):
                _conflict()
            if before is None:
                before_image.pop(name, None)
            else:
                before_image[name] = before
        if fingerprint(before_image) != row["source_before"]:
            _conflict()
        for name, old, new, mode in changes:
            before = old.encode() if old is not None else None
            after = new.encode()
            target = before if rollback else after
            if observed.get(name) != target:
                self._publish_file(name, after if rollback else before, target, mode)
        # Remove only directories introduced by this adoption, and only when empty.
        directories = sorted(json.loads(row["directories"]), key=lambda name: name.count("/"), reverse=True)
        for name in directories:
            try:
                with self.workspace._parent(self.workspace.tree, name) as (parent, leaf):
                    if rollback:
                        try:
                            os.rmdir(leaf, dir_fd=parent)
                        except OSError as exc:
                            if exc.errno not in {errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST}:
                                raise
                    os.fsync(parent)
            except FileNotFoundError:
                if not rollback:
                    raise
        expected = row["source_before"] if rollback else row["source_after"]
        if fingerprint(self.workspace._snapshot(self.workspace.tree)) != expected:
            _conflict()
        directory = os.open(self.workspace.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        with db:
            db.execute("UPDATE adoption SET status=? WHERE id=?", ("rolled_back" if rollback else "adopted", row["id"]))
