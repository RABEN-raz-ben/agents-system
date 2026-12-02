"""Measure the offline CLI on public synthetic events saved by Relay's own store."""

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from memory.store import Store
from scripts.archive import DATABASE, backup


ROOT = Path(__file__).resolve().parents[2]
PROJECT = "inspector-measure"
MIB = 1024 * 1024


def generate_archive(root, event_count):
    """Create disposable stopped Relay state and publish its native archive."""
    if event_count < 4:
        raise ValueError("At least four lifecycle events are required")
    state = root / "producer"
    state.mkdir(mode=0o700)
    (state / "workspace").mkdir(mode=0o700)
    with closing(Store(state / DATABASE)) as store:
        chats = store.conversations
        chats.create_project(PROJECT, "Synthetic measurement", actor="operator")
        chat = chats.create_conversation(PROJECT, "Scaling fixture", actor="operator")["id"]
        run = chats.create_run(PROJECT, chat, "Public synthetic request", "direct",
                               event_count * 4, actor="operator")["id"]
        chats.start(run)
        calls = 0
        # Use the same mixture at both sizes. Every fourth entry is a returned Mock
        # call. The other entries represent progress and streamed answer fragments.
        for index in range(event_count - 4):
            phase = index % 4
            if phase == 0:
                chats.event(run, "model.call", {
                    "node_id": "answer", "agent": "manager", "provider": "mock",
                    "model": "mock", "simulated": True, "estimated": False,
                    "input_tokens": 3, "output_tokens": 1, "latency_ms": 2,
                    "cost_usd": 0, "attempt": 1, "capability": "conversation",
                })
                calls += 1
            elif phase == 1:
                chats.event(run, "run.stage", {"stage": "verify"})
            else:
                chats.event(run, "answer_delta", {"text": "synthetic-only-fragment"})
        chats.finish(run, "completed", result={"answer": "Synthetic output", "simulated": True},
                     usage={"calls": calls, "input_tokens": calls * 3, "output_tokens": calls,
                            "total_tokens": calls * 4, "uncertain_calls": 0, "cost_usd": 0})
    archive = root / "archive"
    backup(state, archive)
    return archive, run


def inspect_command(archive, run, out):
    return [sys.executable, "-B", "-m", "ops.run_inspector", "inspect", "--archive", str(archive),
            "--project", PROJECT, "--run", run, "--out", str(out)]


def clean_environment(scratch):
    # Give startup an empty, private home so CPython need not ask the OS name service.
    return {"PATH": os.defpath, "TMPDIR": str(scratch), "HOME": str(scratch), "LC_ALL": "C.UTF-8"}


def measure_once(archive, run, output, expected_events):
    # wait4 returns usage for this individual invocation. A cumulative RUSAGE_CHILDREN
    # maximum could wrongly apply a previous process's peak RSS to this sample.
    command = inspect_command(archive, run, output)
    started = time.monotonic()
    with tempfile.TemporaryFile(dir=output.parent) as log:
        with subprocess.Popen(command, cwd=ROOT, env=clean_environment(output.parent),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log) as proc:
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            wall_seconds = time.monotonic() - started
            if proc.returncode:
                log.seek(0)
                message = log.read(512).decode("utf-8", "replace")
                raise RuntimeError(f"Inspector exited with {proc.returncode}: {message}")
    report = json.loads((output / "report.json").read_bytes())
    if len(report["timeline"]) != expected_events:
        raise ValueError("Timeline count disagrees with the number of stored events")
    expected_calls = (expected_events - 4 + 3) // 4
    expected = {"calls": expected_calls, "calls_with_latency_ms": expected_calls,
                "input_tokens": expected_calls * 3, "output_tokens": expected_calls,
                "total_tokens": expected_calls * 4, "cost_usd": 0}
    if any(report["metrics"][key]["value"] != value for key, value in expected.items()):
        raise ValueError("Inspector usage disagrees with the synthetic ledger")
    if report["findings"]:
        raise ValueError("Inspector diagnosed an incident in the healthy scaling fixture")
    fields = {"wall_seconds": round(wall_seconds, 4),
              "cpu_seconds": round(usage.ru_utime + usage.ru_stime, 4),
              "peak_rss_mib": round(usage.ru_maxrss / 1024, 3),
              "json_bytes": (output / "report.json").stat().st_size,
              "html_bytes": (output / "report.html").stat().st_size}
    if (wall_seconds > 10 or usage.ru_utime + usage.ru_stime > 5 or usage.ru_maxrss > 384 * 1024
            or max(fields["json_bytes"], fields["html_bytes"]) > 4 * MIB):
        raise ValueError(f"CLI exceeded its measurement budget: {fields}")
    return fields


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new private receipt file")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("Choose a new output file")
    sizes = []
    with tempfile.TemporaryDirectory(prefix="relay-inspector-measure-") as tmp:
        for count in (500, 5000):
            root = Path(tmp) / str(count)
            root.mkdir(mode=0o700)
            archive, run = generate_archive(root, count)
            samples = [measure_once(archive, run, root / f"report-{i}", count) for i in range(3)]
            summary = {key: {"median": statistics.median(row[key] for row in samples),
                             "max": max(row[key] for row in samples)} for key in samples[0]}
            sizes.append({"events": count, "archive_db_bytes": (archive / DATABASE).stat().st_size,
                          "samples": samples, "summary": summary})
    receipt = {"version": 1, "fixture": "synthetic_events_from_relay_store", "inference_used": False,
               "platform": sys.platform, "python": sys.version.split()[0], "sizes": sizes}
    with os.fdopen(os.open(args.out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as dest:
        json.dump(receipt, dest, indent=2)
        dest.write("\n")


if __name__ == "__main__":
    main()
