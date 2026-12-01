"""Loopback-only HTTP service for a single validated, installed application descriptor."""

import argparse
from collections import deque
from contextlib import closing, contextmanager
import ctypes
from hashlib import pbkdf2_hmac, sha256
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import resource
import secrets
import signal
import socket
from socketserver import ThreadingMixIn
import sqlite3
import stat
import sys
import threading
import time
from urllib.parse import parse_qsl


def _sibling(name):
    # Portable releases contain these reviewed modules beside this file. Keep project paths
    # and the current working directory out of sys.path, including during child startup.
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if __package__:
    from . import app_schema, app_ui
else:
    app_schema, app_ui = _sibling("app_schema"), _sibling("app_ui")


TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
MAX_BODY = 32 * 1024
SESSION_SECONDS = 1800
PUBLIC_SPEC = ("title", "locale", "resource", "singular", "plural", "fields", "search", "filters", "dashboard_group")
SECURITY_HEADERS = {
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
}


class Rejection(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate property")
        result[key] = value
    return result


def _invalid_number(_):
    raise ValueError("Invalid number")


def _finite_float(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("Invalid number")
    return number


def _json(raw):
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_number,
                       parse_float=_finite_float)
    # JSON unicode escapes must also produce valid Unicode scalar values.
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


class Sessions:
    def __init__(self, passwords):
        self.salt = secrets.token_bytes(32)
        self.hashes = {role: self._derive(password) for role, password in passwords.items()}
        self.entries = {}
        self.attempts = deque()
        self.lock = threading.Lock()

    def _derive(self, password):
        return pbkdf2_hmac("sha256", password.encode("ascii"), self.salt, 600_000)

    def lookup(self, session_id):
        with self.lock:
            found = self.entries.get(session_id)
            if found and found[2] > time.monotonic():
                return found
            self.entries.pop(session_id, None)
            return None

    def login(self, role, password, previous):
        now = time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 16:
                raise Rejection(429, "login_rate_limited")
            self.attempts.append(now)
        if (not isinstance(role, str) or role not in self.hashes or not isinstance(password, str)
                or not TOKEN.fullmatch(password) or not hmac.compare_digest(self._derive(password), self.hashes[role])):
            raise Rejection(401, "invalid_credentials")
        session_id, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.lock:
            self.entries = {key: entry for key, entry in self.entries.items() if entry[2] > now}
            self.entries.pop(previous, None)
            if len(self.entries) >= 64:
                raise Rejection(429, "session_limit")
            self.entries[session_id] = (role, csrf, now + SESSION_SECONDS)
        return session_id, csrf

    def logout(self, session_id):
        with self.lock:
            self.entries.pop(session_id, None)


class Application:
    def __init__(self, config):
        required = {"project", "db_path", "spec", "preview_token", "passwords", "ttl_seconds"}
        if set(config) != required or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", config["project"]):
            raise ValueError("Invalid application configuration")
        ttl = config["ttl_seconds"]
        if type(ttl) is not int or not 1 <= ttl <= 3600:
            raise ValueError("Invalid application lifetime")
        self.ttl = ttl
        self.token = config["preview_token"]
        passwords = config["passwords"]
        if (set(passwords) != {"editor", "reader"} or not all(isinstance(secret, str) and TOKEN.fullmatch(secret)
                for secret in [self.token, *passwords.values()]) or len({self.token, *passwords.values()}) != 3):
            raise ValueError("Invalid project credentials")
        self.sessions = Sessions(passwords)
        self.cookie = "relay_session_" + sha256(self.token.encode()).hexdigest()[:16]
        self.path = Path(config["db_path"])
        if self.path != self.path.resolve(strict=True) or not self.path.is_absolute():
            raise ValueError("Invalid private database path")
        parent = self.path.parent.stat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("Database and application state directory must be private")
        files = [self.path, *(Path(str(self.path) + suffix) for suffix in ("-wal", "-shm", "-journal"))]
        for path in files:
            if path != self.path and not os.path.lexists(path):
                continue
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or info.st_mode & 0o077):
                raise ValueError("Database files must be private and free of links")
        self.spec = app_schema.validate_spec(config["spec"])
        with self.store(write=False) as store:
            if app_schema.revision(store.spec()) != app_schema.revision(self.spec):
                raise ValueError("Installed application revision changed")
        self.public = {key: self.spec[key] for key in PUBLIC_SPEC}
        self.assets = {
            "": ("text/html; charset=utf-8", app_ui.render(self.public).encode("utf-8")),
            "app.js": ("text/javascript; charset=utf-8", app_ui.JS.encode("utf-8")),
            "app.css": ("text/css; charset=utf-8", app_ui.CSS.encode("utf-8")),
        }

    @contextmanager
    def store(self, *, write):
        uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            if write:
                conn.execute("PRAGMA secure_delete=ON")
            yield app_schema.AppStore(conn)


