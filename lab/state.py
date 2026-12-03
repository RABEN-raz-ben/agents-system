"""Private SQLite history for improvement work, independent from application state."""

from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

from automation.lab_intents import validated
from backend.runtime import InstanceLock

_SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets(
    digest TEXT PRIMARY KEY, version TEXT NOT NULL, source BLOB NOT NULL, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, dataset TEXT REFERENCES datasets(digest),
    request_id TEXT, inputs TEXT NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, completed_at TEXT, result TEXT);
CREATE INDEX IF NOT EXISTS lab_run_order ON runs(created_at DESC,id);
CREATE TABLE IF NOT EXISTS checkpoints(
    run_id TEXT NOT NULL REFERENCES runs(id), step TEXT NOT NULL,
    evidence TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(run_id,step));
CREATE TABLE IF NOT EXISTS champions(
    key TEXT PRIMARY KEY, dataset TEXT NOT NULL REFERENCES datasets(digest),
    run_id TEXT NOT NULL REFERENCES runs(id), evidence TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS learnings(
    id TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL REFERENCES runs(id),
    verdict TEXT NOT NULL, note TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS requests(
    id TEXT PRIMARY KEY, envelope TEXT NOT NULL, status TEXT NOT NULL,
    recorded_at TEXT NOT NULL, run_id TEXT REFERENCES runs(id), result TEXT);
"""
_MAX_PAYLOAD = 1_500_000


def stamp():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def encoded(value):
    result = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if len(result.encode()) > _MAX_PAYLOAD:
        raise ValueError("Lab record exceeds its byte limit")
    return result


def identity(value):
    return sha256(encoded(value).encode()).hexdigest()


def private_directory(path):
    path = Path(path).absolute()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("Lab state requires an owner-only directory")
    finally:
        os.close(fd)
    return path


class LabLedger:
    def __init__(self, home):
        self.home = private_directory(home)
        if any(os.path.lexists(self.home / name) for name in (
            "workbench.sqlite3", "automation-webhooks", "integration-credentials",
        )):
            raise PermissionError("The lab needs its own directory outside live Relay state")
        self.db = None
        self.lock = None

    def __enter__(self):
        self.lock = InstanceLock(self.home)
        self.lock.__enter__()
        try:
            path = self.home / "lab.sqlite3"
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                        or stat.S_IMODE(info.st_mode) != 0o600):
                    raise PermissionError("Invalid lab database file")
            finally:
                os.close(fd)
            self.db = sqlite3.connect(path)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA trusted_schema=OFF")
            self.db.executescript(_SCHEMA)
            with self.db:
                self.db.execute("UPDATE runs SET status='interrupted',completed_at=? WHERE status='running'", (stamp(),))
                self.db.execute("UPDATE requests SET status='interrupted' WHERE status='running'")
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        if self.db is not None:
            self.db.close()
        if self.lock is not None:
            self.lock.__exit__(*exc)

    def register_dataset(self, digest, version, source):
        if len(source) > _MAX_PAYLOAD or sha256(source).hexdigest() != digest:
            raise ValueError("Dataset source does not match its reviewed digest")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO datasets VALUES(?,?,?,?)", (digest, version, source, stamp()))

    def begin(self, kind, *, dataset=None, request=None, inputs=None):
        key = uuid4().hex
        with self.db:
            if request is not None and not self.db.execute(
                "SELECT 1 FROM requests WHERE id=? AND status='running' AND run_id IS NULL", (request,),
            ).fetchone():
                raise ValueError("The lab request is not an unclaimed dispatch")
            self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,'running',?,NULL,NULL)",
                            (key, kind, dataset, request, encoded(inputs or {}), stamp()))
            if request:
                self.db.execute("UPDATE requests SET run_id=? WHERE id=?", (key, request))
        return key

    def continue_run(self, kind, former, inputs, receipts):
        """Atomically link a resumed run and inherit its completed receipts."""
        run = uuid4().hex
        at = stamp()
        with self.db:
            self.db.execute("INSERT INTO runs VALUES(?,?,NULL,NULL,?,'running',?,NULL,NULL)",
                            (run, kind, encoded(inputs), at))
            self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?)",
                            (former, "resumed", encoded({"run_id": run}), at))
            self.db.executemany("INSERT INTO checkpoints VALUES(?,?,?,?)",
                                ((run, key, encoded(evidence), at) for key, evidence in receipts))
        return run

    def checkpoint(self, run_id, step, evidence):
        with self.db:
            self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?)", (run_id, step, encoded(evidence), stamp()))

    def finish(self, run_id, outcome, *, failed=False, learning=None, champions=()):
        status = "failed" if failed else "completed"
        with self.db:
            row = self.db.execute("SELECT request_id FROM runs WHERE id=? AND status='running'", (run_id,)).fetchone()
            if row is None:
                raise ValueError("The experiment is already terminal")
            self.db.execute("UPDATE runs SET status=?,completed_at=?,result=? WHERE id=?",
                            (status, stamp(), encoded(outcome), run_id))
            for key, dataset, evidence in champions:
                self.db.execute("INSERT OR IGNORE INTO champions VALUES(?,?,?,?,?)",
                                (key, dataset, run_id, encoded(evidence), stamp()))
            if learning is not None:
                verdict, note = learning
                self.db.execute("INSERT INTO learnings VALUES(?,?,?,?,?)",
                                (uuid4().hex, run_id, verdict, encoded(note), stamp()))
            if row["request_id"]:
                self.db.execute("UPDATE requests SET status=?,result=? WHERE id=?",
                                (status, encoded({"run_id": run_id}), row["request_id"]))

    def set_initial_champion(self, key, run_id, dataset, evidence):
        """Record the measured incumbent once. Candidate results cannot replace it."""
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO champions VALUES(?,?,?,?,?)",
                            (key, dataset, run_id, encoded(evidence), stamp()))

    def champion(self, key):
        row = self.db.execute("SELECT * FROM champions WHERE key=?", (key,)).fetchone()
        return None if row is None else dict(row, evidence=json.loads(row["evidence"]))

    def champions(self):
        return [dict(row, evidence=json.loads(row["evidence"])) for row in self.db.execute(
            "SELECT * FROM champions ORDER BY recorded_at DESC LIMIT 32",
        )]

    def learn(self, run_id, verdict, note):
        with self.db:
            self.db.execute("INSERT INTO learnings VALUES(?,?,?,?,?)",
                            (uuid4().hex, run_id, verdict, encoded(note), stamp()))

    def history(self, limit=25):
        return [dict(row, inputs=json.loads(row["inputs"])) for row in self.db.execute(
            "SELECT id,kind,dataset,request_id,inputs,status,created_at,completed_at FROM runs "
            "ORDER BY created_at DESC LIMIT ?", (min(100, max(1, limit)),),
        )]

    def inspect(self, run_id):
        row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError("Experiment unavailable")
        steps = [dict(item, evidence=json.loads(item["evidence"])) for item in self.db.execute(
            "SELECT step,evidence,created_at FROM checkpoints WHERE run_id=? ORDER BY created_at,step", (run_id,),
        )]
        return dict(row, inputs=json.loads(row["inputs"]),
                    result=json.loads(row["result"]) if row["result"] is not None else None, checkpoints=steps)

    def queue(self, envelope):
        envelope = validated(envelope)
        raw = encoded(envelope)
        with self.db:
            row = self.db.execute("SELECT envelope FROM requests WHERE id=?", (envelope["id"],)).fetchone()
            if row is not None:
                if raw != row["envelope"]:
                    raise ValueError("A lab request ID already has different data")
                return False
            if self.db.execute("SELECT count(*) FROM requests WHERE status='queued'").fetchone()[0] >= 128:
                raise ValueError("The lab request backlog is full")
            self.db.execute("INSERT INTO requests VALUES(?,?,'queued',?,NULL,NULL)", (envelope["id"], raw, stamp()))
            return True

    def take(self, profiles):
        with self.db:
            for row in self.db.execute("SELECT id,envelope FROM requests WHERE status='queued' ORDER BY recorded_at,id"):
                envelope = json.loads(row["envelope"])
                if envelope["profile"] in profiles:
                    self.db.execute("UPDATE requests SET status='running' WHERE id=?", (row["id"],))
                    return envelope
        return None

    def reject(self, request_id, reason):
        with self.db:
            self.db.execute("UPDATE requests SET status='failed',result=? WHERE id=? AND status='running'",
                            (encoded({"error": reason}), request_id))

    def request_history(self):
        return [dict(row, envelope=json.loads(row["envelope"]),
                     result=json.loads(row["result"]) if row["result"] else None) for row in self.db.execute(
            "SELECT * FROM requests ORDER BY recorded_at DESC LIMIT 50",
        )]

    def learning_history(self):
        return [dict(row, note=json.loads(row["note"])) for row in self.db.execute(
            "SELECT * FROM learnings ORDER BY recorded_at DESC LIMIT 50",
        )]


@contextmanager
def report_directory(home, run_id):
    target = home / "reports" / run_id
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    yield target


def write_artifact(path, data):
    raw = data if isinstance(data, bytes) else data.encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return sha256(raw).hexdigest()
