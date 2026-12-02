"""Read the database component of an authorized Relay archive, entirely offline."""

import hashlib
import hmac
import json
import os
import re
import sqlite3
import stat
import time

from .common import WALL_SECONDS, InspectorError, open_directory, parse_json
from .projection import project_event, project_run


DATABASE = "workbench.sqlite3"
MAX_DATABASE = 64 * 1024 * 1024
MAX_MANIFEST = 1024 * 1024
MAX_EVENTS = 5000
MAX_LIST = 20

# The rows of the same catalog query that memory.store.check_schema compares with
# release DDL. Pin it *before* querying data: a view, virtual table, collation,
# generated column or missing identity constraint cannot masquerade as a release table.
_CATALOG_SHA256 = {
    13: "51b34576ef1fc50a395c8cc46ed280b55890ea2cd74e92ca3066996601d83369",
    14: "8813df2af811e0482e472e1900bd34904c892bd8f1208b6e08d2ea27b264fd3e",
    15: "f101d0f4cd3567025a1e57c236485aa6f431d6ae8ab0bafe079bac19da1db731",
}
_CATALOG_ROWS = 57
_PROJECT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}")
_RUN_ID = re.compile(r"[0-9a-f]{32}")
_STATUSES = {"queued", "running", "completed", "failed", "cancelled", "interrupted"}
_FROM_RUN = " FROM conversation_runs AS r JOIN conversations AS c ON c.id = r.conversation "
_SCOPE = " WHERE c.project = ? AND r.id = ? "
_READ_COLUMNS = {
    "conversations": {"id", "project"},
    "conversation_runs": {"sequence", "id", "conversation", "mode", "status", "strength",
                          "max_tokens", "dispatches", "created_at", "updated_at", "plan",
                          "usage", "error", "result"},
    "conversation_run_steps": {"run_id", "node_id", "attempts"},
    "conversation_run_events": {"run_id", "id", "kind", "created_at", "detail"},
    "engineering_conversation_runs": {"run_id"},
}


def _member(directory, name, limit, *, expected_size=None):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise InspectorError("The archive member must be a regular file with a single link.")
        if not 0 < before.st_size <= limit:
            raise InspectorError("The archive member is empty or exceeds the input limit.")
        if expected_size is not None and before.st_size != expected_size:
            raise InspectorError("Database length disagrees with the manifest.")
        data = stream.read(before.st_size + 1)
        after = os.fstat(stream.fileno())
    if before.st_ctime_ns != after.st_ctime_ns or len(data) != before.st_size:
        raise InspectorError("Archive changed during the read.")
    return data


def _database_bytes(path):
    with open_directory(path) as directory:
        initial = os.fstat(directory).st_ctime_ns
        for name in (".instance.lock", DATABASE + "-wal", DATABASE + "-shm", DATABASE + "-journal"):
            try:
                os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise InspectorError("Expected a detached archive without database sidecars or an instance lock.")
        manifest = parse_json(_member(directory, "manifest.json", MAX_MANIFEST))
        if not isinstance(manifest, dict) or type(manifest.get("format")) is not int or manifest["format"] != 1:
            raise InspectorError("Unsupported Relay archive format.")
        if type(manifest.get("schema")) is not int or manifest["schema"] not in _CATALOG_SHA256:
            raise InspectorError("Unsupported Relay archive database schema.")
        workspace = manifest.get("workspace")
        if (not isinstance(workspace, dict) or not isinstance(workspace.get("files"), dict)
                or not isinstance(workspace.get("directories"), list)):
            raise InspectorError("Invalid Relay archive manifest.")
        record = manifest.get("database")
        if (not isinstance(record, dict) or type(record.get("bytes")) is not int
                or not 0 < record["bytes"] <= MAX_DATABASE or not isinstance(record.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])):
            raise InspectorError("Invalid database metadata in archive manifest.")
        data = _member(directory, DATABASE, MAX_DATABASE, expected_size=record["bytes"])
        digest = hashlib.sha256(data).hexdigest()
        if not hmac.compare_digest(record["sha256"], digest):
            raise InspectorError("Database digest disagrees with the manifest.")
        if os.fstat(directory).st_ctime_ns != initial:
            raise InspectorError("Archive changed during the read.")
    if not data.startswith(b"SQLite format 3\0") or data[18:20] != b"\x01\x01":
        raise InspectorError("Expected a detached SQLite archive using the release backup format.")
    return data, digest, manifest["schema"]


def _catalog(db, schema):
    if db.execute("PRAGMA user_version").fetchone()[0] != schema:
        raise InspectorError("Database version disagrees with the manifest.")
    rows = []
    size = 0
    query = """SELECT type,name,tbl_name,sql FROM sqlite_schema
               WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name LIMIT ?"""
    for row in db.execute(query, (_CATALOG_ROWS + 1,)):
        if not all(isinstance(item, str) for item in row):
            raise InspectorError("Invalid SQLite catalog.")
        size += sum(len(item) for item in row)
        if size > 64 * 1024:
            raise InspectorError("SQLite catalog exceeds the schema limit.")
        rows.append(tuple(row))
    encoded = json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    if len(rows) != _CATALOG_ROWS or hashlib.sha256(encoded).hexdigest() != _CATALOG_SHA256[schema]:
        raise InspectorError("Database schema differs from the supported Relay release.")


