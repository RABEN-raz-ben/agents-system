"""Reviewed release artifacts and state rehearsals for the owner CLI."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from tempfile import TemporaryDirectory

from memory.store import SCHEMA_VERSION, Store, check_schema
from scripts import archive

from .workspace import TARGET, PreparedCandidate, _private_directory


_MANIFEST = "release.json"
_PATCH = "candidate.patch"
_BACKUP = "baseline.archive"
_STAGE = "staged.archive"
_FORMAT = 1
_HASH = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9][a-z0-9.-]{0,39})?")
_SOURCE_FIELDS = ("base_commit", "target", "baseline_sha256", "candidate_sha256", "patch_sha256", "workspace")
_LIMIT = 68_096


def _json(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n").encode()


def _digest(value):
    return sha256(value).hexdigest()


def _valid_digest(value, expression=_HASH):
    return isinstance(value, str) and expression.fullmatch(value) is not None


def _write(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def _read(path, limit=_LIMIT):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or not 0 < info.st_size <= limit):
            raise ValueError("Invalid private release file")
        data = file.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("Release artifact changed during reading")
        return data


def _candidate_receipt(candidate, patch):
    if isinstance(candidate, PreparedCandidate):
        patch = candidate.patch
        candidate = candidate.receipt()
    if not isinstance(candidate, dict) or not set(_SOURCE_FIELDS) <= candidate.keys():
        raise ValueError("A checked candidate receipt and its exact patch are required")
    receipt = {field: candidate[field] for field in _SOURCE_FIELDS}
    if (receipt["target"] != TARGET or receipt["workspace"] != "detached-private-worktree"
            or not _valid_digest(receipt["base_commit"], _COMMIT)
            or any(not _valid_digest(receipt[field]) for field in _SOURCE_FIELDS[2:5])
            or type(patch) is not bytes or not 1 <= len(patch) <= _LIMIT
            or _digest(patch) != receipt["patch_sha256"]):
        raise ValueError("Candidate patch does not match the reviewed source receipt")
    return receipt, patch


def _db_fingerprint(snapshot):
    return _digest(_json(snapshot))


def _hold_automations(db, schema):
    if schema >= 6:
        # The source and both archives remain untouched by activation. This fence
        # stays active even if a staging operator omits the host override.
        if db.execute("UPDATE automation_settings SET enabled=0 WHERE id=1").rowcount != 1:
            raise ValueError("The staged automation hold could not be verified")


def rehearse_release(data_dir, release_dir, *, version, candidate, evaluation_sha256, qualified=False, patch=None):
    """Verify a stopped-state backup and rehearse staging and rollback on fresh clones."""
    if qualified is not True:
        raise PermissionError("Only independently qualified candidates can enter release rehearsal")
    if (not isinstance(version, str) or len(version) > 64 or not _VERSION.fullmatch(version)
            or not _valid_digest(evaluation_sha256)):
        raise ValueError("A release version and independent evaluation digest are required")
    source, patch = _candidate_receipt(candidate, patch)
    with archive._publish(data_dir, release_dir) as staged:
        baseline = archive.backup(data_dir, staged / _BACKUP)
        if archive.verify(staged / _BACKUP) != baseline:
            raise RuntimeError("The baseline snapshot could not be verified")
        with TemporaryDirectory(prefix="rehearsal-", dir=staged) as work:
            scratch = Path(work)
            old, new = scratch / "rollback", scratch / "staging"
            if archive.restore(staged / _BACKUP, old) != baseline:
                raise RuntimeError("The rollback clone could not be verified")
            archive.restore(staged / _BACKUP, new)
            with closing(Store(new / archive.DATABASE)) as copied:
                if (check_schema(copied._db) != SCHEMA_VERSION
                        or copied._db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                        or copied._db.execute("PRAGMA foreign_key_check").fetchone()):
                    raise RuntimeError("Staged SQLite migration did not pass verification")
                with copied._write():
                    _hold_automations(copied._db, SCHEMA_VERSION)
            upgraded = archive.backup(new, staged / _STAGE)
        if archive.verify(staged / _STAGE) != upgraded or baseline["workspace"] != upgraded["workspace"]:
            raise RuntimeError("Staging changed the reviewed workspace or its manifest")
        manifest = {
            "format": _FORMAT, "version": version, "candidate": source,
            "evaluation_sha256": evaluation_sha256, "baseline_schema": baseline["schema"],
            "staged_schema": upgraded["schema"], "baseline_archive_sha256": _db_fingerprint(baseline),
            "staged_archive_sha256": _db_fingerprint(upgraded), "rollback_verified": True,
        }
        payload = _json(manifest)
        _write(staged / _PATCH, patch)
        _write(staged / _MANIFEST, payload)
    return {**manifest, "manifest_sha256": _digest(payload)}


def _verified_release(directory):
    root = _private_directory(directory, create=False)
    payload = _read(root / _MANIFEST)
    try:
        manifest = json.loads(payload)
        if _json(manifest) != payload or manifest["format"] != _FORMAT or manifest["rollback_verified"] is not True:
            raise ValueError("Unsupported release manifest")
        _candidate_receipt(manifest["candidate"], _read(root / _PATCH))
        for name, kind in ((_BACKUP, "baseline"), (_STAGE, "staged")):
            snapshot = archive.verify(root / name)
            if (manifest[f"{kind}_archive_sha256"] != _db_fingerprint(snapshot)
                    or manifest[f"{kind}_schema"] != snapshot["schema"]):
                raise ValueError("Release snapshot digest does not match its manifest")
    except (KeyError, TypeError, RecursionError):
        raise ValueError("Invalid release manifest") from None
    return root, manifest, _digest(payload)


def review_install(release_dir, destination, *, rollback=False):
    root, manifest, fingerprint = _verified_release(release_dir)
    destination = Path(destination).absolute()
    target = destination.parent.resolve() / destination.name
    if target.is_relative_to(root) or os.path.lexists(target):
        raise FileExistsError("Release installation requires a fresh destination outside the release bundle")
    mode = "rollback" if rollback else "stage"
    kind = "baseline" if rollback else "staged"
    plan = {
        "format": _FORMAT, "version": manifest["version"], "mode": mode,
        "destination": str(target), "manifest_sha256": fingerprint,
        "state_sha256": manifest[f"{kind}_archive_sha256"], "state_schema": manifest[f"{kind}_schema"],
        "code_target": manifest["candidate"]["base_commit"], "automations_disabled": True,
    }
    if not rollback:
        plan["patch_sha256"] = manifest["candidate"]["patch_sha256"]
    return {**plan, "approval": _digest(_json(plan))}


def apply_reviewed_install(release_dir, destination, *, approval, rollback=False):
    """Materialize the exact approved version into a fresh inactive destination."""
    plan = review_install(release_dir, destination, rollback=rollback)
    if not _valid_digest(approval) or not hmac.compare_digest(approval, plan["approval"]):
        raise PermissionError("Confirm the exact release installation plan digest")
    root = Path(release_dir).resolve(strict=True)
    claims = _private_directory(root / "install-claims")
    # Reserve before copying so a crash cannot make an approval silently reusable.
    _write(claims / (approval + ".json"), _json(plan))
    bundle = root / (_BACKUP if rollback else _STAGE)
    with archive._publish(root, plan["destination"]) as staged:
        restored = archive._inspect(bundle, staged)
        if plan["state_sha256"] != _db_fingerprint(restored):
            raise ValueError("The reviewed release state changed during installation")
        with closing(sqlite3.connect(staged / archive.DATABASE)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            _hold_automations(db, restored["schema"])
        if not rollback:
            patch = _read(root / _PATCH)
            if plan["patch_sha256"] != _digest(patch):
                raise ValueError("The reviewed candidate patch changed during installation")
            _write(staged / _PATCH, patch)
        _write(staged / "relay-installation.json", _json(plan))
    return plan
