"""Move Relay application state between a stopped Compose project and a verified archive."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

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
        path.mkdir(mode=0o700)
        try:
            os.replace(snapshot, path)
        except BaseException:
            path.rmdir()
            raise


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
        archive.restore(path, state)
        # Build our own tar from the verified private tree. Only these two members enter /data.
        with tarfile.open(fileobj=stream, mode="w") as tar:
            for member in (archive.DATABASE, "workspace"):
                tar.add(state / member, arcname=member)
        stream.seek(0)
        run(*compose, "run", "--rm", "--no-deps", "--pull", "never", "-T", "app",
            "sh", "-ec", 'cd /data; test -z "$(ls -A)" || { echo "State volume is occupied" >&2; exit 1; }; '
            'umask 077; tar --no-same-owner --keep-old-files -xf -; test -r workbench.sqlite3 && test -d workspace',
            stdin=stream)


def main():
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
