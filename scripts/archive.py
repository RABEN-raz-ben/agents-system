"""Offline, verified migration of the SQLite database and private workspace.

python -m scripts.archive backup DATA_DIR ARCHIVE_DIR
python -m scripts.archive verify ARCHIVE_DIR
python -m scripts.archive restore ARCHIVE_DIR NEW_DATA_DIR
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.runtime import InstanceLock, mark_restored_state
from memory.store import Store, check_schema

DATABASE = "workbench.sqlite3"
MANIFEST = "manifest.json"
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
CHUNK = 1024 * 1024


def _regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Snapshot contains a special file, symbolic link or hard link")


@contextmanager
def _read_member(parent, name):
    fd = os.open(name, READ, dir_fd=parent)
    try:
        info = os.fstat(fd)
        _regular(info)
        with open(fd, "rb", closefd=False) as stream:
            yield stream, info
    finally:
        os.close(fd)


def _check_directory(path):
    # Open the actual directory, refusing a symbolic link at the source root.
    fd = os.open(path, DIR)
    os.close(fd)


def _sync_directory(path):
    fd = os.open(path, DIR)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _publish(source, destination):
    """Reserve the fresh final name then publish a complete staged directory by rename."""
    source, destination = Path(source), Path(destination)
    _check_directory(source)
    destination = destination.parent.resolve() / destination.name
    if destination.is_relative_to(source.resolve()):
        raise ValueError("Destination must be outside the source tree")
    if os.path.lexists(destination):
        raise FileExistsError("Destination already exists")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".relay-migration-", dir=destination.parent) as tmp:
        staged = Path(tmp) / "payload"
        staged.mkdir(0o700)
        yield staged
        _sync_directory(staged)
        # mkdir provides a portable exclusive claim, even against another migration process.
        # An intervening writer populating this reservation causes rename to fail safely.
        destination.mkdir(0o700)
        try:
            os.replace(staged, destination)
        except BaseException:
            try:
                destination.rmdir()
            except OSError:
                pass
            raise
        _sync_directory(destination.parent)


def _file(parent, name, target=None, *, keep_executable=False):
    """Hash and optionally copy a regular file through its already-open parent descriptor."""
    digest = hashlib.sha256()
    with _read_member(parent, name) as (src, before):
        sink = None
        total = 0
        try:
            if target is not None:
                sink = os.fdopen(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")
            while block := src.read(CHUNK):
                digest.update(block)
                total += len(block)
                if sink is not None:
                    sink.write(block)
            if sink is not None:
                if keep_executable and before.st_mode & stat.S_IXUSR:
                    os.fchmod(sink.fileno(), 0o700)
                sink.flush()
                os.fsync(sink.fileno())
        finally:
            if sink is not None:
                sink.close()
        after = os.fstat(src.fileno())
        if total != before.st_size or after.st_ctime_ns != before.st_ctime_ns:
            raise ValueError("File changed during snapshot")
    result = {"bytes": total, "sha256": digest.hexdigest()}
    if keep_executable:
        result["executable"] = bool(before.st_mode & stat.S_IXUSR)
    return result


def _workspace(source, target=None, *, keep_executable=False):
    files, directories = {}, []
    if target is not None:
        target.mkdir(0o700)

    def visit(fd, prefix, depth):
        if depth > 32:
            raise ValueError("Workspace tree exceeds the supported migration depth")
        stamp = os.fstat(fd).st_mtime_ns
        with os.scandir(fd) as entries:
            for entry in entries:
                relative = prefix / entry.name
                location = target / relative if target is not None else None
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    directories.append(relative.as_posix())
                    if location is not None:
                        location.mkdir(0o700)
                    child = os.open(entry.name, DIR, dir_fd=fd)
                    try:
                        visit(child, relative, depth + 1)
                    finally:
                        os.close(child)
                else:
                    _regular(info)
                    files[relative.as_posix()] = _file(fd, entry.name, location, keep_executable=keep_executable)
                if len(files) + len(directories) > 100_000:
                    raise ValueError("Workspace exceeds 100,000 snapshot entries")
        if os.fstat(fd).st_mtime_ns != stamp:
            raise ValueError("Directory changed during snapshot")
        if target is not None:
            _sync_directory(target / prefix)

    fd = os.open(source, DIR)
    try:
        visit(fd, Path(), 0)
    finally:
        os.close(fd)
    return {"files": files, "directories": sorted(directories)}


def _validate_db(path):
    """Accept the exact release schema and validate SQLite pages and references."""
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        version = check_schema(db)
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Database integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database contains invalid references")
        return version


def _inspect(archive, target=None):
    archive = Path(archive)
    fd = os.open(archive, DIR)
    try:
        if set(os.listdir(fd)) != {DATABASE, "workspace", MANIFEST}:
            raise ValueError("Archive has missing or unexpected entries")
        with _read_member(fd, MANIFEST) as (manifest, _):
            raw = manifest.read(32 * CHUNK + 1)
            if len(raw) > 32 * CHUNK:
                raise ValueError("Snapshot manifest exceeds size limit")
            expected = json.loads(raw)
        version = expected.get("schema") if isinstance(expected, dict) else None
        if type(version) is not int:
            raise ValueError("Archive manifest mismatch")
        snapshot = {"format": 1, "schema": version,
                    "database": _file(fd, DATABASE, target / DATABASE if target else None),
                    "workspace": _workspace(archive / "workspace", target / "workspace" if target else None)}
    finally:
        os.close(fd)
    if snapshot != expected:
        raise ValueError("Archive manifest mismatch")
    if _validate_db((target or archive) / DATABASE) != version:
        raise ValueError("Archive manifest schema mismatch")
    return snapshot


def verify(archive):
    return _inspect(archive)


def _validate_source(root):
    # Never open a linked DB sidecar or instance lock under SQLite or flock.
    for name in [DATABASE, ".instance.lock", DATABASE+"-wal", DATABASE+"-shm", DATABASE+"-journal"]:
        path = root / name
        if name == DATABASE or os.path.lexists(path):
            _regular(path.lstat())


def _backup_locked(root, staged, *, allow_missing_workspace=False):
    Store.restore(root / DATABASE, staged / DATABASE)
    with closing(sqlite3.connect(staged / DATABASE)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
    workspace = root / "workspace"
    if allow_missing_workspace and not os.path.lexists(workspace):
        # A native owner CLI can create its audit database before any app workspace.
        (staged / "workspace").mkdir(0o700)
        _sync_directory(staged / "workspace")
        inventory = {"files": {}, "directories": []}
    else:
        inventory = _workspace(workspace, staged / "workspace")
    fd = os.open(staged, DIR)
    try:
        snapshot = {"format": 1, "schema": version, "database": _file(fd, DATABASE),
                    "workspace": inventory}
    finally:
        os.close(fd)
    with os.fdopen(os.open(staged / MANIFEST, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        json.dump(snapshot, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    _inspect(staged)
    return snapshot


def backup(data_dir, archive, *, allow_missing_workspace=False):
    root = Path(data_dir)
    with _publish(root, archive) as staged:
        _validate_source(root)
        with InstanceLock(root):
            snapshot = _backup_locked(root, staged, allow_missing_workspace=allow_missing_workspace)
    return snapshot


def restore(archive, destination):
    with _publish(archive, destination) as staged:
        snapshot = _inspect(archive, staged)
        mark_restored_state(staged)
    return snapshot


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline private workbench migration")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("backup", help="Snapshot a stopped data directory")
    create.add_argument("data_dir")
    create.add_argument("archive")
    create.add_argument("--allow-missing-workspace", action="store_true",
                        help="Allow a database-only directory from a standalone owner CLI")
    check = commands.add_parser("verify", help="Validate snapshot checksums and database")
    check.add_argument("archive")
    load = commands.add_parser("restore", help="Restore into a fresh data directory")
    load.add_argument("archive")
    load.add_argument("destination")
    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            data = backup(args.data_dir, args.archive, allow_missing_workspace=args.allow_missing_workspace)
        elif args.command == "restore":
            data = restore(args.archive, args.destination)
        else:
            data = verify(args.archive)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f"Migration failed: {error}\n")
    print(f"{args.command} OK • schema {data['schema']} • {len(data['workspace']['files'])} workspace files")


if __name__ == "__main__":
    main()