def _authorize(action, table, column, database, indirect):
    if indirect is None:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database == "main" and column in _READ_COLUMNS.get(table, ()):
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _check_indexes(db):
    # A digest can match a manifest for a corrupt source. SQLite quick_check skips
    # index/table agreement, allowing a stale index to silently hide timeline rows.
    # Check only the ordinary tables our reader relies on; no other project payloads
    # are exported, decoded or retained by Python during these storage checks.
    for table in _READ_COLUMNS:
        issues = db.execute(f"PRAGMA main.integrity_check('{table}')")
        if issues.fetchone() != ("ok",):
            raise InspectorError("Run tables or indexes failed SQLite integrity checks.")


def _object(raw, limit):
    if raw is None:
        return None
    if not isinstance(raw, str) or len(raw) > limit or len(raw.encode("utf-8")) > limit:
        raise InspectorError("A stored JSON field exceeds its source contract.")
    value = parse_json(raw)
    if not isinstance(value, dict):
        raise InspectorError("A stored JSON field has an unsupported shape.")
    return value


def _check_project(value):
    if not isinstance(value, str) or not _PROJECT.fullmatch(value):
        raise InspectorError("Invalid project identifier.")


def _index_entry(row):
    if (not isinstance(row["id"], str) or not _RUN_ID.fullmatch(row["id"])
            or not isinstance(row["conversation"], str) or not _RUN_ID.fullmatch(row["conversation"])
            or row["status"] not in _STATUSES):
        raise InspectorError("Invalid run index record.")
    result = dict(row)
    result["created_at"] = project_run({"created_at": row["created_at"]}).get("created_at")
    return result


class Archive:
    """A scoped reader; only the two fixed archive members are opened."""

    def __init__(self, path):
        self.path = path
        self.digest = None
        self.schema = None
        self.list_was_truncated = False
        self._db = None

    def __enter__(self):
        try:
            deadline = time.monotonic() + WALL_SECONDS
            data, self.digest, self.schema = _database_bytes(self.path)
            self._db = sqlite3.connect(":memory:")
            db = self._db
            db.deserialize(data)
            del data
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 512 * 1024)
            db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA query_only=ON")
            _catalog(db, self.schema)
            _check_indexes(db)
            db.row_factory = sqlite3.Row
            db.set_authorizer(_authorize)
        except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
            self.__exit__()
            if isinstance(exc, InspectorError):
                raise
            raise InspectorError("Could not read a supported Relay archive.") from None
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *args):
        if self._db is not None:
            self._db.close()
            self._db = None

    def list_runs(self, project):
        _check_project(project)
        query = ("SELECT r.id, r.conversation, r.status, r.created_at" + _FROM_RUN
                 + "WHERE c.project = ? ORDER BY r.sequence DESC LIMIT ?")
        try:
            rows = self._db.execute(query, (project, MAX_LIST + 1)).fetchall()
            self.list_was_truncated = len(rows) > MAX_LIST
            return [_index_entry(row) for row in rows[:MAX_LIST]]
        except sqlite3.Error:
            raise InspectorError("Could not read the scoped run index.") from None

    def read_run(self, project, run_id):
        _check_project(project)
        if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
            raise InspectorError("Invalid run identifier.")
        scope = (project, run_id)
        try:
            row = self._db.execute("""
                SELECT r.id, r.conversation, c.project, r.status, r.mode, r.strength,
                       r.max_tokens, r.dispatches, r.created_at, r.updated_at,
                       r.plan, r.result, r.error, r.usage,
                       CASE WHEN g.run_id IS NOT NULL THEN 'engineering' END AS strategy"""
                + _FROM_RUN + "LEFT JOIN engineering_conversation_runs AS g ON g.run_id = r.id"
                + _SCOPE, scope).fetchone()
            if row is None:
                raise InspectorError("Run is unavailable in this project.")
            run = dict(row)
            if (run["id"] != run_id or run["project"] != project or not isinstance(run["conversation"], str)
                    or not _RUN_ID.fullmatch(run["conversation"])):
                raise InspectorError("Invalid scoped run identity.")
            for field, limit in (("plan", 65536), ("result", 131072), ("error", 65536), ("usage", 4096)):
                run[field] = _object(run[field], limit)
            steps = self._db.execute(
                "SELECT s.run_id, s.node_id, s.attempts" + _FROM_RUN
                + "JOIN conversation_run_steps AS s ON s.run_id = r.id" + _SCOPE
                + "ORDER BY s.node_id LIMIT 129", scope)
            run["steps"] = {}
            for step in steps:
                if step["run_id"] != run_id:
                    raise InspectorError("Invalid step ownership.")
                if len(run["steps"]) >= 128:
                    raise InspectorError("Too many stored steps for this inspector.")
                run["steps"][step["node_id"]] = {"node_id": step["node_id"], "attempts": step["attempts"]}
            run = project_run(run)
            query = ("SELECT e.run_id, e.id, e.kind, e.created_at, e.detail" + _FROM_RUN
                     + "JOIN conversation_run_events AS e ON e.run_id = r.id" + _SCOPE
                     + "ORDER BY e.id LIMIT ?")
            events = []
            for row in self._db.execute(query, (*scope, MAX_EVENTS + 1)):
                if len(events) == MAX_EVENTS:
                    raise InspectorError("Run exceeds the event limit.")
                event = dict(row)
                if event.pop("run_id") != run_id:
                    raise InspectorError("Invalid event ownership.")
                event["detail"] = _object(event["detail"], 16384)
                events.append(project_event(event))
            return run, events
        except InspectorError:
            raise
        except (sqlite3.Error, ValueError, OverflowError):
            raise InspectorError("Could not read the scoped run evidence.") from None
