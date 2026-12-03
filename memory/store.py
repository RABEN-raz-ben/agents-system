"""Single-instance SQLite persistence. Every mutation is a bounded transaction."""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .retrieval import index_terms, rank

SCHEMA_VERSION = 16
MAX_NOTES = 256
# Project/actor identifiers are portable URL and directory components.
SLUG = re.compile(r"[\w][\w.-]{0,63}", re.UNICODE)
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
VISIBLE = "n.kind IN ('note','document') AND n.project=? AND (?='user' OR n.scope='shared' OR (n.scope='agent' AND n.owner=?))"
SCHEMA = Path(__file__).with_name("schema.sql")
CONVERSATION_SCHEMA = Path(__file__).with_name("conversations.sql")
ENGINEERING_SCHEMA = Path(__file__).with_name("engineering.sql")
INTEGRATION_SCHEMA = Path(__file__).with_name("integrations.sql")
KNOWLEDGE_SCHEMA = Path(__file__).with_name("knowledge.sql")
AUTOMATION_SCHEMA = Path(__file__).with_name("automations.sql")
CHAT_SEARCH_POLICY = ("CREATE TABLE chat_search_policy (project TEXT PRIMARY KEY REFERENCES projects(id) "
                     "ON DELETE CASCADE) WITHOUT ROWID")
DISCOVERY_COLUMN = ("ALTER TABLE chat_search_policy ADD COLUMN expanded_discovery INTEGER NOT NULL "
                    "DEFAULT 0 CHECK(expanded_discovery IN (0,1))")
SECONDARY_COLUMN = ("ALTER TABLE chat_search_policy ADD COLUMN secondary_search INTEGER NOT NULL "
                    "DEFAULT 0 CHECK(secondary_search IN (0,1))")
ADAPTIVE_COLUMN = ("ALTER TABLE chat_search_policy ADD COLUMN adaptive_research INTEGER NOT NULL "
                   "DEFAULT 0 CHECK(adaptive_research IN (0,1))")
FOLLOW_LINKS_COLUMN = ("ALTER TABLE chat_search_policy ADD COLUMN follow_links INTEGER NOT NULL "
                       "DEFAULT 0 CHECK(follow_links IN (0,1))")
DYNAMIC_MODE_COLUMN = ("ALTER TABLE conversation_runs ADD COLUMN dynamic_requested INTEGER NOT NULL "
                       "DEFAULT 0 CHECK(dynamic_requested IN (0,1) AND (dynamic_requested=0 OR mode='workflow'))")
REPLIES_COLUMN = "ALTER TABLE conversation_messages ADD COLUMN replies TEXT"
STRENGTH_COLUMN = ("ALTER TABLE conversation_runs ADD COLUMN strength TEXT "
                   "CHECK(strength IN ('weak','medium','strong'))")
DEPTH_COLUMN = ("ALTER TABLE conversation_runs ADD COLUMN strength TEXT "
                "CHECK(strength IN ('instant','weak','medium','deep','strong'))")
CAPABILITY_SCHEMAS = tuple(Path(__file__).with_name(name) for name in
                           ("skills.sql", "skill_runs.sql", "integration_keys.sql"))

class ActiveTaskError(ValueError):
    """The run must reach a terminal state before deletion."""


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


