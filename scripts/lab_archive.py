"""Independent evaluator-owner recovery of the lab ledger and protected evidence."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from backend.runtime import InstanceLock
from lab.state import stamp
from scripts import archive
from scripts.system_archive import (
    SIDECARS, _canonical, _db, _no_nested_mounts, _outside_control_roots, _path, _private_db, _separate, _sync, _tree_digest, _write,
    require_mount_inventory,
)


HEADER = "evaluator-manifest.json"
DB = "lab.sqlite3"
PROTECTED = ("reports", "configuration-stage")


def backup(home, destination):
    home, destination = _path(home), _path(destination, existing=False)
    _separate(home, destination)
    for path in (home, destination):
        _outside_control_roots(path)
    _no_nested_mounts(home)
    if os.path.lexists(home / ".instance.lock"):
        archive._regular((home / ".instance.lock").lstat())
    with InstanceLock(home), archive._publish(home, destination) as stage:
        expected = {DB, *(DB + s for s in SIDECARS), ".instance.lock", "worktrees", *PROTECTED}
        if set(os.listdir(home)) - expected:
            raise ValueError("Unrecognized lab data; select the dedicated evaluator home")
        trees = home / "worktrees"
        if os.path.lexists(trees):
            fd = os.open(trees, archive.DIR)
            try:
                if os.listdir(fd):
                    raise RuntimeError("Reconcile remaining experimental worktrees before backup")
            finally:
                os.close(fd)
        payload = stage / "protected"
        payload.mkdir(0o700)
        _private_db(home / DB)
        with closing(_db(home / DB, "ro")) as source:
            for table in ("datasets", "requests", "runs", "champions", "checkpoints", "learnings"):
                source.execute(f"SELECT 1 FROM {table} LIMIT 1")
            db = payload / DB
            db.touch(0o600, exist_ok=False)
            with closing(sqlite3.connect(db)) as target:
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
            _sync(db)
        for key in PROTECTED:
            if os.path.lexists(home / key):
                archive._workspace(home / key, payload / key)
        archive._sync_directory(payload)
        record = {"format": "relay-evaluator-v1", "source": str(home), "contents": _tree_digest(archive._workspace(payload))}
        raw = _canonical(record)
        _write(stage / HEADER, raw)
        digest = sha256(raw).hexdigest()
        verify(stage, digest)
    return {"format": record["format"], "manifest_sha256": digest}


def _record(bundle, digest):
    if set(os.listdir(bundle)) != {HEADER, "protected"}:
        raise ValueError("Unexpected evaluator bundle members")
    fd = os.open(bundle, archive.DIR)
    try:
        with archive._read_member(fd, HEADER) as (stream, info):
            if info.st_size > 8192:
                raise ValueError("Invalid evaluator manifest")
            raw = stream.read(8193)
    finally:
        os.close(fd)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Evaluator manifest fingerprint mismatch")
    record = json.loads(raw)
    if (not isinstance(record, dict) or set(record) != {"format", "source", "contents"}
            or record["format"] != "relay-evaluator-v1" or not Path(record["source"]).is_absolute()):
        raise ValueError("Invalid evaluator manifest")
    return record


def verify(bundle, digest):
    bundle = _path(bundle)
    _no_nested_mounts(bundle)
    record = _record(bundle, digest)
    if _tree_digest(archive._workspace(bundle / "protected")) != record["contents"]:
        raise ValueError("Protected evaluator inventory differs from its manifest")
    return {"format": record["format"], "manifest_sha256": digest}


def restore(bundle, destination, digest):
    bundle, destination = _path(bundle), _path(destination, existing=False)
    for path in (bundle, destination):
        _outside_control_roots(path)
    verify(bundle, digest)
    record = _record(bundle, digest)
    _separate(Path(record["source"]), bundle, destination)
    with archive._publish(bundle, destination) as stage:
        home = stage / "lab"
        if _tree_digest(archive._workspace(bundle / "protected", home)) != record["contents"]:
            raise ValueError("Protected evaluator inventory changed during restore")
        with closing(_db(home / DB, "rw")) as db, db:
            held = db.execute("UPDATE requests SET status='interrupted' WHERE status IN ('queued','running')").rowcount
            db.execute("UPDATE runs SET status='interrupted', completed_at=? WHERE status='running'", (stamp(),))
        _sync(home / DB)
        # Retain the old candidate release history outside the active evaluator configuration.
        if os.path.lexists(home / "configuration-stage"):
            (home / "configuration-stage").rename(stage / "quarantined-configuration-stage")
        archive._sync_directory(home)
    return {"format": record["format"], "requests_held": held, "worker": "stopped"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("backup")
    create.add_argument("home")
    create.add_argument("destination")
    for name in ("verify", "restore"):
        command = commands.add_parser(name)
        command.add_argument("bundle")
        command.add_argument("--manifest-sha256", required=True)
        if name == "restore":
            command.add_argument("destination")
    args = parser.parse_args(argv)
    require_mount_inventory(parser)
    if args.command == "backup":
        result = backup(args.home, args.destination)
    elif args.command == "verify":
        result = verify(args.bundle, args.manifest_sha256)
    else:
        result = restore(args.bundle, args.destination, args.manifest_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
