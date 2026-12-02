"""Observe the normal CLI and child processes on Linux using disposable Relay state."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ops.run_inspector.measure import ROOT, clean_environment, generate_archive, inspect_command


# A private output directory is the sole writable fixture location. Inspect failed
# write attempts as well as successes: final checksums alone miss transient writes.
OPEN = {"open", "openat", "openat2", "creat"}
PATH_CHANGES = {
    "mkdir", "mkdirat", "rmdir", "unlink", "unlinkat", "rename", "renameat", "renameat2",
    "link", "linkat", "symlink", "symlinkat", "chmod", "fchmodat", "truncate",
    "chown", "lchown", "fchownat", "utime", "utimes", "utimensat", "mknod", "mknodat",
}
FD_CHANGES = {"write", "writev", "pwrite64", "pwritev", "pwritev2", "fchmod", "ftruncate", "fallocate"}
OBSERVED = OPEN | PATH_CHANGES | FD_CHANGES | {"mmap"}
TRACE = ",".join(sorted(OBSERVED | {"%network"}))
DIR_PATH = re.compile(r'(?:AT_FDCWD|\d+)<(/[^>]*)>, "([^"]+)"')


def trace(command, directory, *, empty_home=False):
    environment = clean_environment(directory)
    if empty_home:
        del environment["HOME"]
    prefix = directory / "syscall"
    result = subprocess.run(["strace", "-ff", "-qq", "-yy", "-s", "256", "-e", "trace=" + TRACE,
                             "-o", str(prefix), *command], cwd=ROOT, env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=18)
    trace_files = sorted(directory.glob("syscall.*"))
    if not trace_files:
        raise AssertionError("strace did not produce evidence")
    return result, [line for path in trace_files for line in path.read_text().splitlines()]


def unexpected_syscalls(lines, writable):
    problems = []
    for line in lines:
        if line.startswith(("--- ", "+++ ")):
            continue
        name, _, args = line.partition("(")
        if name not in OBSERVED:
            # Every syscall outside the enumerated file set came from %network.
            problems.append(("network", name))
            continue
        if name in OPEN and name != "creat" and not re.search(r'O_(WRONLY|RDWR|CREAT|TRUNC|TMPFILE)', args):
            continue
        if name == "mmap":
            if "PROT_WRITE" not in args or "MAP_SHARED" not in args or "MAP_ANONYMOUS" in args:
                continue
            paths = re.findall(r'\d+<(/[^>]+)>', args)
        elif name in FD_CHANGES:
            fd = re.match(r'\d+<([^>]+)>', args)
            if fd and (fd[1].startswith("pipe:") or fd[1] == "/dev/null"):
                continue
            paths = [fd[1]] if fd else []
        else:
            # All CLI test paths have ASCII names. Resolve relative *at paths against
            # the descriptor reported by the kernel, including both sides of rename.
            paths = [str(Path(base) / member) for base, member in DIR_PATH.findall(args)]
            rest = DIR_PATH.sub("", args)
            paths.extend(re.findall(r'"([^"]+)"', rest))
        if name in OPEN and paths == ["/dev/null"]:
            continue
        if not paths or any(not Path(os.path.abspath(ROOT / p)).is_relative_to(writable) for p in paths):
            problems.append(("file", name))
    return problems


def tree_signature(root):
    signature = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            with path.open("rb") as stream:
                signature[str(path.relative_to(root))] = (path.stat().st_mode,
                                                           hashlib.file_digest(stream, "sha256").hexdigest())
        else:
            signature[str(path.relative_to(root))] = (path.stat().st_mode, None)
    return signature


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="inspector-boundary-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.writable = self.root / "reports"
        self.writable.mkdir(mode=0o700)
        self.archive, self.run_id = generate_archive(self.root, 8)

    def invoke(self, target):
        return subprocess.run(inspect_command(self.archive, self.run_id, target), cwd=ROOT,
                              env=clean_environment(self.root), capture_output=True, timeout=15)

    def test_existing_paths_and_source_subdirectory_are_preserved(self):
        old = self.writable / "old"
        old.mkdir()
        (old / "saved").write_text("operator-owned")
        linked = self.root / "linked"
        linked.symlink_to(old, target_is_directory=True)
        for output in (old, linked / "report", self.archive / "subreport", self.archive / "workspace/report"):
            with self.subTest(output=output):
                before = tree_signature(self.archive)
                result = self.invoke(output)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(tree_signature(self.archive), before)
                self.assertEqual(sorted(p.name for p in old.iterdir()), ["saved"])
                self.assertEqual((old / "saved").read_text(), "operator-owned")

    def test_cli_and_error_path_have_no_egress_or_writes_outside_report_parent(self):
        self.assertIsNotNone(shutil.which("strace"), "Linux tracing gate requires strace")
        # Calibration catches a socket creation without transmitting or sending a
        # packet. The file is ours and lives strictly inside this temporary fixture.
        probe = self.root / "trace-control"
        probe.mkdir()
        sample = [
            sys.executable, "-B", "-c",
            "import pathlib,socket,sys; socket.socket().close(); pathlib.Path(sys.argv[1]).write_bytes(b'x')",
            str(probe / "scratch"),
        ]
        control, records = trace(sample, probe)
        self.assertEqual(control.returncode, 0, control.stderr)
        violations = unexpected_syscalls(records, self.writable)
        self.assertIn(("network", "socket"), violations)
        self.assertIn(("file", "openat"), violations)

        before = tree_signature(self.archive)
        output = self.writable / "complete"
        for expected_success in (True, False):
            tracedir = self.root / ("success" if expected_success else "invalid")
            tracedir.mkdir()
            command = inspect_command(self.archive, self.run_id, output)
            if not expected_success:
                command[command.index("--run") + 1] = "0" * 32
                command[-1] = str(self.writable / "error")
            result, records = trace(command, tracedir)
            self.assertEqual(result.returncode == 0, expected_success, result.stderr)
            self.assertEqual(unexpected_syscalls(records, self.writable), [])
            self.assertEqual(tree_signature(self.archive), before)
        self.assertFalse((self.writable / "error").exists())
        self.assertEqual(sorted(p.name for p in output.iterdir()), ["report.html", "report.json"])

    def test_runs_without_home_uses_no_sockets_or_writable_files(self):
        self.assertIsNotNone(shutil.which("strace"), "Linux tracing gate requires strace")
        command = [sys.executable, "-S", "-B", "-m", "ops.run_inspector", "runs",
                   "--archive", str(self.archive), "--project", "inspector-measure"]
        result, records = trace(command, self.root, empty_home=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Nothing under this nonexistent path can legitimately be written.
        self.assertEqual(unexpected_syscalls(records, self.root / "unused"), [])