def _regular_db_file(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Database files must be regular files with a single link")


def _sidecars(path):
    return [Path(str(path) + suffix) for suffix in ("-journal", "-wal", "-shm")]


def _check_sidecars(path):
    for sidecar in _sidecars(path):
        try:
            info = sidecar.lstat()
        except FileNotFoundError:
            continue
        _regular_db_file(info)


def check_schema(connection):
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if not 1 <= version <= SCHEMA_VERSION:
        raise ValueError(f"Unsupported database schema version {version}")
    query = """SELECT type,name,tbl_name,sql FROM sqlite_master
               WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name"""
    with closing(sqlite3.connect(":memory:")) as expected:
        expected.executescript(SCHEMA.read_text())
        if version >= 2:
            expected.executescript(CONVERSATION_SCHEMA.read_text())
        if version >= 3:
            expected.executescript(ENGINEERING_SCHEMA.read_text())
        if version >= 4:
            expected.executescript(INTEGRATION_SCHEMA.read_text())
        if version >= 5:
            expected.executescript(KNOWLEDGE_SCHEMA.read_text())
        if version >= 6:
            expected.executescript(AUTOMATION_SCHEMA.read_text())
        if version >= 7:
            for schema in CAPABILITY_SCHEMAS:
                expected.executescript(schema.read_text())
        if version >= 8:
            expected.execute(REPLIES_COLUMN)
        if version >= 9:
            expected.execute(STRENGTH_COLUMN if version == 9 else DEPTH_COLUMN)
        if version >= 11:
            expected.execute(CHAT_SEARCH_POLICY)
        if version >= 12:
            expected.execute(DISCOVERY_COLUMN)
        if version >= 13:
            expected.execute(FOLLOW_LINKS_COLUMN)
        if version >= 14:
            expected.execute(ADAPTIVE_COLUMN)
        if version >= 15:
            expected.execute(SECONDARY_COLUMN)
        if version >= 16:
            expected.execute(DYNAMIC_MODE_COLUMN)
        if [tuple(row) for row in connection.execute(query)] != expected.execute(query).fetchall():
            raise ValueError("Database schema does not match the application release")
    return version


def _create_schema(connection, sql_path):
    # executescript would implicitly commit the writer reservation.
    statement = ""
    for line in sql_path.read_text().splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete release schema")


def copy_snapshot(source, destination):
    """Publish a verified backup atomically; refuse to replace an existing path."""
    destination = Path(destination)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.path.lexists(destination) or any(os.path.lexists(p) for p in _sidecars(destination)):
        raise FileExistsError("Snapshot destination already has database files")
    with NamedTemporaryFile(dir=destination.parent, prefix=".snapshot-", delete=False) as f:
        temp = Path(f.name)
    try:
        with closing(sqlite3.connect(temp)) as target:
            target.execute("PRAGMA trusted_schema=OFF")
            source.backup(target)
            check_schema(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Snapshot integrity check failed")
            if target.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Snapshot has invalid references")
            target.execute("PRAGMA journal_mode=DELETE")
        os.link(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    return destination


def _enable_wal(connection):
    # A journal-mode change can return BUSY immediately during a concurrent open,
    # even when SQLite's connection-level busy timeout is set.
    deadline = time.monotonic() + 5
    while True:
        try:
            connection.execute("PRAGMA journal_mode=WAL").fetchone()
            return
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xff
            remaining = deadline - time.monotonic()
            if code not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or remaining <= 0:
                raise
            time.sleep(min(0.025, remaining))


class Store:
    def __init__(self, path, *, allow_schema_upgrade=True):
        from .conversations import ConversationStore, seed_projects

        self.path = str(path)
        if self.path != ":memory:":
            file = Path(path)
            file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _check_sidecars(file)
            fd = os.open(file, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                _regular_db_file(os.fstat(fd))
            finally:
                os.close(fd)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA trusted_schema=OFF")
            with self._write():
                version = self._db.execute("PRAGMA user_version").fetchone()[0]
                fresh = not version and not self._db.execute("SELECT 1 FROM sqlite_master").fetchone()
                if fresh:
                    _create_schema(self._db, SCHEMA)
                    self._db.execute("PRAGMA user_version=1")
                    version = 1
                if 1 <= version < SCHEMA_VERSION:
                    check_schema(self._db)
                    if not fresh and not allow_schema_upgrade:
                        raise ValueError("Start the current workbench to upgrade this database first")
                if version == 1:
                    _create_schema(self._db, CONVERSATION_SCHEMA)
                    seed_projects(self._db)
                if version in {1, 2}:
                    _create_schema(self._db, ENGINEERING_SCHEMA)
                if version in {1, 2, 3}:
                    _create_schema(self._db, INTEGRATION_SCHEMA)
                if version in {1, 2, 3, 4}:
                    _create_schema(self._db, KNOWLEDGE_SCHEMA)
                if version in {1, 2, 3, 4, 5}:
                    _create_schema(self._db, AUTOMATION_SCHEMA)
                if 1 <= version < 7:
                    for schema in CAPABILITY_SCHEMAS:
                        _create_schema(self._db, schema)
                if 1 <= version < 8:
                    self._db.execute(REPLIES_COLUMN)
                if version == 9:
                    self._db.execute("ALTER TABLE conversation_runs RENAME COLUMN strength TO previous_strength")
                    self._db.execute(DEPTH_COLUMN)
                    self._db.execute("UPDATE conversation_runs SET strength=previous_strength")
                    self._db.execute("ALTER TABLE conversation_runs DROP COLUMN previous_strength")
                elif 1 <= version < 9:
                    self._db.execute(DEPTH_COLUMN)
                if 1 <= version < 11:
                    self._db.execute(CHAT_SEARCH_POLICY)
                if 1 <= version < 12:
                    self._db.execute(DISCOVERY_COLUMN)
                if 1 <= version < 13:
                    self._db.execute(FOLLOW_LINKS_COLUMN)
                if 1 <= version < 14:
                    self._db.execute(ADAPTIVE_COLUMN)
                if 1 <= version < 15:
                    self._db.execute(SECONDARY_COLUMN)
                if 1 <= version < 16:
                    self._db.execute(DYNAMIC_MODE_COLUMN)
                if 1 <= version < SCHEMA_VERSION:
                    self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                check_schema(self._db)
            _enable_wal(self._db)
            self.conversations = ConversationStore(self)
        except BaseException:
            self._db.close()
            raise

    def task_counts(self, ids):
        # Even when idle, check that the live connection can query the tasks table.
        placeholders = ",".join("?" for _ in ids) or "NULL"
        with self._lock:
            return dict(self._db.execute(
                f"SELECT status, count(*) FROM tasks WHERE id IN ({placeholders}) GROUP BY status", ids))

    def close(self):
        with self._lock:
            self._db.close()

    @contextmanager
    def _write(self):
        # Acquire the SQLite writer reservation before reading quotas, ownership or status.
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield

    def backup(self, path):
        with self._lock:
            return copy_snapshot(self._db, path)

    @staticmethod
    def restore(backup_path, new_db_path):
        path = Path(backup_path)
        _regular_db_file(path.lstat())
        _check_sidecars(path)
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            return copy_snapshot(source, new_db_path)

    def audit(self, actor, action, detail):
        with self._write():
            self._audit(actor, action, detail)

    def _audit(self, actor, action, detail):
        self._db.execute("INSERT INTO audit(actor,action,detail,created_at) VALUES(?,?,?,?)",
                         (identifier(actor), identifier(action), packed(detail), now()))

    def audits(self, limit=100):
        with self._lock:
            rows = self._db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?",
                                    (checked_limit(limit, 500),))
            return [decoded(r, "detail") for r in rows]

    def create_task(self, task_id, project, prompt, previous_task_id=None, *, actor=None, recipe_id=None):
        timestamp = now()
        values = (identifier(task_id), identifier(project), text_field(prompt, "prompt", 65536),
                  timestamp, timestamp)
        with self._write():
            self._db.execute("INSERT INTO tasks VALUES(?,?,?,'queued',NULL,NULL,'{}',?,?)", values)
            if previous_task_id is not None:
                previous = self._db.execute(
                    "SELECT project, status FROM tasks WHERE id=?", (previous_task_id,)).fetchone()
                if previous is None or previous["project"] != project or previous["status"] != "completed":
                    raise ValueError("Follow-up requires a completed task in the same project")
            self.conversations.register_legacy_project(project, timestamp)
            self._add_event(task_id, "status", {"status": "queued"})
            if previous_task_id is not None:
                self._add_event(task_id, "followup", {"previous_task": previous_task_id})
            if recipe_id is not None:
                if previous_task_id is not None or actor is None:
                    raise ValueError("Recipe runs require an actor and a fresh task")
                self.recipe(project, recipe_id)
                self._add_event(task_id, "recipe.run", {"recipe_id": recipe_id})
                self._audit(actor, "recipe.run", {"recipe_id": recipe_id, "id": task_id, "project": project})
            elif actor is not None:
                if previous_task_id is None:
                    self._audit(actor, "task.submit", {"id": task_id, "project": project})
                else:
                    self._audit(actor, "task.followup", {"id": task_id, "previous_task": previous_task_id})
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

    def task_summaries(self, project, limit=100):
        """Project polling never needs to read or deserialize full report bodies."""
        with self._lock:
            rows = self._db.execute(
                """SELECT id, project, prompt, status, error, usage, created_at, updated_at
                   FROM tasks WHERE project=? ORDER BY created_at DESC LIMIT ?""",
                (identifier(project), checked_limit(limit, 500)))
            return [decoded(row, "usage") for row in rows]

    def history_page(self, project, before=None, limit=50):
        """Keyset paging keeps the next page stable as newer jobs arrive or disappear."""
        identifier(project)
        checked_limit(limit, 100)
        clause = ""
        params = [project]
        if before is not None:
            try:
                if not isinstance(before, str) or not 1 <= len(before) <= 2048:
                    raise ValueError
                raw = base64.b64decode(before + "=" * (-len(before) % 4), altchars=b"-_", validate=True)
                parts = json.loads(raw)
                if not isinstance(parts, list) or len(parts) != 3:
                    raise ValueError
                cursor_project, timestamp, key = parts
                if cursor_project != project or not isinstance(timestamp, str) or len(timestamp) != 32:
                    raise ValueError
                if datetime.fromisoformat(timestamp).isoformat(timespec="microseconds") != timestamp:
                    raise ValueError
                identifier(key)
            except (ValueError, TypeError, RecursionError):
                raise ValueError("Invalid project history cursor") from None
            clause = " AND (created_at,id)<(?,?)"
            params.extend([timestamp, key])
        with self._lock:
            rows = self._db.execute(
                f"""SELECT id,project,prompt,status,error,usage,created_at,updated_at FROM tasks
                    WHERE project=?{clause} ORDER BY created_at DESC,id DESC LIMIT ?""",
                [*params, limit + 1]).fetchall()
        items = [decoded(row, "usage") for row in rows[:limit]]
        cursor = None
        if len(rows) > limit:
            tail = items[-1]
            raw = json.dumps([project, tail["created_at"], tail["id"]]).encode("utf-8")
            cursor = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        return {"items": items, "next_cursor": cursor}

    def export_task(self, project, task_id, actor):
        if actor not in {"admin", "operator"}:
            raise PermissionError("An operator is required to export task data")
        with self._write():
            keys = (identifier(project), identifier(task_id))
            self._audit(actor, "history.export", {"id": task_id, "project": project})
            row = self._db.execute("SELECT * FROM tasks WHERE project=? AND id=?",
                                   keys).fetchone()
            task = decoded(row, "result", "usage")
            events = self._db.execute("SELECT * FROM events WHERE task_id=? ORDER BY id", (task_id,))
            snapshot = {"version": 1, "project": project, "task": task,
                        "events": [decoded(event, "detail") for event in events]}
            return snapshot

    def delete_task(self, project, task_id, actor):
        if actor != "admin":
            raise PermissionError("An administrator is required to delete task data")
        with self._write():
            keys = (identifier(project), identifier(task_id))
            # Deleting the row and cascading its timeline are one SQLite transaction.
            # Follow-up events on surviving children retain the ancestor's historical ID.
            cursor = self._db.execute("""DELETE FROM tasks WHERE project=? AND id=?
                AND status IN ('completed','failed','cancelled','interrupted')""", keys)
            if not cursor.rowcount:
                if self._db.execute("SELECT 1 FROM tasks WHERE project=? AND id=?", keys).fetchone():
                    raise ActiveTaskError("Finish or cancel the task before deleting it")
                raise KeyError("Resource unavailable")
            self._audit(actor, "history.delete", {"id": task_id, "project": project})

    def set_task(self, task_id, status, result=None, error=None, usage=None, *, cancel_actor=None):
        with self._write():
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
            if cancel_actor is not None:
                if status != "cancelled":
                    raise ValueError("Cancel audit requires a cancelled task")
                self._audit(cancel_actor, "task.cancel", {"id": task_id})
            return self.task(task_id)

    def _add_event(self, task_id, kind, detail):
        self._db.execute("INSERT INTO events(task_id,kind,detail,created_at) VALUES(?,?,?,?)",
                         (task_id, identifier(kind), packed(detail), now()))

    def add_event(self, task_id, kind, detail):
        with self._write():
            self._add_event(task_id, kind, detail)

    def events(self, task_id, after=0, limit=200):
        if type(after) is not int or not 0 <= after <= (1 << 63) - 1:
            raise ValueError("Invalid event cursor")
        with self._lock:
            if not self._db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise KeyError("Resource unavailable")
            rows = self._db.execute(
                "SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id LIMIT ?",
                (task_id, after, checked_limit(limit, 1000)))
            return [decoded(r, "detail") for r in rows]

    def recover(self):
        with self._write():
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
        with self._write():
            note_id = self._insert_note(project, scope, owner, title, content, kind)
            return self.note(note_id, project, "user")

    def _insert_note(self, project, scope, owner, title, content, kind):
        """Insert validated note data within an existing write transaction."""
        text_field(title, "title", 256)
        text_field(content, "content", 65536)
        note_id, timestamp = uuid.uuid4().hex, now()
        count = self._db.execute(
            "SELECT COUNT(*) FROM notes WHERE project=? AND kind IN ('note','document')", (project,),
        ).fetchone()[0]
        if count >= MAX_NOTES:
            raise ValueError("Project knowledge quota reached")
        self._db.execute("INSERT INTO notes VALUES(?,?,?,?,?,?,?,?,?)",
                         (note_id, project, scope, owner, title, content, kind, timestamp, timestamp))
        self.conversations.register_legacy_project(project, timestamp)
        self._index(note_id, title, content)
        self._audit("user", "knowledge.create", {"id": note_id, "project": project})
        return note_id

    def note(self, note_id, project, actor):
        with self._lock:
            return decoded(self._db.execute(f"SELECT n.* FROM notes n WHERE {VISIBLE} AND n.id=?",
                           (identifier(project), identifier(actor), actor, note_id)).fetchone())

    def list_notes(self, project, actor, limit=100, *, offset=0):
        if type(offset) is not int or not 0 <= offset <= MAX_NOTES:
            raise ValueError("Invalid knowledge offset")
        with self._lock:
            rows = self._db.execute(f"""SELECT n.* FROM notes n WHERE {VISIBLE}
                ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?""",
                (identifier(project), identifier(actor), actor, checked_limit(limit, MAX_NOTES), offset))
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
        with self._write():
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
        with self._write():
            self.note(note_id, project, actor)
            self._db.execute("DELETE FROM notes WHERE id=?", (note_id,))
            self._audit(actor, "knowledge.delete", {"id": note_id, "project": project})

    def recipes(self, project):
        with self._lock:
            rows = self._db.execute(
                "SELECT id,title,content FROM notes WHERE project=? AND kind='automation' ORDER BY title,id",
                (identifier(project),))
            return [decoded(row, "content") for row in rows]

    def recipe(self, project, recipe_id):
        with self._lock:
            row = self._db.execute(
                "SELECT id,title,content FROM notes WHERE project=? AND kind='automation' AND id=?",
                (identifier(project), identifier(recipe_id))).fetchone()
            return decoded(row, "content")

    def save_recipe(self, project, title, content, actor, recipe_id=None):
        project, title = identifier(project), text_field(title, "title", 256)
        with self._write():
            timestamp = now()
            if recipe_id is None:
                count = self._db.execute("SELECT COUNT(*) FROM notes WHERE project=? AND kind='automation'",
                                         (project,)).fetchone()[0]
                if count >= 32:
                    raise ValueError("Project recipe limit reached")
                recipe_id = uuid.uuid4().hex
                self._db.execute("INSERT INTO notes VALUES(?,?,?,?,?,?,?,?,?)",
                                 (recipe_id, project, "private", "user", title, packed(content, 24_000),
                                  "automation", timestamp, timestamp))
                self.conversations.register_legacy_project(project, timestamp)
                action = "recipe.create"
            else:
                self.recipe(project, recipe_id)
                self._db.execute("UPDATE notes SET title=?,content=?,updated_at=? WHERE id=?",
                                 (title, packed(content, 24_000), timestamp, recipe_id))
                action = "recipe.update"
            self._audit(actor, action, {"id": recipe_id, "project": project})
            return self.recipe(project, recipe_id)

    def delete_recipe(self, project, recipe_id, actor):
        with self._write():
            self.recipe(project, recipe_id)
            self._db.execute("DELETE FROM notes WHERE id=?", (recipe_id,))
            self._audit(actor, "recipe.delete", {"id": recipe_id, "project": project})

    def request_file_delete(self, actor, project, path, fingerprint, ttl_seconds=600):
        if not 1 <= ttl_seconds <= 600:
            raise ValueError("Invalid approval lifetime")
        request_id = uuid.uuid4().hex
        expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
        with self._write():
            self._db.execute("INSERT INTO approvals VALUES(?,'files.delete',?,?,?,?, 'pending',NULL,?,?)",
                             (request_id, identifier(actor), identifier(project), path, packed(fingerprint),
                              now(), expires.isoformat(timespec="microseconds")))
            self._audit(actor, "approval.request", {"id": request_id, "action": "files.delete"})
            return self.approval(request_id)

    def approval(self, request_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE id=?", (request_id,)).fetchone()
            return decoded(row, "fingerprint")

    def approvals(self, limit=100, project=None):
        with self._write():
            self._db.execute("UPDATE approvals SET status='expired' WHERE status='pending' AND expires_at<=?", (now(),))
            if project is not None:
                identifier(project)
            rows = self._db.execute(
                """SELECT * FROM approvals WHERE (? IS NULL OR project=?)
                   ORDER BY status='pending' DESC, created_at DESC LIMIT ?""",
                (project, project, checked_limit(limit, 500)))
            return [decoded(r, "fingerprint") for r in rows]

    def claim_delete(self, request_id, actor, approve):
        with self._write():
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
        with self._write():
            status = "executed" if success else "failed"
            cursor = self._db.execute("UPDATE approvals SET status=? WHERE id=? AND status='executing'",
                                      (status, request_id))
            if not cursor.rowcount:
                raise ValueError("Approval is no longer executable")
            record = self.approval(request_id)
            self._audit(record["reviewer"], "approval.finish", {"id": request_id, "status": status})
            return record
