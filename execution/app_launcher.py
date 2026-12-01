"""Offline launcher included as run.py in each portable Relay application."""

import argparse
from contextlib import closing, contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import stat
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile
import time


MEMBERS = {"app.json", "app_schema.py", "app_server.py", "app_ui.py", "README.md", "run.py", "test_application.py"}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def release_manifest(hashes, schema_revision):
    core = {"version": 1, "schema_revision": schema_revision, "files": hashes}
    return {**core, "release_id": sha256(json_bytes(core)).hexdigest()}


def read_release(root):
    if {p.name for p in root.iterdir()} != MEMBERS | {"release.json"}:
        raise ValueError("Extract the complete release into a fresh directory")
    files = {}
    for name in MEMBERS | {"release.json"}:
        path = root / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256 * 1024:
            raise ValueError("Invalid release member")
        files[name] = path.read_bytes()
    manifest = json.loads(files.pop("release.json"))
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    if type(manifest) is not dict or manifest != release_manifest(hashes, manifest.get("schema_revision")):
        raise ValueError("Release member digest mismatch")
    # Isolated Python excludes the extraction directory from imports until the fixed inventory is checked.
    sys.path.insert(0, str(root))
    import app_schema
    spec = app_schema.validate_spec(json.loads(files["app.json"]))
    if app_schema.revision(spec) != manifest["schema_revision"]:
        raise ValueError("Descriptor revision mismatch")
    return app_schema, spec, manifest


def _external_path(raw, release_root):
    path = Path(os.path.abspath(raw))
    if (path != Path(raw).resolve() or path.is_relative_to(release_root) or release_root.is_relative_to(path)
            or not path.parent.is_dir()):
        raise ValueError("Use a state location outside the release, without symlinks, under an existing directory")
    return path


def _private(path, *, directory=False):
    info = path.lstat()
    correct_kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not correct_kind or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("State directories and files must be owner-only and free of links")


def _passwords(state):
    result = {}
    for role in ("editor", "reader"):
        path = state / (role + ".pass")
        _private(path)
        if path.stat().st_size > 128:
            raise ValueError("Invalid role credentials")
        token = path.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,120}", token):
            raise ValueError("Invalid role credentials")
        result[role] = token
    if secrets.compare_digest(result["reader"], result["editor"]):
        raise ValueError("Role credentials must differ")
    return result


@contextmanager
def _locked(state):
    _private(state, directory=True)
    path = state / "instance.lock"
    _private(path)
    with path.open("r+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Stop the active instance before changing or re-opening its state") from None
        yield lock


