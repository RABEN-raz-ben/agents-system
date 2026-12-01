"""Private broker supervisor for declarative applications rendered by trusted code."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import time

from .app_schema import AppError, AppStore, migrate, revision, run_spec_tests, validate_spec
from .protocol import ExecutionError, PROJECT, SHA, digest


MAX_PROJECTS = 32
MAX_LIVE = 6
MAX_CANDIDATES = 8
CANDIDATE_TTL = 3600
RUNTIME_TTL = 900
SERVER = Path(__file__).with_name("app_server.py").absolute()
DIR = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
CATALOG = """
CREATE TABLE IF NOT EXISTS candidates(
 project TEXT, base TEXT, revision TEXT, spec TEXT NOT NULL, tests TEXT NOT NULL, created INTEGER NOT NULL,
 PRIMARY KEY(project,base,revision));
CREATE TABLE IF NOT EXISTS sessions(
 project TEXT, generation TEXT, revision TEXT NOT NULL, owner TEXT NOT NULL, pid INTEGER NOT NULL,
 identity TEXT NOT NULL, expires INTEGER NOT NULL, port INTEGER NOT NULL, token TEXT NOT NULL,
 passwords TEXT NOT NULL, active INTEGER NOT NULL, PRIMARY KEY(project,generation));
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON sessions(project) WHERE active=1;
CREATE TABLE IF NOT EXISTS events(project TEXT,event TEXT,revision TEXT,at TEXT);
"""


def _error(code, message):
    raise ExecutionError(code, message)


def _private(path, *, create=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except FileNotFoundError:
        if not create:
            return
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            _error("app_storage", "Application state must use private broker-owned files")
    finally:
        os.close(fd)


@contextmanager
def _database(path):
    _private(path, create=True)
    for suffix in ("-journal", "-wal", "-shm"):
        _private(Path(str(path) + suffix))
    with closing(sqlite3.connect(path, timeout=2, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA max_page_count=8192")
        yield db


def _identity(pid):
    # Pair the persisted boot ID and process birth tick with an opened pidfd.
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    row = Path(f"/proc/{pid}/stat").read_text()
    values = row[row.rindex(")") + 2:].split()
    if values[0] in {"Z", "X"} or Path(f"/proc/{pid}").stat().st_uid != os.getuid():
        raise ProcessLookupError
    return boot + "/" + values[19]


def _pidfd(row):
    try:
        fd = os.pidfd_open(row["pid"])
    except ProcessLookupError:
        return None
    try:
        if _identity(row["pid"]) == row["identity"]:
            return fd
    except (FileNotFoundError, ProcessLookupError):
        pass
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


def _terminate(fd):
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            signal.pidfd_send_signal(fd, sig)
        except ProcessLookupError:
            return
        if poll.poll(1200):
            return
    _error("app_busy", "Application shutdown could not be confirmed")


def _log(db, project, event, rev):
    db.execute("INSERT INTO events VALUES(?,?,?,?)",
               (project, event, rev, datetime.now(timezone.utc).isoformat(timespec="seconds")))
    db.execute("DELETE FROM events WHERE rowid IN (SELECT rowid FROM events WHERE project=? "
               "ORDER BY rowid DESC LIMIT -1 OFFSET 64)", (project,))
    db.execute("DELETE FROM events WHERE rowid IN (SELECT rowid FROM events ORDER BY rowid DESC LIMIT -1 OFFSET 2048)")


def _fields(args, expected):
    if type(args) is not dict or set(args) != set(expected):
        _error("invalid_arguments", "Unexpected application operation arguments")
    for name in expected:
        if name.endswith("revision"):
            value = args[name]
            if value is None and name == "base_revision":
                continue
            if not isinstance(value, str) or not SHA.fullmatch(value):
                _error("invalid_arguments", "Application operation requires an exact revision")


def _url(row):
    return f"http://127.0.0.1:{row['port']}/{row['token']}/"


def _spec(path):
    if not os.path.lexists(path):
        return None
    with _database(path) as db:
        try:
            return AppStore(db).spec()
        except AppError as error:
            if error.code == "not_installed":
                return None
            raise


class AppRuntime:
    """All supervisors sharing this private root use the same lifecycle and adoption lock."""

    def __init__(self, root, *, ttl_seconds=RUNTIME_TTL):
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= RUNTIME_TTL:
            raise ValueError("Invalid application lifetime")
        self.root = Path(root).absolute()
        self.ttl_seconds = ttl_seconds
        self.owner = secrets.token_hex(16)
        self.children = {}

    @contextmanager
    def _locked(self):
        self.root.mkdir(mode=0o700, exist_ok=True, parents=True)
        fd = os.open(self.root, DIR)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                _error("app_storage", "Application runtime directory must be private")
            deadline = time.monotonic() + 8
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        _error("app_busy", "Application supervisor is busy")
                    time.sleep(.025)
            with _database(self.root / "catalog.sqlite") as catalog:
                catalog.executescript(CATALOG)
                self._collect(catalog)
                yield catalog
        finally:
            os.close(fd)

    def _collect(self, db):
        for generation, process in list(self.children.items()):
            if process.poll() is not None:
                del self.children[generation]
        db.execute("DELETE FROM candidates WHERE created < ?", (int(time.time()) - CANDIDATE_TTL,))
        for row in db.execute("SELECT * FROM sessions").fetchall():
            fd = _pidfd(row)
            if fd is not None:
                try:
                    if row["active"] and row["expires"] > time.time():
                        continue
                    _terminate(fd)
                finally:
                    os.close(fd)
            db.execute("DELETE FROM sessions WHERE project=? AND generation=?", (row["project"], row["generation"]))
            _log(db, row["project"], "expired" if row["expires"] <= time.time() else "exited", row["revision"])

    @staticmethod
    def _active(db, project):
        return db.execute("SELECT * FROM sessions WHERE project=? AND active=1", (project,)).fetchone()

    def dispatch(self, project, op, args):
        if not isinstance(project, str) or not PROJECT.fullmatch(project):
            _error("invalid_arguments", "Invalid application project")
        operations = {"inspect": (), "propose": ("base_revision", "spec"), "review": ("base_revision", "candidate_revision"),
                      "adopt": ("base_revision", "candidate_revision"), "start": ("revision",), "restart": ("revision",),
                      "stop": (), "status": (), "logs": (), "access": ()}
        op = op.removeprefix("application.")
        if op not in operations:
            _error("capability_denied", "Unknown application operation")
        expected = None
        if op in {"start", "stop", "restart", "access"} and isinstance(args, dict) and "_expected_state" in args:
            args = dict(args)
            expected = args.pop("_expected_state")
            if type(expected) is not dict or set(expected) != {"revision", "instance_id"}:
                _error("invalid_arguments", "Invalid reviewed application state")
        _fields(args, operations[op])
        try:
            with self._locked() as db:
                return self._dispatch(db, project, op, args, expected)
        except AppError as error:
            raise ExecutionError(error.code, "Application descriptor or data failed validation") from None
        except (OSError, sqlite3.Error):
            raise ExecutionError("app_storage", "Private application storage or lifecycle operation failed") from None

    def _dispatch(self, db, project, op, args, expected):
        path = self.root / (digest(project.encode()) + ".sqlite")
        spec = _spec(path)
        current = revision(spec) if spec is not None else None
        active = self._active(db, project)
        binding = {"revision": current, "instance_id": active["generation"] if active else None}
        if expected is not None and expected != binding:
            _error("conflict", "Application state changed after operator approval")
        status = {**binding, "status": "running" if active else "stopped"}
        if op == "inspect":
            candidates = db.execute("SELECT base,revision FROM candidates WHERE project=? AND base=? ORDER BY created DESC",
                                    (project, current or "")).fetchall()
            return {**status, "spec": spec, "candidates": [{"base_revision": q["base"] or None,
                                                           "candidate_revision": q["revision"]} for q in candidates]}
        if op == "status":
            return {**status, "health": ("ready" if self._healthy(active["port"], active["token"]) else "unavailable")
                    if active else "stopped"}
        if op == "logs":
            return {"events": [dict(row) for row in db.execute("SELECT event,revision,at FROM events WHERE project=? ORDER BY rowid",
                                                              (project,))]}
        if op == "access":
            if active is None:
                _error("app_stopped", "Start the application before requesting access")
            return {**status, "url": _url(active), "credentials": json.loads(active["passwords"])}
        if op == "stop":
            if active is not None:
                self._stop(db, active)
            return {**status, "status": "stopped", "instance_id": None}
        if op in {"start", "restart"}:
            if current is None or args["revision"] != current:
                _error("conflict", "The requested application revision is not installed")
            if active is not None and op == "start":
                return {**status, "url": _url(active)}
            return self._start(db, project, path, current, spec, active)
        if op == "propose":
            if current != args["base_revision"]:
                _error("conflict", "The active application revision changed")
            candidate = validate_spec(args["spec"])
            target = revision(candidate)
            if target == current:
                _error("unchanged_application", "The proposal makes no change to the installed application")
            checks = run_spec_tests(candidate)
            if not checks["total"] or checks["passed"] != checks["total"] or checks["failed"]:
                _error("checks_failed", "Declared application checks failed")
            # Rehearse the migration against a snapshot of existing data. The live DB remains read-only here.
            with closing(sqlite3.connect(":memory:", isolation_level=None)) as trial:
                if current is not None:
                    with _database(path) as source:
                        copy_deadline = time.monotonic() + 3
                        def limit_copy(_status, _remaining, _total):
                            if time.monotonic() >= copy_deadline:
                                _error("app_busy", "Timed out taking an application migration snapshot")
                        source.backup(trial, pages=64, progress=limit_copy, sleep=.025)
                try:
                    migrate(trial, candidate, current)
                except AppError as error:
                    if error.code == "conflict":
                        _error("incompatible_migration", "The proposal cannot preserve the installed schema and checks")
                    raise
            db.execute("INSERT INTO candidates VALUES(?,?,?,?,?,?) ON CONFLICT(project,base,revision) DO UPDATE SET created=excluded.created",
                       (project, current or "", target, json.dumps(candidate), json.dumps(checks), int(time.time())))
            db.execute("DELETE FROM candidates WHERE rowid IN (SELECT rowid FROM candidates WHERE project=? ORDER BY created DESC,"
                       "rowid DESC LIMIT -1 OFFSET ?)", (project, MAX_CANDIDATES))
            db.execute("DELETE FROM candidates WHERE rowid IN (SELECT rowid FROM candidates ORDER BY created DESC,"
                       "rowid DESC LIMIT -1 OFFSET 128)")
            _log(db, project, "proposed", target)
            return {"base_revision": current, "candidate_revision": target, "tests": checks}
        row = db.execute("SELECT spec,tests FROM candidates WHERE project=? AND base=? AND revision=?",
                         (project, args["base_revision"] or "", args["candidate_revision"])).fetchone()
        if row is None:
            _error("review_expired", "The reviewed candidate is missing or expired")
        target = args["candidate_revision"]
        if current != args["base_revision"]:
            if op == "adopt" and current == target:
                return {"revision": target, "status": "adopted"}
            _error("conflict", "The active application revision changed")
        candidate = validate_spec(json.loads(row["spec"]))
        if revision(candidate) != target:
            _error("conflict", "The reviewed descriptor no longer matches its revision")
        if op == "review":
            return {**args, "status": "reviewed", "spec": candidate, "tests": json.loads(row["tests"])}
        if active is not None:
            _error("app_running", "Stop the application before adopting a changed schema")
        if not path.exists() and sum(1 for p in self.root.glob("*.sqlite") if SHA.fullmatch(p.stem)) >= MAX_PROJECTS:
            _error("limit", "Installed application capacity reached")
        with _database(path) as data:
            installed = migrate(data, candidate, current)
        _log(db, project, "adopted", installed)
        return {"revision": installed, "status": "adopted"}

    def _stop(self, db, row):
        fd = _pidfd(row)
        if fd is not None:
            try:
                _terminate(fd)
            finally:
                os.close(fd)
        process = self.children.pop(row["generation"], None)
        if process is not None:
            process.wait(timeout=2)
        db.execute("DELETE FROM sessions WHERE project=? AND generation=?", (row["project"], row["generation"]))
        _log(db, row["project"], "stopped", row["revision"])

    def _start(self, db, project, path, rev, spec, previous):
        if sys.platform != "linux" or os.geteuid() == 0 or not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            _error("app_unavailable", "Managed previews require a non-root Linux broker with pidfd support")
        if db.execute("SELECT count(*) FROM sessions").fetchone()[0] >= MAX_LIVE:
            _error("limit", "Managed application process capacity reached")
        generation = secrets.token_hex(16)
        token = secrets.token_urlsafe(32)
        passwords = {role: secrets.token_urlsafe(32) for role in ("editor", "reader")}
        expires = int(time.time()) + self.ttl_seconds
        with closing(socket.socket()) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(16)
            port = listener.getsockname()[1]
            # The child cannot serve until its pidfd identity and lease are durably registered.
            reader, writer = os.pipe()
            with os.fdopen(reader, "rb") as inp, os.fdopen(writer, "wb", buffering=0) as out:
                command = [sys.executable, "-I", "-S", "-B", str(SERVER), "--listen-fd", str(listener.fileno()),
                           "--config-fd", str(inp.fileno())]
                process = subprocess.Popen(command, env={"LANG": "C.UTF-8", "TZ": "UTC"}, cwd=self.root,
                                           pass_fds=(listener.fileno(), inp.fileno()), stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                           umask=0o077)
                inp.close()  # Only the child owns a read end. Failed startup must unblock config publication.
                self.children[generation] = process
                try:
                    identity = _identity(process.pid)
                    db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                               (project, generation, rev, self.owner, process.pid, identity, expires, port, token, json.dumps(passwords)))
                    payload = json.dumps({"project": project, "db_path": str(path), "preview_token": token,
                                          "passwords": passwords, "spec": spec, "ttl_seconds": self.ttl_seconds},
                                         ensure_ascii=False, separators=(",", ":")).encode()
                    with out:
                        view = memoryview(payload)
                        while view:
                            view = view[out.write(view):]
                    self._ready(process, port, token)
                    # Unpublish the old session only once the new server answers its private health check.
                    db.execute("BEGIN IMMEDIATE")
                    try:
                        db.execute("UPDATE sessions SET active=0 WHERE project=?", (project,))
                        db.execute("UPDATE sessions SET active=1 WHERE project=? AND generation=?", (project, generation))
                        db.execute("COMMIT")
                    except BaseException:
                        db.execute("ROLLBACK")
                        raise
                except BaseException:
                    process.kill()
                    process.wait(timeout=2)
                    self.children.pop(generation, None)
                    db.execute("DELETE FROM sessions WHERE project=? AND generation=?", (project, generation))
                    raise
        if previous is not None:
            self._stop(db, previous)
        _log(db, project, "started" if previous is None else "restarted", rev)
        return {"revision": rev, "instance_id": generation, "status": "running", "url": f"http://127.0.0.1:{port}/{token}/"}

    @staticmethod
    def _healthy(port, token):
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=.25)) as client:
            try:
                client.request("GET", f"/{token}/health", headers={"Connection": "close"})
                reply = client.getresponse()
                return reply.status == 200 and json.loads(reply.read(512)) == {"status": "ready"}
            except (OSError, ValueError, http.client.HTTPException):
                return False

    @classmethod
    def _ready(cls, process, port, token):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and process.poll() is None:
            if cls._healthy(port, token):
                return
            time.sleep(.035)
        _error("app_unavailable", "Private application failed its startup health check")

    def close(self):
        if not self.root.exists():
            return
        with self._locked() as db:
            for row in db.execute("SELECT * FROM sessions WHERE owner=?", (self.owner,)).fetchall():
                self._stop(db, row)
