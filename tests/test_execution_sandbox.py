"""Offline policy checks with synthetic subprocess and OCI transport responses."""

import errno
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from execution.sandbox import ContainerSandbox, SandboxError, _bounded_process, _READ_ARTIFACT


_IMAGE = "sha256:" + "a" * 64


class SandboxPolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.endpoint = self.root / "engine.sock"
        with patch.object(shutil, "which", return_value="/usr/bin/docker"):
            self.sandbox = ContainerSandbox(image=_IMAGE, socket_path=str(self.endpoint))

    def assert_sandbox_error(self, code, callback, *args, **kwargs):
        with self.assertRaises(SandboxError) as error:
            callback(*args, **kwargs)
        self.assertEqual(error.exception.code, code)

    def test_rejects_unapproved_commands_and_unbounded_inputs_before_launch(self):
        with patch.object(self.sandbox, "_preflight") as preflight:
            for untrusted in (("sh", "-c", "printf marker"), ("python", "-c", "print(1)"),
                              ("node", "-e", "console.log(1)"), ("npm", "install", "package"),
                              ("python", "/var/relay.py"), ("node", "--check", "../outside.js"),
                              ("python", "bad\udcff.py"), ("python", "--version", "x" * 14000),
                              ("docker", "info"), ("git", "push")):
                self.assert_sandbox_error("invalid_command", self.sandbox.run, {}, untrusted)
            for files in ({"../outside.txt": b"x"}, {"/absolute.txt": b"x"}, {".env": b"x"},
                          {"tree/.git/config": b"x"}, {"a": b"file", "a/b": b"file"},
                          {"a": b"x" * 1048577}, {".relay-wheels/x.whl": b"x"}):
                self.assert_sandbox_error("invalid_snapshot", self.sandbox.run, files, ("python", "--version"))
            self.assert_sandbox_error("invalid_command", self.sandbox.run, {}, ("python", "--version"), timeout=91)
            self.assert_sandbox_error("invalid_command", self.sandbox.run, {}, ("node", "--version"),
                                      wheels={"test.whl": b"wheel"})
            preflight.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "requires local Git")
    def test_complete_tree_driver_checks_git_identity_and_compact_unittest_result(self):
        import hashlib
        from execution.pinned_checkout import _tree_hash
        from execution import checkout_check_driver
        path = "test_sample.py"
        source = b"import unittest\nclass T(unittest.TestCase):\n    def test_result(self):\n        self.assertEqual(3, 3)\n"
        blob = hashlib.sha1(b"blob " + str(len(source)).encode() + b"\0" + source).hexdigest()
        expected = _tree_hash({path: ("100644", blob)})
        driver = Path(checkout_check_driver.__file__).read_text()
        for tree, required in ((expected, "Ran 1 test"), ("0" * 40, "differs from the approved Git tree")):
            with tempfile.TemporaryDirectory(dir=self.root) as scratch:
                (Path(scratch) / path).write_bytes(source)
                result = subprocess.run([sys.executable, "-I", "-B", "-c", driver, "discover", tree],
                                        cwd=scratch, capture_output=True, text=True, timeout=10,
                                        env={"HOME": scratch, "PATH": os.defpath})
            self.assertIn(required, result.stderr)
            self.assertEqual(result.returncode == 0, tree == expected)

    def test_registered_full_tree_keeps_small_terminal_caps_and_rejects_unapproved_commands(self):
        with patch.object(self.sandbox, "_run") as run:
            self.sandbox.run_registered_checkout({}, "relay-integration", batches=[], executables=set(),
                                                 tree="1" * 40, cancel=None)
            self.assertEqual(run.call_args.kwargs["timeout"], 300)
            self.assertTrue(run.call_args.kwargs["registered"])
            self.assert_sandbox_error("invalid_command", self.sandbox.run_registered_checkout, {}, "sh",
                                      batches=[], executables=set(), tree="1" * 40, cancel=None)
            self.assertEqual(run.call_count, 1)

    def test_create_policy_has_fixed_bounds_and_never_passes_host_mounts(self):
        command = self.sandbox._container_args("relay-exec-fixture", 35)
        for flag in ("--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
                     "--security-opt=no-new-privileges", "--cgroupns=private", "--cpus=1",
                     "--memory", "--memory-swap", "--pids-limit", "--log-driver=none", "--rm"):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index("--user") + 1], "65532:65532")
        self.assertNotIn("--privileged", command)
        self.assertNotIn("--volume", command)
        self.assertNotIn("--device", command)
        self.assertNotIn("--publish", command)
        self.assertNotIn("/var/run/docker.sock", " ".join(command))
        self.assertIn(_IMAGE, command)

    def test_oci_inspection_blocks_unexpected_host_mount_before_start(self):
        answer = json.dumps([{"Config": {"Env": []}, "Mounts": [{"Type": "bind", "Destination": "/workspace"}],
                              "HostConfig": {"Privileged": False, "NetworkMode": "none", "ReadonlyRootfs": True}}])
        with patch.object(self.sandbox, "_preflight", return_value=[]), patch.object(
            self.sandbox, "_cli", side_effect=[(0, b"created", b""), (0, answer.encode(), b""), (0, b"removed", b"")]
        ) as cli:
            self.assert_sandbox_error("sandbox_unavailable", self.sandbox.run, {}, ("python", "--version"))
        phases = [call.args[1][0] for call in cli.call_args_list]
        self.assertEqual(phases, ["create", "container", "rm"])

    def test_clean_environment_and_teardown_when_exec_hits_output_limit(self):
        ambient = "runtime-fixture-" + secrets.token_hex(10)
        inspected = json.dumps([{"Config": {"Env": []}, "Mounts": [], "HostConfig": {
            "Privileged": False, "NetworkMode": "none", "ReadonlyRootfs": True, "Binds": None,
        }}]).encode()
        steps = []

        def fake_cli(env, args, deadline, cancel=None, **kwargs):
            self.assertNotIn("DOCKER_HOST", env)
            self.assertNotIn("HTTP_PROXY", env)
            self.assertNotIn(ambient, str(env))
            steps.append(args[0])
            if args[:2] == ("container", "inspect"):
                return 0, inspected, b""
            if args[0] == "exec" and args[1] != "-i":
                raise SandboxError("sandbox_output_limit", "test output limit")
            return 0, b"", b""

        with patch.dict(os.environ, {"DOCKER_HOST": "tcp://outside.invalid", "HTTP_PROXY": ambient}), patch.object(
            self.sandbox, "_preflight", return_value=[],
        ), patch.object(self.sandbox, "_cli", side_effect=fake_cli):
            self.assert_sandbox_error("sandbox_output_limit", self.sandbox.run, {}, ("python", "--version"))
        self.assertEqual(steps, ["create", "container", "start", "exec", "exec", "rm"])

    def test_dynamic_browser_backend_uses_fixed_distinct_user_before_controller(self):
        inspected = json.dumps([{"Config": {"Env": []}, "Mounts": [], "HostConfig": {
            "Privileged": False, "NetworkMode": "none", "ReadonlyRootfs": True,
        }}]).encode()
        observed = []

        def fake_cli(env, args, deadline, cancel=None, **kwargs):
            if args[0] == "create":
                self.assertIn("65532:65532", args)
                self.assertTrue(any("mode=0755,uid=65532" in arg for arg in args))
            if args[:2] == ("container", "inspect"):
                return 0, b"true\n" if "--format" in args else inspected, b""
            if args[:2] == ("exec", "--detach"):
                self.assertEqual(args[2:4], ("--user", "65533:65533"))
                self.assertEqual(args[-3:], ("python", "app.py", "65533"))
                observed.append("backend")
            if args[-1] == "attach-isolated-server":
                self.assertNotIn("--user", args)
                observed.append("browser")
                return 0, b'{"passed":false,"screenshot":false}', b""
            if args[:2] == ("exec", "--user"):
                self.assertEqual(args[2], "65533:65533")
                self.assertEqual(args[-3:], ("/tmp/relay-app", "startup.log", "8192"))
                observed.append("diagnostics")
                return 0, b"RuntimeError: synthetic backend failure\n", b""
            return 0, b"", b""

        with patch.object(self.sandbox, "_preflight", return_value=[]), patch.object(self.sandbox, "_cli", side_effect=fake_cli):
            result = self.sandbox.run({"app.py": b"print('fixture')"},
                                      ("browser", '{"server":"python","entry":"app.py"}'),
                                      artifacts=("preview.png",))
        self.assertEqual(result.artifacts, {})
        self.assertIn("untrusted", result.stderr)
        self.assertIn("RuntimeError: synthetic backend failure", result.stderr)
        self.assertEqual(observed, ["backend", "browser", "diagnostics"])

    def test_backend_diagnostics_respect_remaining_output_and_reject_unsafe_reader(self):
        deadline = time.monotonic() + 2
        with patch.object(self.sandbox, "_cli", return_value=(0, b"discarded-keep", b"")) as cli:
            result = self.sandbox._backend_diagnostics({}, "sandbox-id", deadline, None, 52)
            self.assertLessEqual(len(result), 52)
            self.assertTrue(result.endswith(b"keep"))
            self.assertNotIn(b"discarded-keep", result)
            self.assertLessEqual(cli.call_args.kwargs["limit"], 8192 + 512)
        with patch.object(self.sandbox, "_cli", return_value=(1, b"not a verified file", b"error")):
            self.assertEqual(self.sandbox._backend_diagnostics({}, "sandbox-id", deadline, None, 1024), b"")

    def test_artifact_reader_never_follows_links_or_open_special_files(self):
        (self.root / "normal.bin").write_bytes(b"expected")
        (self.root / "alias").symlink_to(self.root / "normal.bin")
        (self.root / "directory").symlink_to(self.root, target_is_directory=True)
        def execute(path):
            return subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", _READ_ARTIFACT, str(self.root), path, "16"],
                timeout=2, capture_output=True, check=False,
            )

        self.assertEqual(execute("normal.bin").stdout, b"expected")
        for path in ("alias", "directory/normal.bin"):
            self.assertNotEqual(execute(path).returncode, 0)

        try:
            os.mkfifo(self.root / "pipe", 0o600)
        except OSError as exc:
            if exc.errno not in {errno.EPERM, errno.ENOSYS}:
                raise
        else:
            self.assertNotEqual(execute("pipe").returncode, 0)


