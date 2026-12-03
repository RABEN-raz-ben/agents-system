"""One Mac-local browser enrollment. The operator key stays with Relay."""

from contextlib import closing
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time


ORIGIN = "http://127.0.0.1:8780"
PAIR_SECONDS = 120
SESSION_SECONDS = 12 * 60 * 60
_TOKEN = re.compile(r"Bearer mac\.([1-9][0-9]{0,10})\.([a-f0-9]{64})", re.ASCII)


def _connect(path, mode):
    path = Path(path)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise PermissionError("Mac login requires a private, owner-only regular file")
    return sqlite3.connect(f"{path.absolute().as_uri()}?mode={mode}", uri=True, timeout=0.5)


def begin_pairing(path):
    """The local launcher alone creates this file. Keep an existing pairing until redemption."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    code = secrets.token_urlsafe(32)
    digest = hashlib.sha256(code.encode("ascii")).digest()
    with closing(_connect(path, "rw")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS pairing (id INTEGER PRIMARY KEY CHECK(id=1), "
                   "pending BLOB, expires INTEGER, device BLOB, redeemed BLOB)")
        db.execute("INSERT INTO pairing(id,pending,expires) VALUES(1,?,?) ON CONFLICT(id) "
                   "DO UPDATE SET pending=excluded.pending, expires=excluded.expires",
                   (digest, int(time.time()) + PAIR_SECONDS))
    return code


def revoke(path):
    try:
        with closing(_connect(path, "rw")) as db, db:
            db.execute("DELETE FROM pairing")
    except FileNotFoundError:
        pass


def _device_secret(operator_key, device):
    return hmac.digest(operator_key.encode("ascii"), b"relay-mac-device-v1:" + device, "sha256")


def pairing_completed(path, code):
    with closing(_connect(path, "ro")) as db:
        return db.execute("SELECT 1 FROM pairing WHERE id=1 AND redeemed=?",
                          (hashlib.sha256(code.encode("ascii")).digest(),)).fetchone() is not None


def redeem(path, code, operator_key):
    if not re.fullmatch(rb"[A-Za-z0-9_-]{43}", code):
        return None
    digest = hashlib.sha256(code).digest()
    device = secrets.token_bytes(32)
    try:
        with closing(_connect(path, "rw")) as db, db:
            changed = db.execute("UPDATE pairing SET redeemed=pending, pending=NULL, expires=NULL, device=? "
                                 "WHERE id=1 AND pending=? AND expires>?",
                                 (device, digest, int(time.time()))).rowcount
    except (OSError, sqlite3.Error):
        return None
    return _device_secret(operator_key, device).hex() if changed else None


def valid_session(path, header, operator_key):
    match = _TOKEN.fullmatch(header)
    if not match:
        return False
    timestamp, signature = match.groups()
    age = int(time.time()) - int(timestamp)
    if not 0 <= age < SESSION_SECONDS:
        return False
    try:
        with closing(_connect(path, "ro")) as db:
            row = db.execute("SELECT device FROM pairing WHERE id=1").fetchone()
    except (OSError, sqlite3.Error):
        return False
    if not row or not isinstance(row[0], bytes) or len(row[0]) != 32:
        return False
    expected = hmac.digest(_device_secret(operator_key, row[0]),
                           ("relay-mac-login-v1:" + timestamp).encode("ascii"), "sha256")
    return hmac.compare_digest(signature, expected.hex())


def canonical_loopback_request(request):
    headers = request.headers
    return (request.scope["scheme"] == "http" and not request.scope.get("root_path")
            and request.client is not None and request.client.host == "127.0.0.1"
            and headers.getlist("host") == ["127.0.0.1:8780"]
            and not any(name in {"forwarded", "via", "x-real-ip"} or name.startswith("x-forwarded-")
                        for name in headers))


def local_request(request, *, pairing=False):
    headers = request.headers
    origins = headers.getlist("origin")
    return (canonical_loopback_request(request)
            and (origins == [ORIGIN] or (not origins and not pairing))
            and headers.getlist("sec-fetch-site") in ([], ["same-origin"]))
