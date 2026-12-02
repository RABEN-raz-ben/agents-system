"""Cold, checksummed backup and atomic restore of Relay and its native execution broker."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from sys import platform as HOST_PLATFORM

from backend.runtime import InstanceLock
from execution.app_runtime import CATALOG
from execution.app_schema import AppStore
from execution.broker import broker_lease
from execution.protocol import SHA
from execution.workspace_git import worktree_name
from scripts import archive


HEADER = "system-manifest.json"
COMPONENTS = {"projects", "dependencies", "development-dependencies", "applications"}
SIDECARS = ("-wal", "-shm", "-journal")


def _path(raw, *, existing=True):
    path = Path(raw).absolute()
    if path != path.resolve(strict=existing):
        raise ValueError("Recovery paths must be absolute after normalization and free of symlinks")
    if existing:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Each recovery source must be a private, owner-controlled directory")
    else:
        info = path.parent.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("Use an existing trusted destination parent directory")
        if os.path.lexists(path):
            raise FileExistsError("Use a fresh recovery destination")
    return path


class ArchivePlatformError(RuntimeError):
    """The host cannot attest filesystem mount boundaries."""


def _mount_points():
    message = "Combined service and evaluator archives require Linux with a readable /proc/self/mountinfo."
    if HOST_PLATFORM != "linux":
        raise ArchivePlatformError(message)
    # Linux reports bind mounts too, including bind mounts on the same filesystem.
    try:
        with open("/proc/self/mountinfo", "rb") as stream:
            points = set()
            for line in stream:
                raw = line.split()[4]
                points.add(Path(os.fsdecode(re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), raw))))
        if Path("/") not in points:
            raise ValueError("Missing root mount")
    except (OSError, IndexError, ValueError) as error:
        raise ArchivePlatformError(message) from error
    return points


def require_mount_inventory(parser):
    try:
        _mount_points()
    except ArchivePlatformError as error:
        parser.exit(2, f"{error}\n")


def _no_nested_mounts(root, members=None):
    for mount in _mount_points():
        if mount != root and mount.is_relative_to(root):
            if members is None or mount.relative_to(root).parts[0] in members:
                raise ValueError("Separate nested mounts before cold recovery")


def _outside_control_roots(path):
    # A recovery bundle/target must never appear inside a live project's or evaluator's tree.
    # Inspect marker presence only; credentials, reports, model data and workspace files stay private.
    for parent in path.parents:
        if any(os.path.lexists(parent / marker) for marker in
               ("workbench.sqlite3", "lab.sqlite3", "catalog.sqlite", HEADER, "evaluator-manifest.json",
                "repository-adoption.sqlite3", "checkout.sqlite3", ".source.lock", "applications/catalog.sqlite",
                "development-dependencies", "integration-credentials",
                "automation-webhooks")):
            raise ValueError("Select a recovery location outside all live service roots and archives")


def _separate(*paths):
    if any(a.is_relative_to(b) for i, a in enumerate(paths) for j, b in enumerate(paths) if i != j):
        raise ValueError("Workbench, broker, backup and restore locations must be disjoint")


def _canonical(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode()


def _sync(path):
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def _write(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _private_db(path):
    for name in (path, *(Path(str(path) + suffix) for suffix in SIDECARS)):
        if name != path and not os.path.lexists(name):
            continue
        info = name.lstat()
        archive._regular(info)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Database files must be owner-only")


def _db(path, mode, *, immutable=False):
    conn = sqlite3.connect(path.as_uri() + "?mode=" + mode + ("&immutable=1" if immutable else ""), uri=True, timeout=2)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",) or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Broker database failed integrity checks")
    except BaseException:
        conn.close()
        raise
    return conn


def _app_databases(source, target):
    _path(source)
    target.mkdir(mode=0o700)
    names = {p.name for p in source.iterdir()}
    bases = {name for name in names if name == "catalog.sqlite" or re.fullmatch(r"[a-f0-9]{64}\.sqlite", name)}
    if (bases and "catalog.sqlite" not in bases
            or names - {base + suffix for base in bases for suffix in ("", *SIDECARS)}):
        raise ValueError("Unexpected managed-application storage layout")
    for name in sorted(bases):
        db_path = source / name
        _private_db(db_path)
        destination = target / name
        destination.touch(mode=0o600, exist_ok=False)
        with closing(_db(db_path, "ro")) as src, closing(sqlite3.connect(destination)) as dst:
            if name == "catalog.sqlite":
                if src.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
                    raise RuntimeError("Stop and reconcile every managed application before taking a cold backup")
                # A fresh catalog cannot carry stale callbacks, credentials, PIDs or pending grants.
                dst.executescript(CATALOG)
                dst.executemany("INSERT INTO events(project,event,revision,at) VALUES(?,?,?,?)",
                                src.execute("SELECT project,event,revision,at FROM events ORDER BY rowid"))
                dst.commit()
            else:
                AppStore(src).spec()
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                AppStore(dst).spec()
        _sync(destination)
    archive._sync_directory(target)


def _pointer(path, old, new):
    info = path.lstat()
    archive._regular(info)
    if info.st_size != len(old) or path.read_bytes() != old:
        raise ValueError("Git worktree reference does not match its broker-owned project")
    if new is not None:
        with path.open("wb") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())


def _git_refs(projects, origin, destination=None):
    if not projects.exists():
        return
    for project in projects.iterdir():
        if not SHA.fullmatch(project.name) or not project.is_dir():
            raise ValueError("Unexpected project identity in broker state")
        git = project / "git"
        source_ref = project / "source" / ".git"
        if not git.exists() and not source_ref.exists():
            continue
        if not git.is_dir():
            raise ValueError("Missing broker Git metadata")
        suffix = Path("projects") / project.name
        def pointer(file, tail, *, gitdir=False):
            prefix = b"gitdir: " if gitdir else b""
            def encoded(root):
                return prefix + os.fsencode(root / suffix / tail) + b"\n"
            _pointer(file, encoded(origin), encoded(destination) if destination else None)
        pointer(source_ref, "git", gitdir=True)
        worktrees = project / "worktrees"
        registered = git / "worktrees"
        branches = {p.name for p in registered.iterdir()} if registered.exists() else set()
        if {p.name for p in worktrees.iterdir()} != branches:
            raise ValueError("Git worktree registrations are inconsistent")
        for branch in branches:
            worktree_name(branch)
            metadata = Path("git/worktrees") / branch
            tree_ref = Path("worktrees") / branch / ".git"
            pointer(project / tree_ref, metadata, gitdir=True)
            pointer(project / metadata / "gitdir", tree_ref)
            _pointer(project / metadata / "commondir", b"../..\n", None)


def _clear_pending_candidates(projects):
    # Only touch the conventional journal after copying into private staging.
    for path in projects.glob("*/repository-adoption.sqlite3"):
        _private_db(path)
        with closing(_db(path, "rw")) as db, db:
            if db.execute("SELECT 1 FROM adoption WHERE status NOT IN ('adopted','rolled_back') LIMIT 1").fetchone():
                raise RuntimeError("Reconcile interrupted repository adoption before backup")
            retained = [row[0] for row in db.execute("SELECT id FROM adoption WHERE status IN ('adopted','rolled_back')")]
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='verification'").fetchone():
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM verification")
        _sync(path)
        index = path.with_name("checkout.sqlite3")
        if index.exists():
            _private_db(index)
            with closing(_db(index, "rw")) as db, db:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("CREATE TEMP TABLE retained_checkout_proofs(id TEXT PRIMARY KEY)")
                db.executemany("INSERT INTO retained_checkout_proofs VALUES(?)", [(value,) for value in retained])
                db.execute("DELETE FROM full_checks WHERE candidate_id NOT IN (SELECT id FROM retained_checkout_proofs)")
            _sync(index)


def _broker_copy(source, target):
    target.mkdir(mode=0o700)
    for part in source.iterdir():
        if part.name not in COMPONENTS:
            raise ValueError("Unrecognized broker root entry; select the dedicated broker state directory")
        if part.name == "applications":
            _app_databases(part, target / part.name)
        else:
            archive._workspace(part, target / part.name, keep_executable=True)
    _clear_pending_candidates(target / "projects")
    _git_refs(target / "projects", source)
    archive._sync_directory(target)


def _tree_digest(inventory):
    return {"sha256": sha256(_canonical(inventory)).hexdigest(), "files": len(inventory["files"]),
            "directories": len(inventory["directories"])}


def _load_header(bundle, digest):
    if not isinstance(digest, str) or not SHA.fullmatch(digest):
        raise ValueError("Provide the independently recorded system manifest SHA-256")
    if set(os.listdir(bundle)) != {HEADER, "relay", "broker"}:
        raise ValueError("Unexpected system bundle members")
    fd = os.open(bundle, archive.DIR)
    try:
        with archive._read_member(fd, HEADER) as (stream, info):
            if info.st_size > 8192:
                raise ValueError("System manifest exceeds size limit")
            raw = stream.read(8193)
    finally:
        os.close(fd)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("System manifest fingerprint mismatch")
    record = json.loads(raw)
    if (not isinstance(record, dict) or set(record) != {"format", "workbench_manifest_sha256", "broker", "broker_source", "data_source"}
            or record["format"] != "relay-cold-system-v1" or not isinstance(record["broker_source"], str)
            or not isinstance(record["data_source"], str) or not Path(record["data_source"]).is_absolute()
            or not Path(record["broker_source"]).is_absolute()):
        raise ValueError("Invalid system manifest")
    return record


def backup(data_dir, broker_dir, destination):
    data, broker, destination = _path(data_dir), _path(broker_dir), _path(destination, existing=False)
    _separate(data, broker, destination)
    for path in (data, broker, destination):
        _outside_control_roots(path)
    _no_nested_mounts(data, {"workspace", ".instance.lock", archive.DATABASE,
                             *(archive.DATABASE + suffix for suffix in SIDECARS)})
    _no_nested_mounts(broker)
    archive._validate_source(data)
    with InstanceLock(data), broker_lease(broker, offline=True), archive._publish(data, destination) as stage:
        relay = stage / "relay"
        relay.mkdir(mode=0o700)
        archive._backup_locked(data, relay, allow_missing_workspace=True)
        _broker_copy(broker, stage / "broker")
        manifest = {"format": "relay-cold-system-v1", "broker_source": str(broker), "data_source": str(data),
                    "workbench_manifest_sha256": sha256((relay / archive.MANIFEST).read_bytes()).hexdigest(),
                    "broker": _tree_digest(archive._workspace(stage / "broker", keep_executable=True))}
        raw = _canonical(manifest)
        _write(stage / HEADER, raw)
        digest = sha256(raw).hexdigest()
        verify(stage, digest)
    return {"format": manifest["format"], "manifest_sha256": digest, "broker_files": manifest["broker"]["files"]}


def _workbench_digest(bundle):
    fd = os.open(bundle / "relay", archive.DIR)
    try:
        return archive._file(fd, archive.MANIFEST)["sha256"]
    finally:
        os.close(fd)


def verify(bundle, digest):
    bundle = _path(bundle)
    _no_nested_mounts(bundle)
    manifest = _load_header(bundle, digest)
    if _workbench_digest(bundle) != manifest["workbench_manifest_sha256"]:
        raise ValueError("Workbench manifest binding mismatch")
    workbench = archive.verify(bundle / "relay")
    broker = bundle / "broker"
    if _tree_digest(archive._workspace(broker, keep_executable=True)) != manifest["broker"]:
        raise ValueError("Broker inventory or file digest mismatch")
    return {"format": manifest["format"], "manifest_sha256": digest, "schema": workbench["schema"],
            "broker_files": manifest["broker"]["files"]}


def restore(bundle, destination, digest):
    bundle, destination = _path(bundle), _path(destination, existing=False)
    _separate(bundle, destination)
    for path in (bundle, destination):
        _outside_control_roots(path)
    record = _load_header(bundle, digest)
    original = Path(record["broker_source"])
    _separate(original, Path(record["data_source"]), bundle, destination)
    with archive._publish(bundle, destination) as stage:
        result = verify(bundle, digest)
        snapshot = archive.restore(bundle / "relay", stage / "data")
        # Validate the actual copied database and tree before adjusting absolute Git pointers.
        if sha256(_canonical(snapshot)).hexdigest() != record["workbench_manifest_sha256"]:
            raise ValueError("Workbench manifest changed during restore")
        copied = archive._workspace(bundle / "broker", stage / "broker", keep_executable=True)
        if _tree_digest(copied) != record["broker"]:
            raise ValueError("Broker archive changed during restore")
        _git_refs(stage / "broker" / "projects", original, destination / "broker")
    return result | {"services": "stopped"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("backup")
    for key in ("data", "broker", "output"):
        create.add_argument("--" + key, type=Path, required=True)
    for action in ("verify", "restore"):
        cmd = commands.add_parser(action)
        cmd.add_argument("bundle", type=Path)
        if action == "restore":
            cmd.add_argument("destination", type=Path)
        cmd.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args(argv)
    require_mount_inventory(parser)
    if args.command == "backup":
        result = backup(args.data, args.broker, args.output)
    elif args.command == "verify":
        result = verify(args.bundle, args.manifest_sha256)
    else:
        result = restore(args.bundle, args.destination, args.manifest_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
