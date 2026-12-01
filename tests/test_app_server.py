"""Real loopback HTTP requests to the trusted application worker and disposable SQLite data."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import http.client
import json
from pathlib import Path
import resource
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
import time
import unittest

from execution.app_schema import migrate


SERVER = Path(__file__).resolve().parents[1] / "execution" / "app_server.py"
RECORD = {"name": "Synthesized example", "kind": "book"}
SPEC = {
    "title": "Library", "locale": "en", "resource": "items", "singular": "Item", "plural": "Items",
    "fields": [{"key": "name", "label": "Name", "type": "text", "required": True},
               {"key": "kind", "label": "Kind", "type": "choice", "options": ["book", "journal"], "required": True}],
    "search": ["name"], "filters": ["kind"], "dashboard_group": "kind",
    "tests": [{"name": "Private fixture example", "record": RECORD, "valid": True},
              {"name": "Incomplete record", "record": {"kind": "book"}, "valid": False}],
}


class RunningWorker:
    def __init__(self, proc, port, config):
        self.proc = proc
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.prefix = "/" + config["preview_token"] + "/"
        self.passwords = config["passwords"]

    def request(self, method, route, *, data=None, raw=None, headers=None, prefix=None):
        hdrs = {"Origin": self.origin} if method in {"POST", "PATCH", "DELETE"} else {}
        body = raw
        if data is not None:
            body = json.dumps(data).encode("utf-8")
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        hdrs = {name: value for name, value in hdrs.items() if value is not None}
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)) as conn:
            conn.request(method, (self.prefix if prefix is None else prefix) + route, body, hdrs)
            response = conn.getresponse()
            content = response.read()
            if response.getheader("Content-Type") == "application/json":
                content = json.loads(content)
            return response.status, content, response.headers

    def ready(self):
        deadline = time.monotonic() + 7
        while self.proc.poll() is None and time.monotonic() < deadline:
            try:
                if self.request("GET", "health")[:2] == (200, {"status": "ready"}):
                    return
            except (OSError, http.client.HTTPException):
                time.sleep(0.03)
        raise AssertionError("Worker failed its readiness check")

    def login(self, role):
        status, body, headers = self.request("POST", "api/login", data={"role": role, "password": self.passwords[role]})
        if status != 200 or body.get("role") != role:
            raise AssertionError("Worker rejected the role credential")
        return {"Cookie": headers["Set-Cookie"].split(";", 1)[0], "X-CSRF-Token": body["csrf"]}, headers["Set-Cookie"]


@contextmanager
def worker(*, ttl=60, change_config=None, prepare_db=None):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "records.sqlite3"
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as conn:
            migrate(conn, SPEC, None)
        if prepare_db:
            prepare_db(path)
        config = {"project": "library", "db_path": str(path), "spec": SPEC, "preview_token": secrets.token_urlsafe(32),
                  "passwords": {role: secrets.token_urlsafe(32) for role in ("reader", "editor")}, "ttl_seconds": ttl}
        if change_config:
            change_config(config)
        with socket.socket() as listener, TemporaryFile(dir=directory) as descriptor:
            listener.bind(("127.0.0.1", 0))
            listener.listen(8)
            port = listener.getsockname()[1]
            descriptor.write(json.dumps(config).encode("utf-8"))
            descriptor.seek(0)
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", str(SERVER), "--listen-fd", str(listener.fileno()),
                 "--config-fd", str(descriptor.fileno())],
                cwd=directory, env={"LANG": "C.UTF-8"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, pass_fds=(listener.fileno(), descriptor.fileno()),
            )
        try:
            yield RunningWorker(proc, port, config)
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                stdout, stderr = proc.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            if stdout or stderr not in {b"", b"Managed application failed to start\n"}:
                raise AssertionError("Application worker emitted unexpected output")


class ApplicationHTTPTests(unittest.TestCase):
    def test_private_session_origin_csrf_and_roles(self):
        with worker() as app:
            app.ready()
            self.assertEqual(app.request("GET", "api/records")[0], 401)
            self.assertEqual(app.request("GET", "api/session")[:2], (200, {"role": None}))
            self.assertEqual(app.request("GET", "health", headers={"Host": "localhost"})[0], 403)
            self.assertEqual(app.request("POST", "api/login", data={}, headers={"Origin": "null"})[0], 403)
            self.assertEqual(app.request("POST", "api/login", data={"role": "editor", "password": "incorrect"})[0], 401)
            editor, cookie = app.login("editor")
            for attr in ("HttpOnly", "SameSite=Strict", "Path=" + app.prefix, "Max-Age="):
                self.assertIn(attr, cookie)
            reader, _ = app.login("reader")
            other = "/" + secrets.token_urlsafe(32) + "/"
            self.assertEqual(app.request("GET", "api/session", headers=editor, prefix=other)[0], 404)
            self.assertEqual(app.request("POST", "api/records", headers=reader, data=RECORD)[0], 403)
            self.assertEqual(app.request("POST", "api/records", headers={"Cookie": editor["Cookie"]}, data=RECORD)[0], 403)
            for hdr in ({"Origin": None}, {"Origin": "http://127.0.0.1:1"}, {"Sec-Fetch-Site": "cross-site"}):
                self.assertEqual(app.request("POST", "api/records", headers=editor | hdr, data=RECORD)[0], 403)
            self.assertEqual(app.request("GET", "api/records", headers=reader)[:2], (200, {"items": [], "total": 0}))
            self.assertEqual(app.request("POST", "api/logout", headers=editor, data={})[:2], (200, {"role": None}))
            self.assertEqual(app.request("GET", "api/records", headers=editor)[0], 401)
            self.assertEqual(app.request("GET", "api/session", headers=reader)[1]["role"], "reader")

    def test_concurrent_records_and_credentials_are_instance_scoped(self):
        with worker() as library, worker(change_config=lambda cfg: cfg.update(project="branch")) as branch:
            library.ready()
            branch.ready()
            editor, _ = library.login("editor")
            reader, _ = branch.login("reader")
            self.assertEqual(branch.request("POST", "api/login", data={"role": "editor", "password": library.passwords["editor"]})[0], 401)
            self.assertEqual(branch.request("GET", "api/records", headers=editor)[0], 401)
            self.assertEqual(branch.request("GET", "api/session", headers=reader, prefix=library.prefix)[0], 404)
            def create(index):
                status, row, _ = library.request("POST", "api/records", data={**RECORD, "name": "Item " + str(index)}, headers=editor)
                self.assertEqual(status, 201)
                return row["id"]
            with ThreadPoolExecutor(max_workers=4) as clients:
                ids = list(clients.map(create, range(8)))
            self.assertEqual(sorted(ids), list(range(1, 9)))
            self.assertEqual(library.request("GET", "api/dashboard", headers=editor)[1]["total"], 8)
            self.assertEqual(branch.request("GET", "api/dashboard", headers=reader)[1]["total"], 0)

    def test_bounded_login_attempts_preserve_existing_session(self):
        with worker() as app:
            app.ready()
            active, _ = app.login("reader")
            for _ in range(15):
                self.assertEqual(app.request("POST", "api/login", data={"role": "reader", "password": "incorrect"})[0], 401)
            self.assertEqual(app.request("POST", "api/login", data={"role": "reader", "password": app.passwords["reader"]})[:2],
                             (429, {"error": "login_rate_limited"}))
            self.assertEqual(app.request("GET", "api/session", headers=active)[1]["role"], "reader")

    def test_crud_search_filter_dashboard_and_public_assets(self):
        with worker() as app:
            app.ready()
            editor, _ = app.login("editor")
            reader, _ = app.login("reader")
            for asset in ("", "app.js", "app.css"):
                status, content, headers = app.request("GET", asset)
                self.assertEqual(status, 200)
                self.assertGreater(len(content), 100)
                self.assertNotIn(b"Private fixture example", content)
                self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertEqual(app.request("GET", "api/spec", headers=reader)[1], {k: v for k, v in SPEC.items() if k != "tests"})
            create, record, _ = app.request("POST", "api/records", data=RECORD, headers=editor)
            self.assertEqual((create, record), (201, {"id": 1, **RECORD}))
            self.assertEqual(app.request("GET", "api/records/1", headers=reader)[1], record)
            self.assertEqual(app.request("GET", "api/records?search=example&filter.kind=book&limit=2", headers=reader)[1],
                             {"items": [record], "total": 1})
            self.assertEqual(app.request("GET", "api/records?filter.kind=journal", headers=reader)[1]["total"], 0)
            changed = {**record, "kind": "journal"}
            self.assertEqual(app.request("PATCH", "api/records/1", headers=editor, data={"kind": "journal"})[1], changed)
            self.assertEqual(app.request("GET", "api/dashboard", headers=reader)[1],
                             {"total": 1, "groups": [{"value": "book", "count": 0}, {"value": "journal", "count": 1}]})
            self.assertEqual(app.request("DELETE", "api/records/1", headers=editor)[:2], (200, changed))
            self.assertEqual(app.request("GET", "api/records/1", headers=reader)[0], 404)
            self.assertEqual(app.request("GET", "api/dashboard", headers=reader)[1]["total"], 0)

    def test_malformed_and_oversized_input_leave_store_empty(self):
        with worker() as app:
            app.ready()
            editor, _ = app.login("editor")
            for raw in (b"[]", b"{", b'{"name":"a","name":"b"}', b'{"value":1e999}', b'{"name":"\\udfff"}'):
                self.assertEqual(app.request("POST", "api/records", raw=raw, headers=editor)[0], 400)
            self.assertEqual(app.request("POST", "api/records", raw=b" " * 32769, headers=editor)[0], 413)
            self.assertEqual(app.request("POST", "api/records", data=RECORD, headers=editor | {"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(app.request("POST", "api/records", data={"kind": "book"}, headers=editor)[:2],
                             (422, {"error": "invalid_record"}))
            for query, status in (("offset=-1", 400), ("limit=0", 422), ("fields=name", 400), ("filter.unknown=x", 422),
                                  ("search=%xx", 400), ("search=a&search=b", 400)):
                self.assertEqual(app.request("GET", "api/records?" + query, headers=editor)[0], status)
            self.assertEqual(app.request("GET", "api/records", headers=editor)[1], {"items": [], "total": 0})

    def test_closed_on_mismatch_and_non_private_state(self):
        with worker(change_config=lambda config: config.update(spec={**SPEC, "title": "Stale revision"})) as app:
            self.assertNotEqual(app.proc.wait(timeout=5), 0)
        with worker(prepare_db=lambda db: db.chmod(0o644)) as app:
            self.assertNotEqual(app.proc.wait(timeout=5), 0)
        with worker(prepare_db=lambda db: Path(str(db) + "-journal").symlink_to(db)) as app:
            self.assertNotEqual(app.proc.wait(timeout=5), 0)

    def test_kernel_limits_and_expiry_during_open_connection(self):
        with worker(ttl=2) as app:
            app.ready()
            proc_status = Path(f"/proc/{app.proc.pid}/status").read_text()
            self.assertRegex(proc_status, r"(?m)^NoNewPrivs:\s+1$")
            for limit, upper in ((resource.RLIMIT_CPU, 60), (resource.RLIMIT_AS, 256 << 20), (resource.RLIMIT_FSIZE, 64 << 20),
                                 (resource.RLIMIT_NOFILE, 48), (resource.RLIMIT_CORE, 0)):
                hard = resource.prlimit(app.proc.pid, limit)[1]
                self.assertGreaterEqual(hard, 0)
                self.assertLessEqual(hard, upper)
            with socket.create_connection(("127.0.0.1", app.port), timeout=3):
                self.assertEqual(app.proc.wait(timeout=4), -signal.SIGALRM)
