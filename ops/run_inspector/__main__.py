"""Read a Relay snapshot and publish an offline inspection report."""

import argparse
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import sys
from datetime import datetime, timezone

from .common import InspectorError, OUTPUT_LIMIT, WALL_SECONDS, open_directory


def sha(value):
    if not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", value):
        raise argparse.ArgumentTypeError("expected a full Git object ID")
    return value.lower()


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        pass
    raise argparse.ArgumentTypeError("expected an ISO 8601 timestamp with a timezone")


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("runs", help="list up to 20 captured conversation runs")
    inspect = sub.add_parser("inspect", help="write a local JSON and HTML report pair")
    for cmd in (listing, inspect):
        cmd.add_argument("--archive", type=Path, required=True, help="approved offline Relay archive")
        cmd.add_argument("--project", required=True)
    inspect.add_argument("--run", required=True, help="conversation run ID")
    inspect.add_argument("--out", type=Path, required=True, help="new directory under an existing parent")
    inspect.add_argument("--lang", choices=("he", "en"), default="he")
    inspect.add_argument("--run-sha", type=sha, help="operator-supplied Relay revision at execution")
    inspect.add_argument("--captured-at", type=timestamp, help="operator-supplied archive capture time")
    return parser.parse_args(argv)


def compute(args):
    # Start in the trusted package root with an explicit environment and absolute input path.
    payload = {k: v for k, v in vars(args).items() if k not in {"out", "archive"}}
    payload["archive"] = str(args.archive.absolute())
    worker = [sys.executable, "-B", "-S", "-m", "ops.run_inspector._worker", json.dumps(payload)]
    try:
        response = subprocess.run(worker, cwd=Path(__file__).resolve().parents[2], capture_output=True,
                                  env={"PATH": os.defpath, "LC_ALL": "C.UTF-8", "HOME": "/nonexistent"},
                                  stdin=subprocess.DEVNULL, timeout=WALL_SECONDS)
    except subprocess.TimeoutExpired:
        raise InspectorError("Inspector exceeded its 10-second wall-clock limit.") from None
    if response.returncode:
        if response.returncode < 0:
            raise InspectorError("Inspector worker stopped at a process resource limit.")
        msg = response.stderr.decode("utf-8", errors="replace").strip()
        if msg.startswith("Inspector: ") and "\n" not in msg and len(msg) <= 256:
            raise InspectorError(msg.removeprefix("Inspector: "))
        raise InspectorError("Inspector worker failed.")
    data = response.stdout
    if len(data) < 4:
        raise InspectorError("Incomplete inspector output.")
    size = struct.unpack_from("!I", data)[0]
    if not 0 < size <= OUTPUT_LIMIT or not 0 <= len(data) - 4 - size <= OUTPUT_LIMIT:
        raise InspectorError("Invalid inspector output size.")
    return data[4:4 + size], data[4 + size:]


def publish(parent, name, body, html):
    """Stage privately and atomically publish both files without replacing any entry."""
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise InspectorError("Atomic no-replace publication requires Linux renameat2.")
    stage = ".relay-inspector-" + secrets.token_hex(12)
    os.mkdir(stage, 0o700, dir_fd=parent)
    fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    created = []
    published = False
    try:
        for filename, content in (("report.json", body), ("report.html", html)):
            out = os.open(filename, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            created.append(filename)
            with os.fdopen(out, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        os.fsync(fd)
        # RENAME_NOREPLACE prevents concurrent runs from clobbering each other's reports.
        if rename(parent, os.fsencode(stage), parent, os.fsencode(name), 1):
            err = ctypes.get_errno()
            if err in (errno.EEXIST, errno.ENOTEMPTY):
                raise InspectorError("Output directory already exists.")
            raise InspectorError("Could not atomically publish the output directory.")
        published = True
    finally:
        try:
            if not published:
                for filename in created:
                    os.unlink(filename, dir_fd=fd)
                os.rmdir(stage, dir_fd=parent)
        finally:
            os.close(fd)


def inside_relay_state(parent, archive):
    """Refuse the source and recognizable Relay state roots, including via // aliases."""
    with open_directory(archive) as source:
        root = os.fstat(source)
        cursor = os.dup(parent)
        try:
            while True:
                here = os.fstat(cursor)
                if os.path.samestat(here, root):
                    return True
                for marker in ("workbench.sqlite3", ".instance.lock"):
                    try:
                        os.stat(marker, dir_fd=cursor, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    return True
                older = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=cursor)
                os.close(cursor)
                cursor = older
                if os.path.samestat(here, os.fstat(cursor)):
                    return False
        finally:
            os.close(cursor)


def main(argv=None):
    args = arguments(argv)
    try:
        if args.command == "runs":
            body, _ = compute(args)
            sys.stdout.buffer.write(body)
            return 0
        output = args.out.absolute()
        source = args.archive.absolute()
        if not output.name or ".." in output.parts or output.is_relative_to(source):
            raise InspectorError("Choose a new output directory outside the archive.")
        with open_directory(output.parent) as parent:
            if inside_relay_state(parent, source):
                raise InspectorError("Choose an output directory outside Relay archives and state.")
            try:
                os.stat(output.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise InspectorError("Output directory already exists.")
            body, html = compute(args)
            if not html:
                raise InspectorError("Incomplete inspector report pair.")
            publish(parent, output.name, body, html)
        return 0
    except InspectorError as exc:
        print(f"Inspector: {exc}", file=sys.stderr)
    except OSError:
        print("Inspector: Could not open or write the requested path.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
