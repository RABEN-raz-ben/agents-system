"""Single-instance SQLite persistence. Every mutation is a bounded transaction."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import threading
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .retrieval import index_terms, rank

SCHEMA_VERSION = 1
MAX_NOTES = 256
# Project/actor identifiers are portable URL and directory components.
SLUG = re.compile(r"[\w][\w.-]{0,63}", re.UNICODE)
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
VISIBLE = "n.project=? AND (?='user' OR n.scope='shared' OR (n.scope='agent' AND n.owner=?))"
SCHEMA = Path(__file__).with_name("schema.sql")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def identifier(value):
    if not isinstance(value, str) or not SLUG.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def text_field(value, name, maximum):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"Invalid {name}")
    if len(value.encode("utf-8")) > maximum:
        raise ValueError(f"{name} exceeds {maximum} UTF-8 bytes")
    return value


def packed(value, maximum=65_536):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(data.encode("utf-8")) > maximum:
        raise ValueError("JSON payload exceeds limit")
    return data


def checked_limit(limit, maximum):
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError(f"Limit must be 1–{maximum}")
    return limit


def decoded(row, *fields):
    if row is None:
        raise KeyError("Resource unavailable")
    data = dict(row)
    for key in fields:
        if data[key] is not None:
            data[key] = json.loads(data[key])
    return data


def check_version(connection):
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported database schema version {version}")


def copy_snapshot(source, destination):
    """Publish a verified backup atomically; refuse to replace an existing path."""
    destination = Path(destination)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, prefix=".snapshot-", delete=False) as f:
        temp = Path(f.name)
    try:
        with closing(sqlite3.connect(temp)) as target:
            source.backup(target)
            check_version(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Snapshot integrity check failed")
            if target.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Snapshot has invalid references")
            target.execute("PRAGMA journal_mode=DELETE")
        os.link(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    return destination


class Store:
    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            file = Path(path)
            file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(file, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError("Database must be a regular file")
            finally:
                os.close(fd)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA trusted_schema=OFF")
            self._db.execute("PRAGMA journal_mode=WAL")
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if not version and not self._db.execute("SELECT 1 FROM sqlite_master").fetchone():
                self._db.executescript("BEGIN;\n" + SCHEMA.read_text() +
                                       f"\nPRAGMA user_version={SCHEMA_VERSION};\nCOMMIT;")
            check_version(self._db)
        except BaseException:
            self._db.close()
            raise

    def close(self):
        with self._lock:
            self._db.close()

    def backup(self, path):
        with self._lock:
            return copy_snapshot(self._db, path)

    @staticmethod
    def restore(backup_path, new_db_path):
        path = Path(backup_path)
        if path.is_symlink() or not path.is_file():
            raise ValueError("Backup must be a regular file")
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            return copy_snapshot(source, new_db_path)

    def audit(self, actor, action, detail):
        with self._lock, self._db:
            self._audit(actor, action, detail)

    def _audit(self, actor, action, detail):
        self._db.execute("INSERT INTO audit(actor,action,detail,created_at) VALUES(?,?,?,?)",
                         (identifier(actor), identifier(action), packed(detail), now()))

    def audits(self, limit=100):
        with self._lock:
            rows = self._db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?",
                                    (checked_limit(limit, 500),))
            return [decoded(r, "detail") for r in rows]

    def create_task(self, task_id, project, prompt):
        timestamp = now()
        values = (identifier(task_id), identifier(project), text_field(prompt, "prompt", 65536),
                  timestamp, timestamp)
        with self._lock, self._db:
            self._db.execute("INSERT INTO tasks VALUES(?,?,?,'queued',NULL,NULL,'{}',?,?)", values)
            self._add_event(task_id, "status", {"status": "queued"})
            return self.task(task_id)

    def task(self, task_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return decoded(row, "result", "usage")

    def tasks(self, project=None, limit=100):
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM tasks WHERE (? IS NULL OR project=?) ORDER BY created_at DESC LIMIT ?",
                (project, project, checked_limit(limit, 500)))
            return [decoded(r, "result", "usage") for r in rows]

    def set_task(self, task_id, status, result=None, error=None, usage=None):
        with self._lock, self._db:
            previous = self.task(task_id)
            if previous["status"] == status and status in TERMINAL:
                return previous
            if previous["status"] in TERMINAL or status not in TERMINAL | {"running"}:
                raise ValueError("Invalid task transition")
            if error is not None:
                text_field(error, "error", 8192)
            self._db.execute("UPDATE tasks SET status=?,result=?,error=?,usage=?,updated_at=? WHERE id=?",
                             (status, None if result is None else packed(result, 524288), error,
                              packed(previous["usage"] if usage is None else usage), now(), task_id))
            self._add_event(task_id, "status", {"status": status})
            return self.task(task_id)

    def _add_event(self, task_id, kind, detail):
        self._db.execute("INSERT INTO events(task_id,kind,detail,created_at) VALUES(?,?,?,?)",
                         (task_id, identifier(kind), packed(detail), now()))

    def add_event(self, task_id, kind, detail):
        with self._lock, self._db:
            self._add_event(task_id, kind, detail)

    def events(self, task_id, after=0, limit=200):
        if type(after) is not int or after < 0:
            raise ValueError("Invalid event cursor")
        with self._lock:
            if not self._db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise KeyError("Resource unavailable")
            rows = self._db.execute(
                "SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id LIMIT ?",
                (task_id, after, checked_limit(limit, 1000)))
            return [decoded(r, "detail") for r in rows]

    def recover(self):
        with self._lock, self._db:
            pending = self._db.execute("SELECT id FROM tasks WHERE status IN ('queued','running')").fetchall()
            for (task_id,) in pending:
                self._db.execute("UPDATE tasks SET status='interrupted',error=?,updated_at=? WHERE id=?",
                                 ("Service restarted before completion", now(), task_id))
                self._add_event(task_id, "status", {"status": "interrupted"})
            # The filesystem and SQLite do not have a shared transaction. Never replay a claimed action.
            self._db.execute("UPDATE approvals SET status='interrupted' WHERE status='executing'")
            return len(pending)

    def _index(self, note_id, title, content):
        self._db.execute("DELETE FROM note_terms WHERE note_id=?", (note_id,))
        self._db.executemany("INSERT INTO note_terms VALUES(?,?,?)",
                             [(note_id, term, weight) for term, weight in index_terms(title, content)])

    def create_note(self, project, scope, owner, title, content, kind="note"):
        identifier(project)
        if scope not in {"private", "shared", "agent"} or kind not in {"note", "document"}:
            raise ValueError("Invalid knowledge classification")
        if scope == "agent":
            identifier(owner)
            if owner == "user":
                raise ValueError("Agent scope requires an agent owner")
        else:
            owner = "user"
        text_field(title, "title", 256)
        text_field(content, "content", 65536)
        note_id, timestamp = uuid.uuid4().hex, now()
        with self._lock, self._db:
            count = self._db.execute("SELECT COUNT(*) FROM notes WHERE project=?", (project,)).fetchone()[0]
            if count >= MAX_NOTES:
                raise ValueError("Project knowledge quota reached")
            self._db.execute("INSERT INTO notes VALUES(?,?,?,?,?,?,?,?,?)",
                             (note_id, project, scope, owner, title, content, kind, timestamp, timestamp))
            self._index(note_id, title, content)
            self._audit("user", "knowledge.create", {"id": note_id, "project": project})
            return self.note(note_id, project, "user")

    def note(self, note_id, project, actor):
        with self._lock:
            return decoded(self._db.execute(f"SELECT n.* FROM notes n WHERE {VISIBLE} AND n.id=?",
                           (identifier(project), identifier(actor), actor, note_id)).fetchone())

    def list_notes(self, project, actor, limit=100):
        with self._lock:
            rows = self._db.execute(f"SELECT n.* FROM notes n WHERE {VISIBLE} ORDER BY updated_at DESC LIMIT ?",
                                    (identifier(project), identifier(actor), actor, checked_limit(limit, MAX_NOTES)))
            return [dict(r) for r in rows]

    def export_notes(self, project, actor):
        return self.list_notes(project, actor, MAX_NOTES)

    def search(self, project, actor, query, limit=5, scope=None):
        text_field(query, "query", 32768)
        checked_limit(limit, 25)
        if scope not in (None, "private", "shared", "agent"):
            raise ValueError("Invalid scope")
        with self._lock:
            rows = self._db.execute(f"""SELECT t.note_id,t.term,t.weight FROM note_terms t
                JOIN notes n ON n.id=t.note_id WHERE {VISIBLE} AND (? IS NULL OR n.scope=?)""",
                                    (identifier(project), identifier(actor), actor, scope, scope))
            return [dict(self.note(key, project, actor), match=match)
                    for key, match in rank(rows, query, limit)]

    def update_note(self, note_id, project, actor, title, content):
        text_field(title, "title", 256)
        text_field(content, "content", 65536)
        with self._lock, self._db:
            record = self.note(note_id, project, actor)
            if actor not in {"user", record["owner"]}:
                raise PermissionError("Knowledge item is read-only")
            self._db.execute("UPDATE notes SET title=?,content=?,updated_at=? WHERE id=?",
                             (title, content, now(), note_id))
            self._index(note_id, title, content)
            self._audit(actor, "knowledge.update", {"id": note_id, "project": project})
            return self.note(note_id, project, actor)

    def delete_note(self, note_id, project, actor):
        if actor != "user":
            raise PermissionError("Human deletion required")
        with self._lock, self._db:
            self.note(note_id, project, actor)
            self._db.execute("DELETE FROM notes WHERE id=?", (note_id,))
            self._audit(actor, "knowledge.delete", {"id": note_id, "project": project})

    def request_file_delete(self, actor, project, path, fingerprint, ttl_seconds=600):
        if not 1 <= ttl_seconds <= 600:
            raise ValueError("Invalid approval lifetime")
        request_id = uuid.uuid4().hex
        expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
        with self._lock, self._db:
            self._db.execute("INSERT INTO approvals VALUES(?,'files.delete',?,?,?,?, 'pending',NULL,?,?)",
                             (request_id, identifier(actor), identifier(project), path, packed(fingerprint),
                              now(), expires.isoformat(timespec="microseconds")))
            self._audit(actor, "approval.request", {"id": request_id, "action": "files.delete"})
            return self.approval(request_id)

    def approval(self, request_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE id=?", (request_id,)).fetchone()
            return decoded(row, "fingerprint")

    def approvals(self, limit=100):
        with self._lock, self._db:
            self._db.execute("UPDATE approvals SET status='expired' WHERE status='pending' AND expires_at<=?", (now(),))
            rows = self._db.execute("SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?",
                                    (checked_limit(limit, 500),))
            return [decoded(r, "fingerprint") for r in rows]

    def claim_delete(self, request_id, actor, approve):
        with self._lock, self._db:
            record = self.approval(request_id)
            if record["status"] != "pending":
                raise ValueError("Approval is no longer pending")
            if record["expires_at"] <= now():
                status = "expired"
            else:
                status = "executing" if approve else "rejected"
            self._db.execute("UPDATE approvals SET status=?,reviewer=? WHERE id=?", (status, identifier(actor), request_id))
            self._audit(actor, "approval.decision", {"id": request_id, "status": status})
            return self.approval(request_id)

    def finish_delete(self, request_id, success):
        with self._lock, self._db:
            status = "executed" if success else "failed"
            cursor = self._db.execute("UPDATE approvals SET status=? WHERE id=? AND status='executing'",
                                      (status, request_id))
            if not cursor.rowcount:
                raise ValueError("Approval is no longer executable")
            record = self.approval(request_id)
            self._audit(record["reviewer"], "approval.finish", {"id": request_id, "status": status})
            return record