class Listener(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, listener, app):
        address = listener.getsockname()
        if (listener.family != socket.AF_INET or listener.type != socket.SOCK_STREAM
                or not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
                or address[0] != "127.0.0.1" or not 0 < address[1] <= 65535):
            raise ValueError("Expected a listening IPv4 loopback socket")
        self.app = app
        self.authority = f"127.0.0.1:{address[1]}"
        self.slots = threading.BoundedSemaphore(6)
        super().__init__(address, Request, bind_and_activate=False)
        self.socket.close()
        self.socket = listener

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(3)
        return conn, address

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # Request paths, session material, and record values are private.


class Request(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *_):
        pass

    def reply(self, status, payload, *, content_type="application/json", cookie=None):
        body = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.send_response_only(status)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def send_error(self, code, message=None, explain=None):
        self.reply(code, {"error": "invalid_request"})

    def body(self, *, optional=False):
        sizes = self.headers.get_all("Content-Length", [])
        if optional and not sizes:
            return {}
        if len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,8}", sizes[0]):
            raise Rejection(400, "invalid_content_length")
        length = int(sizes[0])
        if length > MAX_BODY:
            raise Rejection(413, "body_limit")
        if optional and length == 0:
            return {}
        types = self.headers.get_all("Content-Type", [])
        if len(types) != 1 or types[0].partition(";")[0].strip().lower() != "application/json":
            raise Rejection(415, "expected_json")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise Rejection(400, "invalid_body")
        try:
            value = _json(raw)
        except (ValueError, RecursionError):
            raise Rejection(400, "invalid_json") from None
        if not isinstance(value, dict):
            raise Rejection(400, "expected_object")
        return value

    def session_id(self):
        values = self.headers.get_all("Cookie", [])
        if not values:
            return None
        if len(values) != 1 or len(values[0]) > 2048:
            raise Rejection(400, "invalid_cookie")
        entries = [part.strip().partition("=") for part in values[0].split(";")]
        found = [value for name, sep, value in entries if sep and name == self.server.app.cookie]
        if len(found) > 1:
            raise Rejection(400, "invalid_cookie")
        return found[0] if found and TOKEN.fullmatch(found[0]) else None

    def session_cookie(self, value, age):
        app = self.server.app
        return f"{app.cookie}={value}; Path=/{app.token}/; Max-Age={age}; HttpOnly; SameSite=Strict"

    def route(self):
        app = self.server.app
        if len(self.headers) > 40 or sum(len(k) + len(v) for k, v in self.headers.items()) > 8192:
            raise Rejection(431, "header_limit")
        if self.headers.get_all("Host") != [self.server.authority]:
            raise Rejection(403, "invalid_host")
        if self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Expect"):
            raise Rejection(400, "unsupported_transfer")
        if len(self.path) > 2048:
            raise Rejection(414, "path_limit")
        target, _, query = self.path.partition("?")
        parts = target.split("/", 2)
        if (len(parts) != 3 or parts[0] or not TOKEN.fullmatch(parts[1])
                or not hmac.compare_digest(parts[1], app.token)):
            raise Rejection(404, "not_found")
        path = parts[2]
        changing = self.command in {"POST", "PATCH", "DELETE"}
        origin = self.headers.get_all("Origin", [])
        if (changing or origin) and origin != ["http://" + self.server.authority]:
            raise Rejection(403, "invalid_origin")
        if changing and self.headers.get_all("Sec-Fetch-Site", ["same-origin"]) != ["same-origin"]:
            raise Rejection(403, "invalid_origin")
        if query and (path != "api/records" or changing):
            raise Rejection(400, "invalid_query")
        if self.command in {"GET", "HEAD"} and path in app.assets:
            content_type, body = app.assets[path]
            return self.reply(200, body, content_type=content_type)
        if self.command == "GET" and path == "health":
            return self.reply(200, {"status": "ready"})
        sid = self.session_id()
        session = app.sessions.lookup(sid)
        if self.command == "GET" and path == "api/session":
            return self.reply(200, {"role": session[0], "csrf": session[1]} if session else {"role": None})
        if self.command == "POST" and path == "api/login":
            data = self.body()
            if set(data) != {"role", "password"}:
                raise Rejection(400, "invalid_login")
            new_id, csrf = app.sessions.login(data["role"], data["password"], sid)
            return self.reply(200, {"role": data["role"], "csrf": csrf}, cookie=self.session_cookie(new_id, SESSION_SECONDS))
        if not session:
            raise Rejection(401, "login_required")
        if changing and self.headers.get_all("X-CSRF-Token") != [session[1]]:
            raise Rejection(403, "invalid_csrf")
        if self.command == "POST" and path == "api/logout":
            if self.body(optional=True):
                raise Rejection(400, "invalid_body")
            app.sessions.logout(sid)
            return self.reply(200, {"role": None}, cookie=self.session_cookie("", 0))
        if changing and session[0] != "editor":
            raise Rejection(403, "editor_required")
        if path == "api/spec" and self.command == "GET":
            return self.reply(200, app.public)
        with app.store(write=changing) as store:
            if path == "api/dashboard" and self.command == "GET":
                return self.reply(200, store.dashboard())
            if path == "api/records":
                if self.command == "GET":
                    return self.reply(200, store.list(**self.query_args(query)))
                if self.command == "POST":
                    return self.reply(201, store.create(self.body()))
            match = re.fullmatch(r"api/records/([1-9][0-9]{0,17})", path)
            if match:
                key = int(match[1])
                if self.command == "GET":
                    return self.reply(200, store.get(key))
                if self.command == "PATCH":
                    return self.reply(200, store.update(key, self.body()))
                if self.command == "DELETE":
                    if self.body(optional=True):
                        raise Rejection(400, "invalid_body")
                    return self.reply(200, store.delete(key))
        raise Rejection(404, "not_found")

    @staticmethod
    def query_args(query):
        try:
            if re.search(r"%(?![0-9A-Fa-f]{2})", query):
                raise ValueError("Invalid query encoding")
            params = _unique_object(parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                                               max_num_fields=16, encoding="utf-8", errors="strict"))
        except ValueError:
            raise Rejection(400, "invalid_query") from None
        args = {"filters": {}}
        for name, value in params.items():
            if name in {"limit", "offset"} and re.fullmatch(r"[0-9]{1,6}", value):
                args[name] = int(value)
            elif name == "search":
                args["search"] = value
            elif re.fullmatch(r"filter\.[a-z][a-z0-9_]{0,31}", name):
                args["filters"][name[7:]] = value
            else:
                raise Rejection(400, "invalid_query")
        return args

    def dispatch(self):
        try:
            self.route()
        except Rejection as error:
            self.reply(error.status, {"error": error.code})
        except app_schema.AppError as error:
            statuses = {"invalid_spec": 422, "invalid_record": 422, "not_found": 404, "conflict": 409,
                        "limit": 413, "not_installed": 503}
            self.reply(statuses.get(error.code, 400), {"error": error.code if error.code in statuses else "invalid_request"})
        except (sqlite3.Error, OSError):
            self.reply(503, {"error": "service_unavailable"})

    do_GET = do_HEAD = do_POST = do_PATCH = do_DELETE = dispatch


