"""Read literal single-line KEY=value settings and initialize private role keys."""

import fcntl
import os
from pathlib import Path
import secrets
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN")


def load_env(path=ROOT / ".env"):
    if path.is_file():
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                name, value = line.split("=", 1)
                os.environ.setdefault(name, value)


def initialize(root=ROOT):
    path = root / ".env"
    lock = os.open(
        root / ".env.setup-lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600
    )
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("Use a regular .env file in the release directory")
        exists = path.exists()
        original = (path if exists else root / ".env.example").read_text()
        lines = original.splitlines()
        seen = set()
        for index, line in enumerate(lines):
            name, separator, value = line.partition("=")
            if separator and name in ROLES:
                if name in seen:
                    raise ValueError(
                        f"Duplicate entry for {name} in the local configuration"
                    )
                seen.add(name)
                if not value.strip():
                    lines[index] = name + "=" + secrets.token_urlsafe(32)
        for role in ROLES:
            if role not in seen:
                lines.append(role + "=" + secrets.token_urlsafe(32))
        content = "\n".join(lines) + "\n"
        if exists and original == content:
            path.chmod(0o600)
            return
        with tempfile.NamedTemporaryFile(
            mode="w", prefix=".env.setup-", dir=root, delete=False
        ) as temp:
            staged = Path(temp.name)
            try:
                temp.write(content)
                temp.flush()
                os.fsync(temp.fileno())
                os.replace(staged, path)
            finally:
                staged.unlink(missing_ok=True)
    finally:
        os.close(lock)


if __name__ == "__main__":
    initialize()
