"""Private credential material. SQLite only stores opaque random references."""

import base64
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import quote
import uuid

_REF = re.compile(r"[0-9a-f]{32}")
_TOKEN = re.compile(r"[!-~]{1,4096}")
_SENSITIVE = re.compile(r"^(?:authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret|credential)$", re.I)


class Vault:
    def __init__(self, root):
        self.root = Path(root)

    def _directory(self, *, create=False):
        if create:
            self.root.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            os.close(fd)
            raise PermissionError("Integration credential directory must be owner-only")
        return fd

    def put(self, secret):
        if not isinstance(secret, str) or _TOKEN.fullmatch(secret) is None:
            raise ValueError("Use a single-line credential of up to 4096 printable ASCII characters")
        ref = uuid.uuid4().hex
        fd = self._directory(create=True)
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            file = os.open(ref, flags, 0o600, dir_fd=fd)
            try:
                with os.fdopen(file, "wb") as stream:
                    stream.write(secret.encode("ascii"))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.fsync(fd)
            except BaseException:
                os.unlink(ref, dir_fd=fd)
                raise
        finally:
            os.close(fd)
        return ref

    def get(self, ref):
        if not _REF.fullmatch(ref):
            raise PermissionError("Invalid integration credential reference")
        fd = self._directory()
        try:
            file = os.open(ref, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
            with os.fdopen(file, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                    raise PermissionError("Integration credential file must be owner-only")
                secret = stream.read(4097).decode("ascii")
                if _TOKEN.fullmatch(secret) is None:
                    raise ValueError("Integration credential file is invalid")
                return secret
        finally:
            os.close(fd)

    def remove(self, ref):
        if not ref or not _REF.fullmatch(ref):
            return
        try:
            fd = self._directory()
            try:
                os.unlink(ref, dir_fd=fd)
                os.fsync(fd)
            finally:
                os.close(fd)
        except FileNotFoundError:
            pass


def variants(secret):
    if not secret:
        return ()
    raw = secret.encode("ascii")
    # Very short test credentials should redact exact values, not whole paragraphs.
    values = (secret, quote(secret, safe=""), json.dumps(secret)[1:-1]) if len(secret) >= 4 else (secret,)
    if len(secret) >= 8:
        values += (base64.b64encode(raw).decode("ascii"), base64.urlsafe_b64encode(raw).decode("ascii"))
    return tuple(sorted(set(values), key=len, reverse=True))


def redact(data, values):
    if isinstance(data, str):
        for value in values:
            if len(value) >= 4 or data == value:
                data = data.replace(value, "[redacted]")
        return data
    if isinstance(data, list):
        return [redact(item, values) for item in data]
    if isinstance(data, dict):
        return {redact(name, values): "[redacted]" if _SENSITIVE.fullmatch(name) else redact(item, values)
                for name, item in data.items()}
    return data
