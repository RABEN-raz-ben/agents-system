"""Short-lived loopback previews and downloads served outside Relay's origin."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import PurePosixPath
import re
import secrets
import stat
from threading import BoundedSemaphore, Lock, Thread
import time
import unicodedata
from urllib.parse import quote, unquote, urlsplit
from zipfile import ZIP_STORED, ZipFile, ZipInfo


MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_FILES = 256
MAX_FILE_BYTES = 256 * 1024
MAX_SCREENSHOT_BYTES = 2 * 1024 * 1024
MAX_PUBLICATIONS = 12
PREVIEW_SECONDS = 15 * 60
_ALLOWED_HIDDEN = {".dockerignore", ".editorconfig", ".env.example", ".flake8", ".gitattributes", ".github",
                   ".gitignore", ".prettierignore", ".prettierrc", ".prettierrc.json", ".stylelintrc", ".stylelintrc.json"}
_CREDENTIAL_NAMES = {"secrets", "tokens", "id_rsa", "id_ed25519"}
_PRIVATE_SUFFIXES = (".pem", ".key", ".pfx", ".sqlite", ".sqlite3")
_PREVIEW_TYPES = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".ico": "image/x-icon", ".avif": "image/avif",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
}
_COMMON_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), display-capture=()",
}
_DOWNLOAD_CSP = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; sandbox"


def _safe_path(value):
    return (isinstance(value, str) and 0 < len(value.encode("utf-8")) <= 512
            and "\\" not in value and ":" not in value
            and all(part and part not in {".", ".."}
                    and (not part.startswith(".") or part in _ALLOWED_HIDDEN)
                    and part.casefold() not in _CREDENTIAL_NAMES and not part.casefold().endswith(_PRIVATE_SUFFIXES)
                    for part in value.split("/"))
            and not any(unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in value))


def _snapshot_files(snapshot):
    if type(snapshot) is not dict or not 1 <= len(snapshot) <= MAX_SNAPSHOT_FILES:
        raise ValueError("Project delivery requires a bounded, nonempty source snapshot")
    total = 0
    for name, data in snapshot.items():
        if not _safe_path(name) or type(data) is not bytes or len(data) > MAX_FILE_BYTES:
            raise ValueError("Project snapshot has an unsafe path or oversized file")
        total += len(data)
    if total > MAX_SNAPSHOT_BYTES:
        raise ValueError("Project source exceeds the delivery size limit")
    return snapshot.copy()


def _zip(files):
    buffer = BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_STORED, allowZip64=False) as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, data)
    return buffer.getvalue()


@dataclass(frozen=True)
class _Publication:
    project: str
    id: str
    expires: float
    payload: bytes
    preview: dict[str, bytes]
    entry: str | None
    screenshot: bool = False


class _Listener(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, service):
        self.service = service
        self.slots = BoundedSemaphore(8)
        super().__init__(("127.0.0.1", 0), _Request)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class _Request(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass  # URLs carry bearer tokens. Keep them out of logs.

    def do_GET(self):
        self._serve()

    def do_HEAD(self):
        self._serve(head=True)

    def _serve(self, head=False):
        status, payload, headers = self.server.service.response(self.headers, self.path)
        self.send_response_only(status)
        for name, value in {**_COMMON_HEADERS, **headers}.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        if not head:
            self.wfile.write(payload)


class DeliveryService:
    """The trusted host broker owns ephemeral links and bounded source receipts."""

    def __init__(self):
        self._lock = Lock()
        self._publications: dict[str, _Publication] = {}
        self._listener = None
        self._thread = None
        self._closed = False

    def _purge(self, current):
        expired = [token for token, item in self._publications.items() if item.expires <= current]
        for token in expired:
            del self._publications[token]

    def _register(self, *publications):
        with self._lock:
            if self._closed:
                raise RuntimeError("Project delivery listener is closed")
            self._purge(time.monotonic())
            if len(self._publications) + len(publications) > MAX_PUBLICATIONS:
                raise RuntimeError("Project delivery link limit reached")
            if self._listener is None:
                self._listener = _Listener(self)
                self._thread = Thread(target=self._listener.serve_forever, daemon=True, name="relay-preview")
                self._thread.start()
            tokens = tuple(secrets.token_urlsafe(32) for _ in publications)
            self._publications.update(zip(tokens, publications, strict=True))
            return f"http://127.0.0.1:{self._listener.server_port}", tokens

    @staticmethod
    def _receipt(publication):
        return {"artifact_id": publication.id, "bytes": len(publication.payload),
                "sha256": sha256(publication.payload).hexdigest(), "expires_seconds": PREVIEW_SECONDS}

    def publish(self, project, snapshot, entry="index.html", *, screenshot=None):
        files = _snapshot_files(snapshot)
        if entry is not None and (not _safe_path(entry) or PurePosixPath(entry).suffix.lower() not in {".html", ".htm"}):
            raise ValueError("Preview entry must name a relative HTML document")
        # If the build entry is in dist/, limit the visible preview tree to that directory.
        prefix = entry.rpartition("/")[0] if entry else ""
        directory = prefix + "/" if prefix else ""
        preview = {}
        if entry in files:
            for name, data in files.items():
                if (name.startswith(directory) and not any(part.startswith(".") for part in name.split("/"))
                        and PurePosixPath(name).suffix.lower() in _PREVIEW_TYPES):
                    preview[name] = data
        expires = time.monotonic() + PREVIEW_SECONDS
        image = self._image(project, screenshot, expires) if screenshot is not None else None
        publication = _Publication(project, secrets.token_hex(16), expires,
                                   _zip(files), preview, entry if entry in preview else None)
        origin, tokens = self._register(publication, image) if image else self._register(publication)
        token = tokens[0]
        result = {**self._receipt(publication), "files": len(files),
                  "download_url": f"{origin}/d/{token}/project.zip",
                  "preview_url": f"{origin}/p/{token}/" if publication.entry else None}
        if image:
            result["screenshot"] = self._image_receipt(origin, tokens[1], image)
        return result

    @staticmethod
    def _image(project, png, expires):
        if type(png) is not bytes or not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > MAX_SCREENSHOT_BYTES:
            raise ValueError("Browser screenshot is missing or exceeds the delivery limit")
        return _Publication(project, secrets.token_hex(16), expires, png, {}, None, screenshot=True)

    def _image_receipt(self, origin, token, publication):
        return {**self._receipt(publication), "screenshot_url": f"{origin}/s/{token}/preview.png"}

    def publish_screenshot(self, project, png):
        publication = self._image(project, png, time.monotonic() + PREVIEW_SECONDS)
        origin, (token,) = self._register(publication)
        return self._image_receipt(origin, token, publication)

    def close(self):
        with self._lock:
            self._closed = True
            self._publications.clear()
            listener, thread = self._listener, self._thread
            self._listener = self._thread = None
        if listener is not None:
            listener.shutdown()
            listener.server_close()
            thread.join(timeout=2)

    def response(self, headers, target):
        missing = (404, b"Delivery unavailable\n", {"Content-Type": "text/plain; charset=utf-8",
                                                 "Content-Security-Policy": _DOWNLOAD_CSP})
        with self._lock:
            if self._listener is None or headers.get_all("Host") != [f"127.0.0.1:{self._listener.server_port}"]:
                return missing
            origin = f"http://127.0.0.1:{self._listener.server_port}"
            if headers.get("Transfer-Encoding") or headers.get("Content-Length", "0") != "0":
                return missing
            if len(target) > 2048:
                return missing
            try:
                parsed = urlsplit(target)
                if parsed.scheme or parsed.netloc or parsed.fragment:
                    return missing
                path = unquote(parsed.path, errors="strict")
            except (UnicodeError, ValueError):
                return missing
            match = re.fullmatch(r"/(p|d|s)/([A-Za-z0-9_-]{43})/(.*)", path)
            if match is None:
                return missing
            kind, token, name = match.groups()
            self._purge(time.monotonic())
            item = self._publications.get(token)
            if item is None:
                return missing
        if kind == "d" and not item.screenshot and name == "project.zip":
            return 200, item.payload, {"Content-Type": "application/zip", "Content-Security-Policy": _DOWNLOAD_CSP,
                                      "Content-Disposition": "attachment; filename=relay-project.zip"}
        if kind == "s" and item.screenshot and name == "preview.png":
            return 200, item.payload, {"Content-Type": "image/png", "Content-Security-Policy": _DOWNLOAD_CSP,
                                      "Content-Disposition": "attachment; filename=relay-preview.png"}
        if kind != "p" or item.entry is None:
            return missing
        allowed = f"{origin}/p/{token}/content/"
        if name == "":
            entry = escape(quote(item.entry, safe="/"), quote=True)
            outer = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                     '<meta name="viewport" content="width=device-width, initial-scale=1">'
                     '<title>Relay local preview</title><style>body{margin:0}iframe{display:block;'
                     'width:100%;height:100dvh;border:0}</style>'
                     f'<iframe title="Generated project preview" sandbox="allow-scripts" src="content/{entry}">'
                     '</iframe></html>').encode()
            return 200, outer, {"Content-Type": "text/html; charset=utf-8",
                                "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline'; "
                                    f"frame-src {allowed}; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")}
        if not name.startswith("content/"):
            return missing
        asset = name[len("content/"):]
        payload = item.preview.get(asset)
        if payload is None:
            return missing
        kind = _PREVIEW_TYPES[PurePosixPath(asset).suffix.lower()]
        if kind.startswith("text/html") and headers.get("Sec-Fetch-Dest") != "iframe":
            return missing
        # The outer iframe owns top-level navigation. This policy independently restricts
        # generated assets and keeps access to this origin opaque even inside that frame.
        headers = {"Content-Type": kind, "Cross-Origin-Resource-Policy": "cross-origin",
                   "Content-Security-Policy": ("default-src 'none'; sandbox allow-scripts; "
                       f"script-src 'unsafe-inline' {allowed}; style-src 'unsafe-inline' {allowed}; "
                       f"img-src {allowed} data:; font-src {allowed}; frame-ancestors {origin}; "
                       "base-uri 'none'; form-action 'none'; connect-src 'none'")}
        if not kind.startswith("text/html"):
            # ES modules and fonts in the opaque frame use its serialized null origin.
            headers["Access-Control-Allow-Origin"] = "null"
        return 200, payload, headers
