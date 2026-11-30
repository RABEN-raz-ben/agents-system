"""Read literal single-line KEY=value settings and initialize private role keys."""

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path
import re
import secrets
import stat
import tempfile

from security.credentials import Access

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN")


@contextmanager
def _regular(path, flags):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Configuration requires a regular file with a single link")
        yield fd
    finally:
        os.close(fd)


def _entries(lines):
    seen = set()
    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
            raise ValueError(f"Invalid configuration entry on line {index + 1}")
        if name in seen:
            raise ValueError(f"Duplicate configuration entry on line {index + 1}")
        seen.add(name)
        yield index, name, value


def _private_text(path):
    with _regular(path, os.O_RDONLY) as fd:
        if os.fstat(fd).st_mode & 0o077:
            raise ValueError("Run scripts/setup to restrict .env permissions")
        with open(fd, encoding="utf-8", closefd=False) as config:
            return config.read()


def read_env(path):
    return {name: value for _, name, value in _entries(_private_text(path).splitlines())}


def load_env(path=ROOT / ".env"):
    try:
        entries = read_env(path)
    except FileNotFoundError:
        return
    for name, value in entries.items():
        os.environ.setdefault(name, value)


def _publish(path, content):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix=".env.setup-", dir=path.parent, delete=False
    ) as temp:
        staged = Path(temp.name)
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def update_env(path: Path, updates: dict[str, str]):
    for name, value in updates.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) or any(
            ord(c) < 32 or ord(c) == 127 for c in value
        ):
            raise ValueError("Invalid configuration update")
    with _regular(path.with_name(path.name + ".setup-lock"), os.O_CREAT | os.O_RDWR) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        original = _private_text(path)
        lines = original.splitlines()
        indices = {name: i for i, name, _ in _entries(lines)}
        for name, value in updates.items():
            line = name + "=" + value
            if name in indices:
                lines[indices[name]] = line
            else:
                lines.append(line)
        content = "\n".join(lines) + "\n"
        if content != original:
            _publish(path, content)


def initialize(root=ROOT):
    path = root / ".env"
    with _regular(root / ".env.setup-lock", os.O_CREAT | os.O_RDWR) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with _regular(path, os.O_RDONLY) as fd:
                os.fchmod(fd, 0o600)
                with open(fd, encoding="utf-8", closefd=False) as config:
                    original = config.read()
            exists = True
        except FileNotFoundError:
            original = (root / ".env.example").read_text(encoding="utf-8")
            exists = False
        lines = original.splitlines()
        keys = {}
        for index, name, value in _entries(lines):
            if name in ROLES:
                keys[name] = value or secrets.token_urlsafe(32)
                if not value:
                    lines[index] = name + "=" + keys[name]
        for role in ROLES:
            if role not in keys:
                keys[role] = secrets.token_urlsafe(32)
                lines.append(role + "=" + keys[role])
        Access(keys)
        content = "\n".join(lines) + "\n"
        if exists and original == content:
            return
        _publish(path, content)


if __name__ == "__main__":
    initialize()
