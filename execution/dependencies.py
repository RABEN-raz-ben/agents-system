"""Owner-approved download of pinned wheels for offline sandbox installation."""

from pathlib import Path
from tempfile import NamedTemporaryFile
import os
import re
import time
from urllib.parse import urlsplit

import httpx

from .protocol import ExecutionError, SHA, digest

_WHEEL = re.compile(r"[A-Za-z0-9_.+-]{1,170}\.whl")
_LIMIT = 1024 * 1024
_HOST = "files.pythonhosted.org"
_PATH = re.compile(r"/packages/(?:[A-Za-z0-9_.+-]+/){1,10}([A-Za-z0-9_.+-]{1,170}\.whl)")


def approved_wheel(url, sha256, confirmation):
    if not isinstance(url, str) or len(url) > 720 or not isinstance(sha256, str) or not SHA.fullmatch(sha256):
        raise ExecutionError("invalid_dependency", "Approval requires a wheel URL and its SHA-256")
    parts = urlsplit(url)
    match = _PATH.fullmatch(parts.path)
    if (parts.scheme != "https" or parts.netloc != _HOST or not match or parts.query or parts.fragment
            or url != f"https://{_HOST}{parts.path}" or any(x in {".", ".."} for x in parts.path.split("/"))):
        raise ExecutionError("destination_denied", "Approved wheel downloads are limited to files.pythonhosted.org")
    if type(confirmation) is not str or confirmation != digest((url + "\n" + sha256).encode()):
        raise ExecutionError("approval_required", "Confirm the exact destination and wheel digest")
    return match.group(1)


class ApprovedDependencies:
    def __init__(self, project_root, *, transport=None):
        self.root = Path(project_root)
        self.transport = transport

    def wheels(self):
        if not self.root.exists():
            return {}
        result = {}
        for path in sorted(self.root.iterdir()):
            if not _WHEEL.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                raise ExecutionError("invalid_dependency", "Invalid owner dependency cache")
            if len(result) >= 4 or path.stat().st_size > _LIMIT:
                raise ExecutionError("limit", "The approved dependency cache exceeds its limit")
            result[path.name] = path.read_bytes()
        return result

    def fetch(self, url, sha256, confirmation):
        name = approved_wheel(url, sha256, confirmation)
        existing = self.wheels()
        if name in existing:
            if digest(existing[name]) != sha256:
                raise ExecutionError("conflict", "A different wheel already occupies this name")
            return {"filename": name, "sha256": sha256, "bytes": len(existing[name]), "cached": True}
        if len(existing) >= 4:
            raise ExecutionError("limit", "At most four wheels can be approved per project")
        body = bytearray()
        deadline = time.monotonic() + 20
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=4,
                              transport=self.transport) as client:
                with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
                    if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                        raise ExecutionError("download_denied", "The package server returned an unsupported response")
                    for chunk in response.iter_raw(65536):
                        if len(body) + len(chunk) > _LIMIT or time.monotonic() > deadline:
                            raise ExecutionError("limit", "The wheel transfer exceeded its size or time limit")
                        body.extend(chunk)
        except httpx.HTTPError as error:
            raise ExecutionError("download_failed", "The approved wheel download failed") from error
        if digest(body) != sha256:
            raise ExecutionError("digest_mismatch", "Downloaded bytes differ from the approved digest")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.root / name
        # Publish complete verified bytes only, and never replace an existing wheel.
        with NamedTemporaryFile(dir=self.root.parent, prefix=".wheel-", delete=False) as sink:
            temporary = Path(sink.name)
            try:
                sink.write(body)
                sink.flush()
                os.fsync(sink.fileno())
                os.link(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return {"filename": name, "sha256": sha256, "bytes": len(body), "cached": False}