def _db(state):
    path = state / "records.sqlite3"
    _private(path)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = state / (path.name + suffix)
        if os.path.lexists(sidecar):
            _private(sidecar)
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def _publish_state(target, populate):
    with TemporaryDirectory(prefix=".app-install-", dir=target.parent) as name:
        staging = Path(name)
        (staging / "instance.lock").touch(mode=0o600)
        populate(staging)
        for path in staging.iterdir():
            with path.open("rb") as file:
                os.fsync(file.fileno())
        directory = os.open(staging, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        parent = os.open(target.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(parent, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.path.lexists(target):
                raise ValueError("The new state or backup destination must be unused")
            os.rename(staging, target)
            os.fsync(parent)
        finally:
            os.close(parent)


def _serve(state, spec, credentials, port, ttl, lock):
    if sys.platform != "linux" or os.geteuid() == 0 or not 0 <= port <= 65535 or not 1 <= ttl <= 3600:
        raise ValueError("Serving requires non-root Linux, a valid loopback port and a lifetime of 1 to 3600 seconds")
    # The worker owns the private listener and enforces its own lifetime and resource ceilings.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, TemporaryFile(dir=state) as config:
        listener.bind(("127.0.0.1", port))
        listener.listen(8)
        capability = secrets.token_urlsafe(32)
        config.write(json_bytes({"project": "standalone", "db_path": str(state / "records.sqlite3"),
                                 "preview_token": capability, "passwords": credentials, "spec": spec,
                                 "ttl_seconds": ttl}))
        config.seek(0)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/{capability}/\n"
        with NamedTemporaryFile(mode="w", dir=state, delete=False) as tmp:
            tmp.write(url)
            temp_path = Path(tmp.name)
        try:
            os.replace(temp_path, state / "open-url.txt")
        finally:
            temp_path.unlink(missing_ok=True)
        for handle in (listener, config, lock):
            os.set_inheritable(handle.fileno(), True)
        print("Private address is in the state's open-url.txt file", flush=True)
        server = Path(__file__).with_name("app_server.py")
        os.execve(sys.executable, [sys.executable, "-I", "-S", "-B", str(server), "--listen-fd", str(listener.fileno()),
                                  "--config-fd", str(config.fileno())], {"LANG": "C.UTF-8"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify")
    for command in ("install", "migrate", "serve"):
        sub = commands.add_parser(command)
        sub.add_argument("--state", required=True, help="Private state directory outside the extracted release")
        if command == "migrate":
            sub.add_argument("--from-revision", required=True)
            sub.add_argument("--backup", required=True, help="Unused directory for the previous database and role credentials")
        if command == "serve":
            sub.add_argument("--port", type=int, default=0)
            sub.add_argument("--ttl-seconds", type=int, default=900)
    args = parser.parse_args()
    os.umask(0o077)
    root = Path(__file__).resolve().parent
    schema, spec, manifest = read_release(root)
    tests = schema.run_spec_tests(spec)
    if tests["failed"] or tests["passed"] != tests["total"] or tests["total"] < 2:
        raise ValueError("The descriptor's application tests did not pass")
    if args.command == "verify":
        print(json.dumps({"release_id": manifest["release_id"], "schema_revision": manifest["schema_revision"],
                          "tests_passed": tests["passed"]}))
        return
    state = _external_path(args.state, root)
    if args.command == "install" and not os.path.lexists(state):
        def install(staging):
            with closing(sqlite3.connect(staging / "records.sqlite3")) as db:
                schema.migrate(db, spec, None)
            for role in ("editor", "reader"):
                (staging / (role + ".pass")).write_text(secrets.token_urlsafe(32) + "\n", encoding="ascii")
        _publish_state(state, install)
    with _locked(state) as lock:
        credentials = _passwords(state)
        with closing(_db(state)) as db:
            current = schema.revision(schema.AppStore(db).spec())
            if args.command == "migrate":
                if current != args.from_revision:
                    raise ValueError("The provided prior descriptor revision does not match the installed state")
                if current == manifest["schema_revision"]:
                    print("The requested descriptor is already installed")
                    return
                target = _external_path(args.backup, root)
                if target.is_relative_to(state):
                    raise ValueError("Use a separate backup destination")
                def backup(staging):
                    with closing(sqlite3.connect(staging / "records.sqlite3")) as copy:
                        deadline = time.monotonic() + 10
                        def check_time(_status, _remaining, _total):
                            if time.monotonic() >= deadline:
                                raise ValueError("Timed out taking the pre-update database snapshot")
                        db.backup(copy, pages=64, progress=check_time, sleep=.025)
                        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise ValueError("Backup integrity check failed")
                    for role, token in credentials.items():
                        (staging / (role + ".pass")).write_text(token + "\n", encoding="ascii")
                _publish_state(target, backup)
                schema.migrate(db, spec, current)
                current = schema.revision(schema.AppStore(db).spec())
            if current != manifest["schema_revision"]:
                raise ValueError(f"Use migrate with the installed descriptor revision {current}")
        if args.command == "serve":
            _serve(state, spec, credentials, args.port, args.ttl_seconds, lock)
        else:
            print("Installed descriptor " + current)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as error:
        # The installer never prints credential material or private database contents.
        print("Application command failed: " + str(error), file=sys.stderr)
        raise SystemExit(1)