def restrict_child():
    if sys.platform != "linux" or os.geteuid() == 0:
        raise ValueError("Application service requires an unprivileged Linux account")
    os.umask(0o077)
    # glibc may reserve a large virtual arena for each request thread. Share
    # one arena so concurrent SQLite requests fit under the address-space cap.
    libc = ctypes.CDLL(None, use_errno=True)
    if hasattr(libc, "gnu_get_libc_version"):
        libc.mallopt(-8, 1)  # M_ARENA_MAX
    threading.stack_size(1 << 20)
    for which, ceiling in ((resource.RLIMIT_CPU, 60), (resource.RLIMIT_AS, 256 << 20),
                           (resource.RLIMIT_FSIZE, 64 << 20), (resource.RLIMIT_NOFILE, 48), (resource.RLIMIT_CORE, 0)):
        soft, hard = resource.getrlimit(which)
        limit = min([ceiling] + [bound for bound in (soft, hard) if bound != resource.RLIM_INFINITY])
        resource.setrlimit(which, (limit, limit))
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        raise ValueError("Application child requires Linux no-new-privileges")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen-fd", required=True, type=int)
    parser.add_argument("--config-fd", required=True, type=int)
    args = parser.parse_args()
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(10)
    restrict_child()
    with os.fdopen(args.config_fd, "rb") as source:
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError("Application configuration too large")
    app = Application(_json(raw))
    del raw
    signal.alarm(app.ttl)
    with Listener(socket.socket(fileno=args.listen_fd), app) as server:
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, RecursionError, sqlite3.Error):
        raise SystemExit("Managed application failed to start") from None
