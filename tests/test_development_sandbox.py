"""Fixed development checks and wheel isolation through a synthetic OCI transport."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import socket
import unittest
from unittest.mock import patch

from execution.browser import BrowserCheck, check_browser
from execution.browser_driver import BROWSER_DRIVER
from execution.development_driver import check_html, lint_python
from execution.sandbox import (
    ContainerSandbox, SandboxError, SandboxResult, _BACKEND_LAUNCH, _BROWSER_EVIDENCE, _DEPENDENCY_TARGET,
    _FINISH_INSTALL, _SEED, _WHEEL_INPUT,
)


IMAGE = "sha256:" + "b" * 64
IMAGE_ENV = ["LANG=C.UTF-8", "HOME=/tmp"]
WHEEL = {"sample-1-py3-none-any.whl": b"synthetic OCI payload"}
BUILD = ("python", "-m", "compileall", "-q", ".")


class DevelopmentSandboxTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="relay-test-", dir="/tmp")))
        endpoint = root / "docker.sock"
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(str(endpoint))
        with patch("execution.sandbox.shutil.which", return_value="/usr/bin/docker"):
            self.sandbox = ContainerSandbox(image=IMAGE, socket_path=str(endpoint))
        self.calls = []
        self.container_env = list(IMAGE_ENV)
        self.info = {"SecurityOptions": ["name=rootless", "name=seccomp,profile=builtin"], "CgroupVersion": "2",
                     "OSType": "linux", **dict.fromkeys(("MemoryLimit", "SwapLimit", "CpuCfsQuota", "PidsLimit"), True)}
        self.seed_exit = self.install_exit = self.work_exit = 0
        self.enterContext(patch.object(self.sandbox, "_cli", side_effect=self.transport))

    def transport(self, env, args, deadline, cancel=None, **kwargs):
        self.calls.append(args)
        self.assertEqual(set(env), {"DOCKER_CONFIG", "HOME", "LANG", "LC_ALL", "PATH"} |
                         ({"XDG_RUNTIME_DIR"} if "XDG_RUNTIME_DIR" in env else set()))
        self.assertEqual(env["DOCKER_CONFIG"], env["HOME"])
        self.assertEqual(json.loads((Path(env["DOCKER_CONFIG"]) / "config.json").read_text()), {"auths": {}, "proxies": {}})
        if args[0] == "info":
            return 0, json.dumps(self.info).encode(), b""
        if args[:2] == ("image", "inspect"):
            return 0, json.dumps([{"Id": IMAGE, "Config": {"Env": IMAGE_ENV}}]).encode(), b""
        if args[:2] == ("container", "inspect"):
            if "--format" in args:
                return 0, b"true\n", b""
            record = {"Config": {"Env": self.container_env}, "Mounts": [],
                      "HostConfig": {"Privileged": False, "NetworkMode": "none", "ReadonlyRootfs": True}}
            return 0, json.dumps([record]).encode(), b""
        if _SEED in args:
            return self.seed_exit, b"", b""
        if "pip" in args:
            return self.install_exit, b"private installer detail", b"private installer detail"
        if "attach-isolated-server" in args:
            return 0, b'{"passed": true, "screenshot": false}', b""
        if args[0] == "exec" and "compileall" in args:
            return self.work_exit, b"", b"synthetic syntax error" if self.work_exit else b""
        return 0, b"", b""

    def run_build(self):
        return self.sandbox.run_development({"unit.py": b"value = 1\n"}, BUILD, wheels=WHEEL)

    def test_only_fixed_checks_are_available_with_image_tools_and_no_package_hooks(self):
        allowed = {
            BUILD: "compileall", ("python", "-m", "unittest", "discover", "-s", "test"): "unittest",
            ("python", "-m", "unittest", "discover", "-s", "tests"): "unittest", ("dev-lint-py",): "lint",
            ("node", "--test", "checks.test.js"): "--test", ("tsc", "--noEmit"): "--noEmit",
            ("dev-check-html", "index.html"): "html", ("node", "--check", "main.mjs"): "--check",
        }
        for argv, marker in allowed.items():
            with self.subTest(argv=argv):
                command = self.sandbox._development_command(argv)
                self.assertIn(marker, command)
                if command[0] == "python3":
                    self.assertEqual(command[1:4], ("-I", "-S", "-B"))
        lint = self.sandbox._development_command(("dev-lint-js", "main.js"))
        self.assertTrue({"--no-eslintrc", "--no-inline-config", "--no-ignore", "--rule"} <= set(lint))
        for argv in (("npm", "test"), ("npm", "run", "build"), ("pip", "install"),
                     ("python", "app.py"), ("node", "main.js"), ("sh",), ("node", "--test", "../other.js"),
                     ("dev-lint-js", "--config.js"), ("tsc", "--build")):
            with self.subTest(argv=argv), self.assertRaises(SandboxError):
                self.sandbox.run_development({}, argv)
        self.assertEqual(self.calls, [])

    def test_install_cleans_archives_before_work_and_suppresses_installer_transcripts(self):
        with patch.dict(os.environ, {"DOCKER_CONFIG": "/unrelated", "HTTP_PROXY": "synthetic-proxy",
                                     "MODEL_API_KEY": "synthetic-secret"}):
            result = self.run_build()
        self.assertEqual(result.exit_code, 0)
        self.assertNotIn("private installer", result.stdout + result.stderr)
        installer, = [call for call in self.calls if "pip" in call]
        self.assertEqual(installer[installer.index("python3"):], (
            "python3", "-I", "-m", "pip", "--isolated", "install", "--no-index", "--no-deps", "--no-cache-dir",
            "--only-binary=:all:", "--no-compile", "--target", _DEPENDENCY_TARGET, "--", _WHEEL_INPUT + "/" + next(iter(WHEEL)),
        ))
        self.assertIn("PIP_CONFIG_FILE=/dev/null", installer)
        self.assertFalse(any(arg.startswith("PYTHONPATH=") for arg in installer))
        prepare, = [c for c in self.calls if _FINISH_INSTALL in c]
        work, = [c for c in self.calls if "compileall" in c]
        self.assertLess(self.calls.index(installer), self.calls.index(prepare))
        self.assertLess(self.calls.index(prepare), self.calls.index(work))
        self.assertEqual(self.calls[-1][:3], ("rm", "--force", "--volumes"))

    def test_unsupported_resources_or_unexpected_runtime_environment_refuse_before_code(self):
        self.info["MemoryLimit"] = False
        with self.assertRaisesRegex(SandboxError, "cgroup"):
            self.run_build()
        self.assertEqual([call[0] for call in self.calls], ["info"])
        self.info["MemoryLimit"] = True
        self.calls.clear()
        self.container_env.append("HTTPS_PROXY=synthetic")
        with self.assertRaisesRegex(SandboxError, "unsafe sandbox"):
            self.run_build()
        self.assertEqual(self.calls[-1][0], "rm")
        self.assertNotIn("start", [call[0] for call in self.calls])

    def test_resource_staging_install_and_work_failures_remove_the_single_use_container(self):
        self.seed_exit = 1
        with self.assertRaisesRegex(SandboxError, "isolation check"):
            self.run_build()
        self.assertEqual(self.calls[-1][0], "rm")
        self.assertFalse(any("pip" in call for call in self.calls))
        self.seed_exit, self.install_exit = 0, 2
        self.calls.clear()
        failed = self.run_build()
        self.assertEqual((failed.exit_code, failed.stdout, failed.stderr), (2, "", "Offline wheel installation failed"))
        self.assertEqual(failed.failure_stage, "dependency_install")
        self.assertFalse(any("compileall" in call for call in self.calls))
        self.assertEqual(self.calls[-1][:3], ("rm", "--force", "--volumes"))
        self.install_exit, self.work_exit = 0, 7
        self.calls.clear()
        failed = self.run_build()
        self.assertEqual((failed.exit_code, failed.stderr, failed.artifacts), (7, "synthetic syntax error", {}))
        self.assertIsNone(failed.failure_stage)
        self.assertEqual(self.calls[-1][:3], ("rm", "--force", "--volumes"))

    def test_backend_uses_distinct_uid_and_only_sealed_dependency_directory(self):
        result = self.sandbox.run_development({"app.py": b"# fixture"}, (
            "browser", '{"server":"python","entry":"app.py"}'), wheels=WHEEL)
        self.assertEqual(result.exit_code, 0)
        backend, = [c for c in self.calls if _BACKEND_LAUNCH in c]
        self.assertIn("65533:65533", backend)
        self.assertIn("PYTHONPATH=" + _DEPENDENCY_TARGET, backend)
        self.assertFalse(any(arg.startswith(_WHEEL_INPUT) for arg in backend))
        self.assertEqual(Path(_BROWSER_EVIDENCE).parent, Path(_WHEEL_INPUT).parent)
        self.assertIn(_BROWSER_EVIDENCE, BROWSER_DRIVER)
        self.assertIn("control.mkdir(mode=0o700)", _SEED)
        self.assertLess(next(i for i, c in enumerate(self.calls) if _FINISH_INSTALL in c), self.calls.index(backend))

    def test_browser_receipt_labels_installer_failure_only_from_trusted_stage(self):
        check = BrowserCheck(server="python", entry="app.py")
        self.install_exit = 2
        receipt, screenshot = check_browser(self.sandbox, {"app.py": b"# fixture"}, check, wheels=WHEEL)
        self.assertIsNone(screenshot)
        self.assertFalse(receipt["passed"])
        self.assertEqual(receipt["error"], "dependency_install_failed")
        self.assertNotIn("private installer detail", str(receipt))
        self.assertFalse(any(_BACKEND_LAUNCH in call for call in self.calls))
        noisy_program = SandboxResult(1, "private application content", "dependency_install_failed", {}, 3)
        with patch.object(self.sandbox, "run", return_value=noisy_program):
            receipt, screenshot = check_browser(self.sandbox, {}, check)
        self.assertEqual(receipt["error"], "browser_sandbox_failed")
        self.assertNotIn("private application content", str(receipt))

    def test_trusted_validators_only_parse_static_input(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        page = root / "index.html"
        page.write_text("<!doctype html><html><head><title>Title</title></head>"
                        "<body><svg><title>Icon</title></svg></body></html>")
        check_html(page)
        page.write_text("<html><body></body></html>")
        with self.assertRaises(SystemExit):
            check_html(page)
        source = root / "sample.py"
        source.write_text("raise RuntimeError('This fixture must only be parsed')\n")
        lint_python(root)
        for invalid in ("value = 1   \n", "if (:\n"):
            source.write_text(invalid)
            with self.subTest(source=invalid), self.assertRaises(SystemExit):
                lint_python(root)


if __name__ == "__main__":
    unittest.main()