class BoundedSubprocessTests(unittest.TestCase):
    def test_collects_input_and_both_output_streams(self):
        command = (sys.executable, "-I", "-c",
                   "import sys; data=sys.stdin.buffer.read(); print(len(data)); print('stderr', file=sys.stderr)")
        result = _bounded_process(command, os.environ.copy(), time.monotonic() + 3, None, b"x" * 200000, 32)
        self.assertEqual(result, (0, b"200000\n", b"stderr\n"))

    def test_output_timeout_and_cancel_are_distinct(self):
        tests = (
            ("import sys; print('x' * 10000, file=sys.stderr)", 2, None, "sandbox_output_limit"),
            ("import time; time.sleep(5)", 0.2, None, "sandbox_timeout"),
            ("import time; time.sleep(5)", 2, threading.Event(), "sandbox_cancelled"),
        )
        for code, after, signal, expected in tests:
            with self.subTest(expected=expected), self.assertRaises(SandboxError) as error:
                if signal is not None:
                    timer = threading.Timer(0.15, signal.set)
                    self.addCleanup(timer.cancel)
                    timer.start()
                _bounded_process((sys.executable, "-I", "-c", code), os.environ.copy(),
                                 time.monotonic() + after, signal, None, 128)
            self.assertEqual(error.exception.code, expected)


if __name__ == "__main__":
    unittest.main()
