"""Per-project CAS for reviewed development locks. No project source is imported or executed."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import ssl
import stat
import time
from urllib.parse import urlsplit

import httpx

from .dependencies import approved_wheel
from .protocol import ExecutionError, SHA, digest


MAX_WHEEL = 1024 * 1024
MAX_CACHE = 16 * MAX_WHEEL
MAX_OBJECTS = 64
MAX_APPROVALS = 64
MAX_MANIFEST = 8192
TRANSFER_SECONDS = 20
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
PACKAGE_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!]{0,63}")
FIELDS = {"name", "version", "filename", "url", "sha256", "size"}


def registry_transport(proxy):
    """Explicit broker HTTPS CONNECT transport. Neither the model nor a build chooses the proxy."""
    invalid = "Expected an HTTP(S) proxy host with optional port and no credentials or path"
    if not isinstance(proxy, str) or len(proxy) > 300 or not re.fullmatch(
        r"https?://(?:[A-Za-z0-9.-]+|\[[A-Fa-f0-9:]+\])(?::[0-9]{1,5})?", proxy
    ):
        raise ValueError(invalid)
    try:
        parts = urlsplit(proxy)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise ValueError(invalid) from None
    if not host or port == 0 or (":" not in host and (len(host) > 253 or not all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in host.split(".")
    ))):
        raise ValueError(invalid)
    # Use the host's CA store (including a managed CA bundle). A fresh TLS client
    # context requires hostname verification and does not inherit TLS key logging.
    verify = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    verify.load_default_certs(ssl.Purpose.SERVER_AUTH)
    endpoint = httpx.Proxy(proxy, ssl_context=verify if parts.scheme == "https" else None)
    return httpx.HTTPTransport(proxy=endpoint, verify=verify, trust_env=False, retries=0)


def _unsafe():
    return ExecutionError("cache_unsafe", "Development cache entries must be private, owned and unlinked")


def _reviewed(lock_id, packages):
    if not isinstance(lock_id, str) or not SHA.fullmatch(lock_id) or type(packages) is not list or len(packages) > 4:
        raise ExecutionError("invalid_dependency", "Expected a full lock digest and at most four reviewed wheels")
    rows = []
    seen = set()
    hashes = set()
    for row in packages:
        if type(row) is not dict or set(row) != FIELDS or not all(isinstance(row[k], str) for k in FIELDS - {"size"}):
            raise ExecutionError("invalid_dependency", "Invalid reviewed wheel fields")
        name, version = row["name"], row["version"]
        if len(name) > 100 or not PACKAGE_NAME.fullmatch(name) or name in seen or not VERSION.fullmatch(version):
            raise ExecutionError("invalid_dependency", "Expected distinct normalized package names and pinned versions")
        if type(row["size"]) is not int or not 1 <= row["size"] <= MAX_WHEEL:
            raise ExecutionError("limit", "Each approved wheel must fit the project wheel limit")
        url, sha = row["url"], row["sha256"]
        if len(url) > 720 or not SHA.fullmatch(sha) or sha in hashes:
            raise ExecutionError("invalid_dependency", "Expected a bounded registry URL and full wheel digest")
        # The broker approves this entire lock. Reuse the legacy URL policy independently of its storage.
        try:
            filename = approved_wheel(url, sha, digest((url + "\n" + sha).encode("ascii")))
        except (UnicodeError, ValueError):
            raise ExecutionError("destination_denied", "Invalid wheel registry URL") from None
        prefix = f"{name.replace('-', '_')}-{version}-"
        if row["filename"] != filename or not filename.startswith(prefix):
            raise ExecutionError("invalid_dependency", "Wheel identity does not match the reviewed package")
        rows.append(dict(row))
        seen.add(name)
        hashes.add(sha)
    rows.sort(key=lambda entry: entry["name"])
    manifest = json.dumps({"version": 1, "lock_id": lock_id, "packages": rows},
                          sort_keys=True, separators=(",", ":")).encode()
    return rows, manifest


def _regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1 and not info.st_mode & 0o077


@contextmanager
def _directory(path, *, create):
    # Walk trusted broker paths by descriptor. Reject symlinks even in an ancestor, and
    # keep using the opened directory if a path component is renamed during the operation.
    path = Path(os.path.abspath(path))
    fd = os.open("/", DIR)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, DIR, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
                child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise _unsafe()
        # Independent workers and restarted processes serialize by the directory inode.
        mode = fcntl.LOCK_EX if create else fcntl.LOCK_SH
        deadline = time.monotonic() + 25
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ExecutionError("limit", "Development cache is busy") from None
                time.sleep(.025)
        yield fd
    except FileNotFoundError:
        raise
    except OSError:
        raise _unsafe() from None
    finally:
        os.close(fd)


def _read(directory, name, maximum):
    fd = os.open(name, READ, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        before = os.fstat(fd)
        if not _regular(before) or before.st_size > maximum:
            raise _unsafe()
        data = source.read(maximum + 1)
        after = os.fstat(fd)
        if not _regular(after) or len(data) != before.st_size or before.st_ctime_ns != after.st_ctime_ns:
            raise _unsafe()
        return data


def _inventory(directory):
    size = blobs = approvals = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            if not _regular(info):
                raise _unsafe()
            if entry.name == ".pending":
                # A process died before its atomic publication. The new writer owns the flock.
                os.unlink(entry.name, dir_fd=directory)
            elif re.fullmatch(r"wheel-[0-9a-f]{64}", entry.name) and 0 < info.st_size <= MAX_WHEEL:
                size += info.st_size
                blobs += 1
            elif re.fullmatch(r"approval-[0-9a-f]{64}", entry.name) and info.st_size <= MAX_MANIFEST:
                approvals += 1
            else:
                raise _unsafe()
            if size > MAX_CACHE or blobs > MAX_OBJECTS or approvals > MAX_APPROVALS:
                raise ExecutionError("limit", "Development cache quota exceeded")
    return size, blobs, approvals


def _publish(directory, name, data):
    # All writers hold the exclusive flock and already checked existing immutable entries.
    fd = os.open(".pending", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.rename(".pending", name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(".pending", dir_fd=directory)
        except FileNotFoundError:
            pass


def _check_body(row, data):
    if len(data) != row["size"]:
        raise ExecutionError("size_mismatch", "Wheel length differs from the approved size")
    if digest(data) != row["sha256"]:
        raise ExecutionError("digest_mismatch", "Wheel bytes differ from the approved digest")
    return data


class DevelopmentCache:
    """The broker supplies a private project directory and authorizes acquire before calling it."""

    def __init__(self, root, *, transport=None, transport_factory=None):
        if transport is not None and transport_factory is not None:
            raise ValueError("Choose a transport or a per-download transport factory")
        self.root = Path(root)
        self.transport = transport
        self.transport_factory = transport_factory

    def _download(self, row, deadline):
        if time.monotonic() >= deadline:
            raise ExecutionError("limit", "Development lock transfer timed out")
        body = bytearray()
        # A fresh client per wheel prevents even a registry Set-Cookie from reaching another request.
        try:
            transport = self.transport_factory() if self.transport_factory is not None else self.transport
            with httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=4) as client:
                with client.stream("GET", row["url"], headers={"Accept-Encoding": "identity"}) as response:
                    if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                        raise ExecutionError("download_denied", "The approved registry returned an unsupported response")
                    length = response.headers.get("content-length")
                    if length is not None and length != str(row["size"]):
                        raise ExecutionError("size_mismatch", "Registry length differs from the approved size")
                    for chunk in response.iter_raw():
                        if time.monotonic() > deadline:
                            raise ExecutionError("limit", "Development lock transfer timed out")
                        if len(body) + len(chunk) > row["size"]:
                            raise ExecutionError("size_mismatch", "Registry transfer exceeds the approved size")
                        body.extend(chunk)
        except httpx.HTTPError:
            raise ExecutionError("download_failed", "The approved wheel download failed") from None
        if time.monotonic() > deadline:
            raise ExecutionError("limit", "Development lock transfer timed out")
        return _check_body(row, bytes(body))

    def acquire(self, lock_id, packages):
        rows, manifest = _reviewed(lock_id, packages)
        summary = {"lock_id": lock_id, "status": "approved", "packages": []}
        if not rows:
            return summary
        with _directory(self.root, create=True) as directory:
            size, blobs, approvals = _inventory(directory)
            manifest_key = "approval-" + lock_id
            try:
                prior = _read(directory, manifest_key, MAX_MANIFEST)
            except FileNotFoundError:
                prior = None
            if prior is not None and prior != manifest:
                raise ExecutionError("conflict", "This lock ID is already bound to different approval details")
            missing = {}
            for row in rows:
                try:
                    _check_body(row, _read(directory, "wheel-" + row["sha256"], MAX_WHEEL))
                except FileNotFoundError:
                    missing[row["sha256"]] = row
                summary["packages"].append({**{k: row[k] for k in ("filename", "size", "sha256")},
                                            "cached": row["sha256"] not in missing})
            if (size + sum(row["size"] for row in missing.values()) > MAX_CACHE or blobs + len(missing) > MAX_OBJECTS
                    or prior is None and approvals >= MAX_APPROVALS):
                raise ExecutionError("limit", "Development cache quota exceeded")
            deadline = time.monotonic() + TRANSFER_SECONDS
            fetched = {sha: self._download(row, deadline) for sha, row in missing.items()}
            for sha, data in fetched.items():
                _publish(directory, "wheel-" + sha, data)
            # Blobs alone convey no approval. Publish this exact manifest only after every blob is durable.
            if prior is None:
                _publish(directory, manifest_key, manifest)
        return summary

    def bundle(self, lock_id, packages):
        rows, manifest = _reviewed(lock_id, packages)
        if not rows:
            return {}
        try:
            with _directory(self.root, create=False) as directory:
                if _read(directory, "approval-" + lock_id, MAX_MANIFEST) != manifest:
                    raise ExecutionError("conflict", "Requested packages differ from the approved project lock")
                return {row["filename"]: _check_body(row, _read(directory, "wheel-" + row["sha256"], MAX_WHEEL))
                        for row in rows}
        except FileNotFoundError:
            raise ExecutionError("approval_required", "Project lock or approved wheel is missing from the cache") from None
