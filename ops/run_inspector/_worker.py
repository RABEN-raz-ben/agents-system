"""Private, resource-limited subprocess. stdout is a bounded binary channel."""

import json
import os
from pathlib import Path
import re
import resource
import signal
import sqlite3
import struct
import subprocess
import sys
from datetime import datetime, timezone

from .common import InspectorError, OUTPUT_LIMIT

ROOT = Path(__file__).resolve().parents[2]


def tool_revision():
    """Git only inspects the installed tool's own path, before opening any input."""
    if not (ROOT / ".git").exists():
        return None, "unknown"
    command = [
        "git", "--no-optional-locks", "-c", "core.fsmonitor=false",
        "-c", "core.untrackedCache=false", "status", "--porcelain=v2", "--branch",
        "--no-ahead-behind", "-z", "--untracked-files=all", "--no-renames",
        "--ignore-submodules=all", "--", "ops/run_inspector",
    ]
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, check=True, timeout=1,
                                env={"PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                                     "HOME": "/nonexistent", "GIT_CONFIG_GLOBAL": "/dev/null",
                                     "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.SubprocessError):
        return None, "unknown"
    records = result.stdout.split(b"\x00")
    revision = next((item[13:] for item in records if item.startswith(b"# branch.oid ")), b"")
    if not re.fullmatch(b"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        return None, "unknown"
    dirty = any(item and not item.startswith(b"# ") for item in records)
    return revision.decode("ascii"), "modified" if dirty else "clean"


def bounded(value):
    if len(value) > OUTPUT_LIMIT:
        raise InspectorError("Report exceeds the 4 MiB output limit.")
    return value


def encode(value):
    return bounded(json.dumps(value, ensure_ascii=False, allow_nan=False,
                              separators=(",", ":")).encode("utf-8") + b"\n")


def run(args):
    from .archive import Archive
    from .analysis import analyze
    from .report import guidance_text, render_html

    sha, tree = tool_revision() if args["command"] == "inspect" else (None, "unknown")
    with Archive(args["archive"]) as archive:
        if args["command"] == "runs":
            runs = archive.list_runs(args["project"])
            return encode({"snapshot": True, "project": args["project"], "limit": 20,
                           "has_more": archive.list_was_truncated, "runs": runs}), b""
        run_record, events = archive.read_run(args["project"], args["run"])
        digest = archive.digest
        schema = archive.schema
    report = {
        "version": 1, "snapshot": True,
        "provenance": {
            "source": "relay-archive-database", "archive_format": 1, "schema": schema,
            "adapter_version": 1, "digest_member": "workbench.sqlite3", "archive_sha256": digest,
            "project": run_record["project"], "conversation": run_record["conversation"],
            "run_id": run_record["id"], "tool_code_sha": sha, "tool_tree": tree,
            "run_code_sha": args["run_sha"],
            "run_code_sha_source": "operator" if args["run_sha"] else None,
            "captured_at": args["captured_at"],
            "captured_at_source": "operator" if args["captured_at"] else None,
            "analyzed_at": datetime.now(timezone.utc).isoformat(),
        },
        **analyze(run_record, events),
    }
    report["guidance"] = guidance_text(report, args["lang"])
    return encode(report), bounded(render_html(report, args["lang"]).encode("utf-8"))


def main():
    try:
        for kind, maximum in ((resource.RLIMIT_CPU, 5), (resource.RLIMIT_AS, 384 * 1024**2),
                              (resource.RLIMIT_CORE, 0)):
            _, hard = resource.getrlimit(kind)
            limit = maximum if hard == resource.RLIM_INFINITY else min(maximum, hard)
            resource.setrlimit(kind, (limit, limit))
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
        # Arguments originate in the CLI parser; reading files and SQL happens only here.
        args = json.loads(sys.argv[1])
        body, html = run(args)
        stream = sys.stdout.buffer
        stream.write(struct.pack("!I", len(body)))
        stream.write(body)
        stream.write(html)
        return 0
    except InspectorError as exc:
        print(f"Inspector: {exc}", file=sys.stderr)
    except MemoryError:
        print("Inspector: memory limit exceeded.", file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError, OverflowError, RecursionError, UnicodeError):
        print("Inspector: invalid or inaccessible archive component.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
