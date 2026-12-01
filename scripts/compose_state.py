"""Move Relay application state between a stopped Compose project and a verified archive."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

from backend.runtime import INSTANCE_LOCK, RESTORE_IN_PROGRESS, InstanceLock, mark_restored_state
from scripts import archive
from scripts.config import ROOT


def run(*args, **options):
    return subprocess.run(args, check=True, cwd=ROOT, **options)


def app_stopped(compose, *, require_existing):
    ids = run(*compose, "ps", "--all", "--quiet", "app", capture_output=True, text=True).stdout.split()
    if require_existing and len(ids) != 1:
        raise ValueError("Backup requires an existing, stopped app in the named project")
    for container in ids:
        status = run("docker", "inspect", "-f", "{{.State.Status}}", container,
                     capture_output=True, text=True).stdout.strip()
        if status not in {"exited", "created"}:
            raise ValueError("Stop the app before transferring its state")


@contextmanager
def snapshot_destination(path):
    path = Path(path).absolute()
    if os.path.lexists(path):
        raise FileExistsError("Choose a fresh archive destination")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".relay-export-", dir=path.parent) as tmp:
        snapshot = Path(tmp) / "snapshot"
        yield snapshot
        archive.verify(snapshot)
        for directory, _, files in os.walk(snapshot, topdown=False):
            for name in files:
                _sync(Path(directory) / name)
            _sync(Path(directory), directory=True)
        path.mkdir(mode=0o700)
        try:
            os.replace(snapshot, path)
        except BaseException:
            path.rmdir()
            raise
        _sync(path.parent, directory=True)


def export_state(compose, path):
    app_stopped(compose, require_existing=True)
    holder = "relay-export-" + uuid4().hex
    with snapshot_destination(path) as staged:
        # An anonymous scratch volume takes its permissions from /home/relay.
        # Only state is copied out. Secrets in the container environment stay on the host.
        try:
            run(*compose, "run", "--no-deps", "--pull", "never", "-T", "--name", holder,
                "-v", "/home/relay", "app", "python", "-m", "scripts.archive", "backup",
                "/data", "/home/relay/snapshot")
            run("docker", "cp", holder + ":/home/relay/snapshot", str(staged))
        finally:
            # Startup can fail before a container exists or after its scratch volume was filled.
            found = run("docker", "ps", "-aq", "--filter", "name=^/" + holder + "$",
                        "--filter", "label=com.docker.compose.project=" + compose[-1],
                        capture_output=True, text=True).stdout.strip()
            if found:
                run("docker", "rm", "-v", found)


def import_state(compose, path):
    app_stopped(compose, require_existing=False)
    with TemporaryDirectory(prefix="relay-import-") as tmp, TemporaryFile(dir=tmp) as stream:
        state = Path(tmp) / "state"
        inventory = archive.restore(path, state)
        # Recreate the manifest from the verified tree and check it again after streaming.
        (state / archive.MANIFEST).write_text(json.dumps(inventory, separators=(",", ":")), encoding="utf-8")
        with tarfile.open(fileobj=stream, mode="w") as tar:
            for member in (archive.DATABASE, "workspace", archive.MANIFEST):
                tar.add(state / member, arcname=member)
        stream.seek(0)
        run(*compose, "run", "--rm", "--no-deps", "--pull", "never", "-T", "app",
            "python", "-m", "scripts.compose_state", "receive", stdin=stream)


def _sync(path, *, directory=False):
    fd = os.open(path, os.O_RDONLY | (os.O_DIRECTORY if directory else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _private_member(member, path):
    if not (member.isfile() or member.isdir()):
        raise ValueError("State transfer must contain only files and directories")
    safe = tarfile.data_filter(member, path)
    return safe.replace(mode=0o700 if safe.isdir() else 0o600)


def receive_state(root, stream):
    """Verify and publish state while holding the same volume lock as the app."""
    with InstanceLock(root):
        if any(p.name != INSTANCE_LOCK for p in root.iterdir()):
            raise ValueError("State volume is occupied")
        marker = root / RESTORE_IN_PROGRESS
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        _sync(root, directory=True)
        # Preserve the marker on every failure. In particular, a restart between the two
        # renames must never initialize or serve partially published state.
        with TemporaryDirectory(prefix=".relay-import-", dir=root) as tmp:
            staged = Path(tmp)
            with tarfile.open(fileobj=stream, mode="r|") as tar:
                tar.extractall(staged, filter=_private_member)
            archive.verify(staged)
            for directory, _, files in os.walk(staged, topdown=False):
                for name in files:
                    _sync(Path(directory) / name)
                _sync(directory, directory=True)
            for name in (archive.DATABASE, "workspace"):
                os.replace(staged / name, root / name)
            mark_restored_state(root)
            _sync(staged, directory=True)
            _sync(root, directory=True)
        marker.unlink()
        _sync(root, directory=True)


def main():
    if sys.argv[1:] == ["receive"]:
        try:
            receive_state(Path("/data"), sys.stdin.buffer)
        except (ValueError, OSError, RuntimeError, tarfile.TarError, sqlite3.Error) as error:
            raise SystemExit(f"State import stopped: {error}") from None
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "import"))
    parser.add_argument("--project", required=True, help="Explicit Compose project owning the named volume")
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project):
        parser.error("Invalid Compose project")
    compose = ("docker", "compose", "-f", str(ROOT / "compose.yaml"), "-p", args.project)
    try:
        endpoint = os.environ.get("DOCKER_HOST") or run(
            "docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}",
            capture_output=True, text=True).stdout.strip()
        if not endpoint.startswith("unix:///"):
            raise ValueError("Private state transfer requires a local Unix-socket Docker daemon")
        # A named context can take precedence over DOCKER_HOST. Reject remote overrides as well.
        if os.environ.get("DOCKER_CONTEXT"):
            effective = run("docker", "context", "inspect", os.environ["DOCKER_CONTEXT"], "--format",
                            "{{.Endpoints.docker.Host}}", capture_output=True, text=True).stdout.strip()
            if not effective.startswith("unix:///"):
                raise ValueError("Private state transfer requires a local Docker context")
        (export_state if args.action == "export" else import_state)(compose, args.snapshot)
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError, sqlite3.Error) as error:
        parser.exit(1, f"Transfer stopped: {error}\n")
    print(f"{args.action} complete for {args.project}")


if __name__ == "__main__":
    main()
