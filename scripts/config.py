"""Bootstrap helpers. Dotenv values are literal, single-line KEY=value pairs."""
import os
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN")


def load_env(path=ROOT / ".env"):
    if path.is_file():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                name, value = line.split("=", 1)
                os.environ.setdefault(name, value)


def initialize():
    path = ROOT / ".env"
    if path.exists():
        return
    content = (ROOT / ".env.example").read_text()
    for role in ROLES:
        content = content.replace(f"\n{role}=\n", f"\n{role}={secrets.token_urlsafe(32)}\n")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
        output.write(content)


if __name__ == "__main__":
    initialize()
