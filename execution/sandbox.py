"""Host-only adapter for disposable, networkless OCI command jobs."""

from __future__ import annotations

import base64
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


_MAX_FILES = 256
_MAX_SNAPSHOT = 4 * 1024 * 1024
_MAX_FILE = 1024 * 1024
_MAX_CAPTURE = 64 * 1024
_MAX_BACKEND_LOG = 8 * 1024
_MAX_ARTIFACT = 2 * 1024 * 1024
_MAX_ARTIFACTS = 8
_MIB = 1024 * 1024
_WORKSPACE_MIB, _TMP_MIB = 24, 64
_UID = "65532"
_BACKEND_UID = "65533"
_BACKEND_SCRATCH = "/tmp/relay-app"
_BACKEND_LOG = "startup.log"
_BACKEND_LOG_HEADING = b"\n[Generated backend stdout/stderr, untrusted]\n"
_BROWSER_EVIDENCE = "/tmp/relay-controller/browser-evidence"
_WHEEL_INPUT = "/tmp/relay-controller/wheels"
_DEPENDENCY_TARGET = "/tmp/relay-installed"
_ENGINE_PATH = "/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin"
_PROFILES = {"python", "node", "browser", "web"}
_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}\Z")
_WHEEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{1,180}\.whl\Z")
_EXECUTABLES = {
    "python": "python3", "node": "node", "npm": "npm", "eslint": "eslint", "tsc": "tsc",
}
_SANDBOX_ENV = (
    "HOME=/tmp", "PATH=/usr/local/bin:/usr/bin:/bin", "LANG=C.UTF-8", "TERM=dumb",
    "PIP_CONFIG_FILE=/dev/null", "PIP_DISABLE_PIP_VERSION_CHECK=1", "npm_config_offline=true",
    "npm_config_audit=false", "npm_config_fund=false",
)
_SEED = r"""
import base64, json, os, socket, stat, sys
from pathlib import Path, PurePosixPath

memory, pids, uid, workspace_size, tmp_size, shared_source = map(int, sys.argv[1:])
if os.geteuid() != uid:
    raise SystemExit("unexpected execution user")
status = dict(line.rstrip().split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
if (int(status["CapEff"].strip(), 16) or status["NoNewPrivs"].strip() != "1"
        or status["Seccomp"].strip() != "2"):
    raise SystemExit("unexpected process privileges")
limits = Path("/sys/fs/cgroup")
quota, period = (limits / "cpu.max").read_text().split()
if quota == "max" or int(quota) > int(period):
    raise SystemExit("CPU quota unavailable")
for name, bound in (("memory.max", memory), ("pids.max", pids), ("memory.swap.max", 0)):
    value = (limits / name).read_text().strip()
    if value == "max" or int(value) > bound:
        raise SystemExit("resource quota unavailable")
mounts = {}
for line in Path("/proc/self/mountinfo").read_text().splitlines():
    fields = line.split()
    mounts[fields[4]] = (set(fields[5].split(",")), fields[fields.index("-") + 1])
if "ro" not in mounts["/"][0] or any(
    mounts[path][1] != "tmpfs" or not {"nosuid", "nodev", "noexec"} <= mounts[path][0]
    for path in ("/workspace", "/tmp")
):
    raise SystemExit("unsafe workspace mounts")
if not os.stat("/tmp").st_mode & stat.S_ISVTX:
    raise SystemExit("temporary workspace requires sticky permissions")
for path, bound in (("/workspace", workspace_size), ("/tmp", tmp_size), ("/dev/shm", tmp_size)):
    volume = os.statvfs(path)
    if volume.f_blocks * volume.f_frsize > bound:
        raise SystemExit("workspace quota unavailable")
if any(name != "lo" and int(Path("/sys/class/net", name, "flags").read_text(), 16) & 1
       for _, name in socket.if_nameindex()):
    raise SystemExit("unexpected active network interface")

# Reserve control paths before any project code runs. A browser backend has a separate UID.
control = Path("/tmp/relay-controller")
control.mkdir(mode=0o700)
wheel_dir = control / "wheels"
wheel_dir.mkdir(mode=0o700)
# A second UID may read source for a browser server. It cannot modify the tree.
os.umask(0o022 if shared_source else 0o077)
source = json.loads(sys.stdin.buffer.read(6 * 1024 * 1024 + 1))
if not isinstance(source, dict) or len(source) > 264:
    raise SystemExit("invalid workspace envelope")
total = 0
for name, payload in source.items():
    path = PurePosixPath(name)
    if path.is_absolute() or name != str(path) or any(part in (".", "..", "") for part in path.parts):
        raise SystemExit("invalid workspace entry")
    value = base64.b64decode(payload, validate=True)
    total += len(value)
    if total > 4 * 1024 * 1024 or len(value) > 1024 * 1024:
        raise SystemExit("workspace limit exceeded")
    target = wheel_dir / path.name if path.parts[0] == ".relay-wheels" else Path("/workspace", path)
    target.parent.mkdir(mode=0o755 if shared_source else 0o700, parents=True, exist_ok=True)
    with target.open("xb") as output:
        output.write(value)
"""
# This second seed runs only before project code. The broker streams checked Git
# objects into the same private tmpfs while the container limits still apply.
_STAGE_CHECKOUT = r"""
import base64, json, os, sys
from pathlib import Path, PurePosixPath

os.umask(0o077)
data = sys.stdin.buffer.read(2 * 1024 * 1024 + 1)
if len(data) > 2 * 1024 * 1024:
    raise SystemExit("oversized checkout batch")
files, executables = json.loads(data)
if not isinstance(files, dict) or len(files) > 160 or not isinstance(executables, list):
    raise SystemExit("invalid checkout batch")
for name, encoded in files.items():
    path = PurePosixPath(name)
    if (path.is_absolute() or name != str(path) or not path.parts
            or any(part in (".", "..", ".git", ".env", ".relay-wheels") for part in path.parts)):
        raise SystemExit("invalid checkout path")
    target = Path("/workspace", path)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with target.open("xb") as output:
        output.write(base64.b64decode(encoded, validate=True))
        if name in executables:
            os.fchmod(output.fileno(), 0o700)
"""
_FINISH_INSTALL = r"""
import os, shutil, stat, sys
from pathlib import Path

inputs, installed = map(Path, sys.argv[1:])
shutil.rmtree(inputs)
# Only regular files and directories enter the shared import tree. The backend
# can read them but cannot write or replace them. The original wheels are gone.
count = 0
for directory, names, files in os.walk(installed, topdown=False):
    count += len(names) + len(files)
    if count > 4096:
        raise SystemExit("installed dependency inventory exceeded its limit")
    for child in names + files:
        path = Path(directory, child)
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            path.chmod(0o555)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            path.chmod(0o444)
        else:
            raise SystemExit("invalid installed dependency entry")
installed.chmod(0o555)
"""
_BACKEND_LAUNCH = r"""
import os, shutil, subprocess, sys
from pathlib import Path

root, logfile, limit, kind, name, uid = sys.argv[1:]
if os.getuid() != int(uid) or os.access("/workspace", os.W_OK):
    raise SystemExit("unexpected backend permission")
scratch = Path(root)
os.umask(0o077)
scratch.mkdir(mode=0o700)
os.environ.update(HOST="127.0.0.1", PORT="4173", HOME=str(scratch), TMPDIR=str(scratch), PYTHONUNBUFFERED="1")
project = scratch / "project"
# Relative runtime writes stay in the backend's private copy of the staged source.
shutil.copytree("/workspace", project, ignore=shutil.ignore_patterns(".relay-wheels", ".relay-deps"))
entry = str(project / name)
program = ("python3", "-B", entry) if kind == "python" else ("node", entry)
maximum = int(limit)
truncated = b"[Earlier backend output discarded]\n"
with (scratch / logfile).open("xb", buffering=0) as logs:
    try:
        backend = subprocess.Popen(program, cwd=project, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as error:
        logs.write(str(error).encode("utf-8", errors="replace")[:maximum])
        raise
    tail = bytearray()
    lost = False
    with backend:
        while chunk := backend.stdout.read1(4096):
            tail.extend(chunk)
            if lost or len(tail) > maximum:
                del tail[:max(0, len(tail) - maximum + len(truncated))]
                lost = True
            logs.seek(0)
            if lost:
                logs.write(truncated)
            logs.write(tail)
            logs.truncate()
    raise SystemExit(backend.returncode)
"""
_HTTP_FIXTURE_ROOT = "/tmp/relay-controller/dynamic-http"
_HTTP_FIXTURE_SEED = r"""
import os, sys
from pathlib import Path
os.umask(0o077)
root = Path(sys.argv[1])
root.mkdir(mode=0o700)
with (root / "fixture.json").open("xb") as output:
    data = sys.stdin.buffer.read(16385)
    if len(data) > 16384:
        raise SystemExit("fixture payload limit")
    output.write(data)
"""
_HTTP_FIXTURE_READY = r"""
import socket, sys, time
deadline = time.monotonic() + 4
while time.monotonic() < deadline:
    try:
        with socket.create_connection(("127.0.0.1", 4273), timeout=.1):
            sys.exit(0)
    except OSError:
        time.sleep(.05)
raise SystemExit("fixture not ready")
"""
_HTTP_CLIENT = r"""
import os, sys
from pathlib import Path
if (os.getuid() != 65533 or os.access("/tmp/relay-controller", os.R_OK | os.X_OK)
        or os.access("/workspace", os.W_OK) or not Path("/workspace/client.py").is_file()):
    raise SystemExit("candidate isolation unavailable")
os.execv(sys.executable, (sys.executable, "-I", "-S", "-B", "/workspace/client.py",
                         "http://127.0.0.1:4273", sys.argv[1]))
"""
_READ_ARTIFACT = r"""
import os, stat, sys

root, path, maximum = sys.argv[1], sys.argv[2], int(sys.argv[3])
dirflags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
parts = path.split("/")
fd = os.open(root, dirflags)
try:
    for part in parts[:-1]:
        next_fd = os.open(part, dirflags, dir_fd=fd)
        os.close(fd)
        fd = next_fd
    file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    with os.fdopen(file_fd, "rb") as file:
        before = os.fstat(file.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > maximum:
            raise ValueError("unsafe artifact")
        data = file.read(maximum + 1)
        after = os.fstat(file.fileno())
        if len(data) > maximum or len(data) != before.st_size or before.st_mtime_ns != after.st_mtime_ns:
            raise ValueError("artifact changed or exceeded limit")
    sys.stdout.buffer.write(data)
finally:
    os.close(fd)
"""


class SandboxError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    artifacts: dict[str, bytes]
    duration_ms: int
    failure_stage: str | None = None


def _fail(code, message):
    return SandboxError(code, message)


def _path(value):
    if not isinstance(value, str) or not value or len(value) > 240 or any(
        character in "\\:\x00" or not character.isprintable() for character in value
    ):
        raise _fail("invalid_snapshot", "Invalid sandbox path")
    path = PurePosixPath(value)
    if (value != str(path) or path.is_absolute() or len(path.parts) > 12 or not path.parts
            or any(part in {".", "..", ".git", ".env", ".relay-deps", ".relay-wheels"} for part in path.parts)):
        raise _fail("invalid_snapshot", "Invalid sandbox path")
    return value


def _code_path(name, endings):
    try:
        return _path(name) if isinstance(name, str) and name.endswith(endings) else ""
    except SandboxError:
        return ""


class ContainerSandbox:
    def __init__(self, *, image: str, engine: str = "docker", profile: str = "web",
                 socket_path: str | None = None):
        if not isinstance(image, str) or not _IMAGE_ID.fullmatch(image):
            raise _fail("sandbox_unavailable", "Set the immutable ID of a preinstalled execution image")
        if engine not in {"docker", "podman"} or profile not in _PROFILES:
            raise _fail("sandbox_unavailable", "Unsupported execution engine or image profile")
        executable = shutil.which(engine, path=_ENGINE_PATH)
        if not executable:
            raise _fail("sandbox_unavailable", "The configured container engine is unavailable")
        self.executable = str(Path(executable).resolve())
        self.image, self.engine, self.profile = image, engine, profile
        self.memory_mib = 768 if profile in {"web", "browser"} else 512
        self.pids = 128 if profile in {"web", "browser"} else 64
        self.socket_path = None
        if engine == "docker":
            if socket_path is None:
                socket_path = str(Path.home() / ".docker/run/docker.sock") if sys.platform == "darwin" else (
                    f"/run/user/{os.getuid()}/docker.sock"
                )
            if not isinstance(socket_path, str) or not Path(socket_path).is_absolute() or any(
                character in socket_path for character in ("\x00", "\n", "\r")
            ):
                raise _fail("sandbox_unavailable", "The Docker endpoint must be a local Unix socket")
            self.socket_path = socket_path
        elif socket_path is not None or sys.platform != "linux":
            raise _fail("sandbox_unavailable", "Podman execution requires a local Linux engine")

    def _command(self, argv):
        if (not isinstance(argv, tuple) or not argv or len(argv) > 12
                or any(not isinstance(arg, str) or not arg or "\x00" in arg for arg in argv)):
            raise _fail("invalid_command", "Invalid command arguments")
        try:
            encoded_size = sum(len(arg.encode("utf-8")) for arg in argv)
        except UnicodeEncodeError:
            raise _fail("invalid_command", "Invalid command arguments") from None
        if encoded_size > 12_288:
            raise _fail("invalid_command", "Command arguments exceed the size limit")
        program, *args = argv
        allowed = {"python": {"python"}, "node": {"node", "npm", "eslint", "tsc"},
                   "browser": {"browser"}, "web": set(_EXECUTABLES) | {"browser", "document-parser"}}
        if program not in allowed[self.profile]:
            raise _fail("invalid_command", "Command is outside the configured execution profile")
        if program == "browser" and len(args) == 1:
            try:
                from .browser_driver import BROWSER_DRIVER
            except ImportError:
                raise _fail("sandbox_unavailable", "The browser runner is unavailable") from None
            return ("python3", "-I", "-S", "-B", "-c", BROWSER_DRIVER, args[0])
        if program == "document-parser" and args in (["pdf"], ["docx"]):
            from .document_parser import DRIVER_NAME

            return ("python3", "-I", "-S", "-B", DRIVER_NAME, args[0])
        if program == "python" and (
            args in (["--version"], ["-m", "unittest", "discover"], ["-m", "compileall", "-q", "."])
            or (len(args) == 1 and _code_path(args[0], (".py",)) and not args[0].startswith("-"))
            or (len(args) == 5 and args[:4] == ["-m", "unittest", "discover", "-s"]
                and not args[4].startswith("-") and _code_path(args[4], ("",)))
        ):
            return ("python3", "-B", *args)
        if program == "node" and (
            args == ["--version"] or
            (len(args) in {1, 2} and (len(args) == 1 or args[0] == "--check")
             and _code_path(args[-1], (".js", ".mjs", ".cjs")) and not args[-1].startswith("-"))
        ):
            return (_EXECUTABLES[program], *args)
        if program == "npm" and args in (
            ["--version"], ["test"], ["run", "build"],
            ["ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund"],
        ):
            return ("npm", *args)
        if program == "eslint" and len(args) == 1 and _code_path(args[0], (".js", ".mjs", ".cjs")):
            return ("eslint", "--", *args)
        if program == "tsc" and args == ["--noEmit"]:
            return ("tsc", "--noEmit")
        raise _fail("invalid_command", "Command arguments are outside the execution policy")

    def _development_command(self, argv):
        if (not isinstance(argv, tuple) or not 1 <= len(argv) <= 8
                or not all(isinstance(arg, str) and 0 < len(arg) <= 12288 for arg in argv)):
            raise _fail("invalid_command", "A fixed development check is required")
        if argv[0] == "browser":
            return self._command(argv)
        simple_python = argv == ("python", "-m", "compileall", "-q", ".")
        discovery = (argv == ("python", "-m", "unittest", "discover")
                     or argv[:-1] == ("python", "-m", "unittest", "discover", "-s") and argv[-1] in {"test", "tests"})
        if self.profile in {"web", "python"}:
            if simple_python:
                return ("python3", "-I", "-S", "-B", "-m", "compileall", "-q", ".")
            if discovery or argv == ("dev-lint-py",):
                return self._development_driver("unittest", *argv[4:]) if discovery else self._development_driver("lint")
        if self.profile in {"web", "node"}:
            if argv[0] in {"framework-node-policy", "framework-node-new-test"}:
                add_test = argv[0] == "framework-node-new-test"
                if (len(argv) != (4 if add_test else 3)
                        or not all(_code_path(name, (".js", ".mjs", ".ts")) for name in argv[1:-1])
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", argv[-1]) or "__" in argv[-1]):
                    raise _fail("invalid_command", "Invalid enrolled ES module")
                code = Path(__file__).with_name("repository_node_driver.cjs").read_text(encoding="utf-8")
                return ("node", "-e", code + "\nrunEnrollment(process.argv.slice(1));", *argv)
            if len(argv) == 2 and argv[0] == "repository-node-test":
                try:
                    inventory = json.loads(argv[1])
                    if (not isinstance(inventory, dict) or set(inventory) != {"source", "tests"}
                            or any(not isinstance(items, list) or not 0 < len(items) <= limit or
                                   any(not isinstance(name, str) or _path(name) != name or
                                       not name.endswith((".js", ".mjs", ".ts")) for name in items)
                                   for items, limit in ((inventory["source"], 64), (inventory["tests"], 24)))):
                        raise ValueError
                except (KeyError, ValueError, RecursionError):
                    raise _fail("invalid_command", "Invalid repository test inventory") from None
                driver = Path(__file__).with_name("repository_node_driver.cjs").read_text(encoding="utf-8")
                invoke = (
                    "try { const result = run(require('/usr/share/nodejs/typescript/lib/typescript.js'), "
                    "'/workspace', JSON.parse(process.argv[1])); console.log(JSON.stringify(result)); "
                    "process.exitCode = result.failures ? 1 : 0; } catch { process.exitCode = 2; }"
                )
                return ("node", "-e", driver + "\n" + invoke, argv[1])
            if argv == ("tsc", "--noEmit"):
                return self._command(argv)
            path = argv[-1]
            if not path.startswith("-") and _code_path(path, (".js", ".mjs", ".cjs")):
                if argv in {("node", "--check", path), ("node", "--test", path)}:
                    return ("node", argv[1], "--", path)
                if argv == ("dev-lint-js", path):
                    source = "script" if path.endswith(".cjs") else "module"
                    options = json.dumps({"ecmaVersion": 2020, "sourceType": source}, separators=(",", ":"))
                    return ("eslint", "--no-eslintrc", "--no-inline-config", "--no-ignore", "--no-color",
                            "--env", "browser,node,es6", "--parser-options", options,
                            "--rule", "no-debugger:error", "--rule", "no-dupe-keys:error", "--", path)
        if self.profile == "web" and len(argv) == 2 and argv[0] == "dev-check-html" and _code_path(argv[1], (".html",)):
            return self._development_driver("html", argv[1])
        raise _fail("invalid_command", "Command is outside the fixed development checks")

    @staticmethod
    def _development_driver(*args):
        driver = Path(__file__).with_name("development_driver.py").read_text(encoding="utf-8")
        return ("python3", "-I", "-S", "-B", "-c", driver, *args)

    @staticmethod
    def _snapshot(files, wheels):
        if not isinstance(files, dict) or len(files) > _MAX_FILES:
            raise _fail("invalid_snapshot", "Too many workspace files")
        snapshot = {_path(name): contents for name, contents in files.items()}
        if wheels is not None:
            if not isinstance(wheels, dict) or not 1 <= len(wheels) <= 8:
                raise _fail("invalid_snapshot", "Invalid offline wheel bundle")
            for name, contents in wheels.items():
                if not isinstance(name, str) or not _WHEEL.fullmatch(name):
                    raise _fail("invalid_snapshot", "Invalid offline wheel filename")
                snapshot[f".relay-wheels/{name}"] = contents
        if (any(not isinstance(contents, bytes) or len(contents) > _MAX_FILE for contents in snapshot.values())
                or sum(len(contents) for contents in snapshot.values()) > _MAX_SNAPSHOT):
            raise _fail("invalid_snapshot", "Workspace exceeds the snapshot size limit")
        if any(str(parent) in snapshot for name in snapshot for parent in PurePosixPath(name).parents):
            raise _fail("invalid_snapshot", "Workspace has conflicting paths")
        encoded = {name: base64.b64encode(contents).decode("ascii") for name, contents in snapshot.items()}
        # Emit UTF-8 directly so the input cap agrees with the validated path size.
        return json.dumps(encoded, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def _cli(self, env, args, deadline, cancel=None, *, data=None, limit=_MAX_CAPTURE):
        if self.engine == "docker":
            prefix = (self.executable, "--host", "unix://" + self.socket_path)
        else:
            prefix = (self.executable, "--remote=false")
        try:
            return _bounded_process((*prefix, *args), env, deadline, cancel, data, limit)
        except OSError:
            raise _fail("sandbox_unavailable", "Could not start the local container engine") from None

    @staticmethod
    def _checked(result, message):
        code, output, _ = result
        if code:
            raise _fail("sandbox_unavailable", message)
        return output

    def _preflight(self, env, deadline, cancel):
        if self.socket_path is not None:
            try:
                local = stat.S_ISSOCK(Path(self.socket_path).stat().st_mode)
            except OSError:
                local = False
            if not local:
                raise _fail("sandbox_unavailable", "The configured local Docker socket is unavailable")
        info_args = ("info", "--format", "{{json .}}") if self.engine == "docker" else ("info", "--format", "json")
        raw = self._checked(self._cli(env, info_args, deadline, cancel),
                            "The local container engine is unavailable")
        try:
            info = json.loads(raw)
            if self.engine == "docker":
                security = info["SecurityOptions"]
                isolated = (any(option.startswith("name=rootless") for option in security)
                            or (sys.platform == "darwin" and info["OperatingSystem"] == "Docker Desktop"))
                capable = (info["OSType"] == "linux" and str(info["CgroupVersion"]) == "2"
                           and any(option.startswith("name=seccomp,profile=builtin") for option in security)
                           and all(info[name] is True for name in ("MemoryLimit", "SwapLimit", "CpuCfsQuota", "PidsLimit")))
            else:
                host = info["host"]
                isolated = host["security"]["rootless"] is True
                capable = (host["cgroupVersion"] == "v2" and host["security"]["seccompEnabled"] is True
                           and {"cpu", "memory", "pids"} <= set(host["cgroupControllers"]))
        except (TypeError, ValueError, KeyError, AttributeError):
            isolated = capable = False
        if not isolated or not capable:
            raise _fail("sandbox_unavailable", "Container engine lacks required isolation or cgroup v2 limits")
        image_info = self._checked(self._cli(env, ("image", "inspect", self.image), deadline, cancel),
                                   "The pinned sandbox image is unavailable locally")
        try:
            inspected, = json.loads(image_info)
            if inspected["Id"].removeprefix("sha256:") != self.image[7:] or inspected["Config"].get("Volumes"):
                raise ValueError
            image_env = inspected["Config"].get("Env") or []
            if not isinstance(image_env, list) or not all(isinstance(item, str) and "=" in item for item in image_env):
                raise ValueError
            for item in image_env:
                key = item.partition("=")[0].upper()
                if key.endswith(("_PROXY", "_TOKEN", "_PASSWORD", "_CREDENTIALS", "_API_KEY", "_SECRET")):
                    raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError):
            raise _fail("sandbox_unavailable", "Execution image identity, environment or volume policy does not match") from None
        return sorted(image_env)

    def check_available(self):
        """Verify the local engine policy and installed image without starting a container."""
        with tempfile.TemporaryDirectory(prefix="relay-engine-") as config:
            self._preflight(self._engine_env(config), time.monotonic() + 10, None)

    def _engine_env(self, config):
        if self.engine == "docker":
            (Path(config) / "config.json").write_text('{"auths":{},"proxies":{}}', encoding="ascii")
        env = {"HOME": config if self.engine == "docker" else str(Path.home()), "PATH": "/usr/local/bin:/usr/bin:/bin",
               "LANG": "C.UTF-8", "DOCKER_CONFIG": config, "LC_ALL": "C"}
        if sys.platform == "linux":
            env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
        return env

    def _container_args(self, name, lifetime, *, shared_source=False):
        size = f"{self.memory_mib}m"
        flags = [
            "create", "--name", name, "--label", "io.relay.sandbox=v1", "--rm", "--pull=never", "--network=none",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user", f"{_UID}:{_UID}",
            "--cgroupns=private", "--ipc=private", "--shm-size=64m", "--cpus=1", "--memory", size,
            "--memory-swap", size, "--pids-limit", str(self.pids), "--log-driver=none", "--stop-signal=SIGKILL",
            "--ulimit", "core=0:0", "--ulimit", "nofile=512:512",
            "--tmpfs", (f"/workspace:rw,nosuid,nodev,noexec,size={_WORKSPACE_MIB}m,"
                        f"mode={'0755' if shared_source else '0700'},uid={_UID},gid={_UID}"),
            "--tmpfs", f"/tmp:rw,nosuid,nodev,noexec,size={_TMP_MIB}m,mode=1777",
            "--no-healthcheck", "--workdir", "/workspace", "--entrypoint", "/usr/bin/env",
        ]
        if self.engine == "podman":
            flags.extend(("--read-only-tmpfs=false", "--systemd=false", "--http-proxy=false"))
        return (*flags, self.image, "-i", *_SANDBOX_ENV, "python3", "-I", "-S", "-B", "-c",
                "import time; time.sleep(" + str(lifetime) + ")")

    @staticmethod
    def _exec_args(name, command, *, interactive=False, dependencies=False, backend=False, detached=False):
        options = ("-i",) if interactive else ()
        if detached:
            options += ("--detach",)
        if backend:
            options += ("--user", f"{_BACKEND_UID}:{_BACKEND_UID}")
        deps = (f"PYTHONPATH={_DEPENDENCY_TARGET}",) if dependencies else ()
        return ("exec", *options, name, "/usr/bin/env", "-i", *_SANDBOX_ENV, *deps, *command)

    def _backend_diagnostics(self, env, name, deadline, cancel, remaining):
        heading = _BACKEND_LOG_HEADING
        if remaining <= len(heading):
            return b""
        command = self._exec_args(
            name, ("python3", "-I", "-S", "-B", "-c", _READ_ARTIFACT,
                   _BACKEND_SCRATCH, _BACKEND_LOG, str(_MAX_BACKEND_LOG)), backend=True,
        )
        try:
            status, output, _ = self._cli(env, command, min(deadline, time.monotonic() + 1),
                                          cancel, limit=_MAX_BACKEND_LOG + 512)
        except SandboxError as exc:
            if exc.code == "sandbox_cancelled":
                raise
            return b""  # Diagnostics cannot turn an observed browser result into a sandbox failure.
        if status or not output or len(output) > _MAX_BACKEND_LOG:
            return b""
        return heading + output[-(remaining - len(heading)):]

    def _require_container(self, env, name, deadline, cancel, image_env):
        data = self._checked(self._cli(env, ("container", "inspect", name), deadline, cancel),
                             "Could not inspect the execution sandbox")
        try:
            info, = json.loads(data)
            mounts = info["Mounts"] or []
            config = info["HostConfig"]
            if (sorted(info["Config"].get("Env") or []) != image_env
                    or config["Privileged"] or config["NetworkMode"] != "none"
                    or not config["ReadonlyRootfs"] or config.get("PidMode") == "host"
                    or any(config.get(key) for key in ("Binds", "VolumesFrom", "Devices", "DeviceRequests", "PortBindings"))
                    or any(mount["Type"] != "tmpfs" or mount["Destination"] not in {"/workspace", "/tmp"}
                           for mount in mounts)):
                raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError):
            raise _fail("sandbox_unavailable", "Engine reported an unsafe sandbox configuration") from None

    def _cleanup(self, env, name):
        deadline = time.monotonic() + 6
        code, _, _ = self._cli(env, ("rm", "--force", "--volumes", name), deadline)
        if code:
            # Auto-removal can race cleanup after the independent watchdog exits.
            status, _, stderr = self._cli(env, ("container", "inspect", name), deadline)
            text = stderr.decode("utf-8", "replace").lower()
            if not status or ("no such" not in text and "does not exist" not in text):
                raise _fail("sandbox_unavailable", "Sandbox cleanup could not be verified")

    def run(self, files: dict[str, bytes], argv: tuple[str, ...], *, artifacts: tuple[str, ...] = (),
            timeout: float = 25, cancel: threading.Event | None = None,
            wheels: dict[str, bytes] | None = None) -> SandboxResult:
        return self._run(files, argv, self._command(argv), artifacts=artifacts, timeout=timeout, cancel=cancel, wheels=wheels)

    def run_dynamic_http_probe(self, files, fixture, *, timeout=25, cancel=None):
        """Run a candidate client against a fixture owned by the independent controller UID."""
        if self.profile not in {"python", "web"} or type(fixture) is not dict or set(fixture) != {"fixture", "token"}:
            raise _fail("invalid_command", "Dynamic HTTP requires a fixed fixture")
        token = fixture["token"]
        if type(token) is not str or not re.fullmatch(r"synthetic-[0-9]{4}", token):
            raise _fail("invalid_command", "Only synthetic fixture credentials are allowed")
        if "client.py" not in files:
            raise _fail("invalid_snapshot", "Missing candidate client")
        data = json.dumps(fixture, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(data) > 16384:
            raise _fail("invalid_command", "Dynamic HTTP fixture size exceeded")
        command = ("python3", "-I", "-S", "-B", "-c", _HTTP_CLIENT, token)
        return self._run(files, ("dynamic-http",), command, artifacts=(), timeout=timeout,
                         cancel=cancel, wheels=None, http_fixture=data)

    def _launch_http_fixture(self, env, name, deadline, cancel, data):
        seed = self._exec_args(
            name, ("python3", "-I", "-S", "-B", "-c", _HTTP_FIXTURE_SEED, _HTTP_FIXTURE_ROOT), interactive=True,
        )
        self._checked(self._cli(env, seed, deadline, cancel, data=data), "Could not stage the private HTTP fixture")
        driver = Path(__file__).with_name("dynamic_http_driver.py").read_text(encoding="utf-8")
        start = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", driver), detached=True)
        self._checked(self._cli(env, start, deadline, cancel), "Could not start the private HTTP fixture")
        ready = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _HTTP_FIXTURE_READY))
        self._checked(self._cli(env, ready, deadline, cancel), "Private HTTP fixture did not become ready")

    def run_development(self, files, argv, *, artifacts=(), timeout=25, cancel=None, wheels=None):
        """Run an application-selected, lifecycle-hook-free development check in a fresh sandbox."""
        return self._run(files, argv, self._development_command(argv), artifacts=artifacts, timeout=timeout,
                         cancel=cancel, wheels=wheels)

    def run_checkout(self, files, argv, *, batches, development, artifacts=(), timeout=25, cancel=None, wheels=None):
        command = self._development_command(argv) if development else self._command(argv)
        return self._run(files, argv, command, artifacts=artifacts, timeout=timeout,
                         cancel=cancel, wheels=wheels, checkout_batches=batches)

    def run_registered_checkout(self, overlay, profile, *, batches, executables, tree, cancel):
        lanes = {"python-unittest": "discover", "relay-unit": "unit", "relay-integration": "integration",
                 "node-test": "registered-node"}
        if (self.profile not in ({"node", "web"} if profile == "node-test" else {"python", "web"})
                or profile not in lanes or not re.fullmatch("[0-9a-f]{40}", tree)):
            raise _fail("invalid_command", "The registered check is outside the configured OCI profile")

        def source_batches():
            # Candidate overlay is capped by the broker's edit policy and each original
            # file is independently checked against its pinned blob before yielding it.
            for name, content in overlay.items():
                yield {name: content}
            yield from batches

        driver = Path(__file__).with_name("checkout_check_driver.py").read_text(encoding="utf-8")
        command = ("python3", "-I", "-B", "-c", driver, lanes[profile], tree)
        if profile == "node-test":
            command += (self._registered_node_program(), "test")
        timeout = 300 if profile == "relay-integration" else 120
        return self._run({}, command, command, artifacts=(), timeout=timeout, cancel=cancel,
                         wheels=None, checkout_batches=source_batches(), checkout_executables=executables,
                         registered=True)

    @staticmethod
    def _registered_node_program():
        code = Path(__file__).with_name("framework_node_driver.cjs").read_text(encoding="utf-8")
        return code + (
            "\nrunFull(require('/usr/share/nodejs/typescript/lib/typescript.js'), '/workspace', "
            "process.argv[1], process.argv[2] && JSON.parse(process.argv[2]))"
            ".then(r => { console.log(r.report); process.exitCode = r.status; }, () => { process.exitCode = 2; });"
        )

    def run_behavior_probe(self, overlay, *, batches, executables, tree, path, symbol, inputs, cancel):
        """Only the application-selected function and public case inputs enter a fresh OCI job."""
        data = json.dumps(inputs, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        node = path.endswith((".js", ".mjs", ".ts"))
        if (self.profile not in ({"node", "web"} if node else {"python", "web"}) or not re.fullmatch("[0-9a-f]{40}", tree)
                or not _code_path(path, (".py", ".js", ".mjs", ".ts")) or not re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,63}", symbol)
                or "__" in symbol or type(inputs) is not list or not 2 <= len(inputs) <= 12 or len(data) > 8192):
            raise _fail("invalid_command", "Invalid registered Python probe")
        def source_batches():
            for name, content in overlay.items():
                yield {name: content}
            yield from batches
        driver = Path(__file__).with_name("checkout_check_driver.py").read_text(encoding="utf-8")
        if node:
            request = json.dumps({"path": path, "symbol": symbol, "inputs": inputs}, allow_nan=False)
            command = ("python3", "-I", "-B", "-c", driver, "registered-node", tree,
                       self._registered_node_program(), "protected", request)
        else:
            command = ("python3", "-I", "-B", "-c", driver, "protected-function", tree, path, symbol, data)
        return self._run({}, command, command, artifacts=(), timeout=60, cancel=cancel, wheels=None,
                         checkout_batches=source_batches(), checkout_executables=executables, registered=True)

    def _run(self, files, argv, command, *, artifacts, timeout, cancel, wheels, checkout_batches=None,
             checkout_executables=frozenset(), registered=False, http_fixture=None):
        if type(timeout) not in {int, float} or not 1 <= timeout <= (300 if registered else 90):
            raise _fail("invalid_command", "Invalid sandbox timeout")
        if not isinstance(artifacts, tuple) or len(artifacts) > _MAX_ARTIFACTS:
            raise _fail("invalid_snapshot", "Invalid artifact selection")
        paths = tuple(_path(path) for path in artifacts)
        if len(set(paths)) != len(paths):
            raise _fail("invalid_snapshot", "Duplicate artifact path")
        browser = None
        if argv[0] == "browser":
            from pydantic import ValidationError
            from .browser import BrowserCheck

            try:
                browser = BrowserCheck.model_validate_json(argv[1])
            except ValidationError:
                raise _fail("invalid_command", "Invalid browser verification arguments") from None
        isolated_backend = browser is not None and browser.server != "static"
        if wheels is not None and argv[0] not in {"python", "dev-lint-py"} and not (browser and browser.server == "python"):
            raise _fail("invalid_command", "Offline wheels are supported by the Python profile")
        data = self._snapshot(files, wheels)
        started = time.monotonic()
        deadline = started + timeout
        name = "relay-exec-" + uuid.uuid4().hex
        with tempfile.TemporaryDirectory(prefix="relay-engine-") as config:
            env = self._engine_env(config)
            image_env = self._preflight(env, deadline, cancel)
            try:
                create = self._container_args(name, int(timeout) + 10, shared_source=isolated_backend or http_fixture is not None)
                self._checked(self._cli(env, create, deadline, cancel),
                              "Could not allocate the sandbox")
                self._require_container(env, name, deadline, cancel, image_env)
                self._checked(self._cli(env, ("start", name), deadline, cancel), "Could not start the sandbox")
                seed = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _SEED,
                                       str(self.memory_mib * _MIB), str(self.pids), _UID,
                                       str(_WORKSPACE_MIB * _MIB), str(_TMP_MIB * _MIB),
                                       str(int(isolated_backend or http_fixture is not None))), interactive=True)
                self._checked(self._cli(env, seed, deadline, cancel, data=data), "Sandbox isolation check or staging failed")
                if checkout_batches is not None:
                    count, size = len(files), sum(map(len, files.values()))
                    stage = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _STAGE_CHECKOUT),
                                            interactive=True)
                    for batch in checkout_batches:
                        if not isinstance(batch, dict) or not 1 <= len(batch) <= 160:
                            raise _fail("invalid_snapshot", "Invalid checkout batch")
                        count += len(batch)
                        size += sum(map(len, batch.values()))
                        if count > 4096 or size > 16 * _MIB or sum(map(len, batch.values())) > _MIB:
                            raise _fail("invalid_snapshot", "Complete checkout exceeds staging limits")
                        payload = b"[" + self._snapshot(batch, None) + b"," + json.dumps(
                            sorted(checkout_executables.intersection(batch)), separators=(",", ":")).encode() + b"]"
                        self._checked(self._cli(env, stage, deadline, cancel, data=payload), "Checkout staging failed")
                stdout, stderr = b"", b""
                if wheels:
                    install = self._exec_args(
                        name, ("python3", "-I", "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
                               "--no-cache-dir", "--only-binary=:all:", "--no-compile", "--target", _DEPENDENCY_TARGET, "--",
                               *(f"{_WHEEL_INPUT}/{key}" for key in sorted(wheels))))
                    code, _, _ = self._cli(env, install, deadline, cancel)
                    if code:
                        return SandboxResult(code, "", "Offline wheel installation failed", {},
                                             round((time.monotonic() - started) * 1000), failure_stage="dependency_install")
                    prepare = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _FINISH_INSTALL,
                                                     _WHEEL_INPUT, _DEPENDENCY_TARGET))
                    self._checked(self._cli(env, prepare, deadline, cancel), "Could not seal the offline dependency tree")
                if isolated_backend:
                    app = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _BACKEND_LAUNCH,
                                                _BACKEND_SCRATCH, _BACKEND_LOG, str(_MAX_BACKEND_LOG),
                                                browser.server, browser.entry, _BACKEND_UID),
                                          dependencies=bool(wheels), backend=True, detached=True)
                    self._checked(self._cli(env, app, deadline, cancel), "Could not launch the isolated backend")
                    command = (*command, "attach-isolated-server")
                if http_fixture is not None:
                    self._launch_http_fixture(env, name, deadline, cancel, http_fixture)
                code, work_out, work_err = self._cli(
                    env, self._exec_args(name, command, dependencies=bool(wheels) and browser is None,
                                         backend=http_fixture is not None), deadline, cancel,
                    limit=_MAX_CAPTURE - len(stdout) - len(stderr),
                )
                live = self._cli(env, ("container", "inspect", "--format", "{{.State.Running}}", name), deadline, cancel)
                if live[0] or live[1].strip() != b"true":
                    raise _fail("sandbox_unavailable", "Sandbox stopped before the command result could be verified")
                captured = {}
                if http_fixture is not None:
                    reader = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _READ_ARTIFACT,
                                                   _HTTP_FIXTURE_ROOT, "requests.json", "8192"))
                    status, trace, _ = self._cli(env, reader, deadline, cancel, limit=8192)
                    if status:
                        raise _fail("sandbox_unavailable", "Could not read the private HTTP fixture receipt")
                    captured["requests.json"] = trace
                remaining = _MAX_ARTIFACT
                browser_report = {}
                if code == 0:
                    if browser is not None:
                        try:
                            decoded = json.loads(work_out)
                            if isinstance(decoded, dict):
                                browser_report = decoded
                        except ValueError:
                            pass  # The browser verifier rejects malformed evidence.
                        if browser_report.get("screenshot") is False:
                            paths = tuple(path for path in paths if path != "preview.png")
                    for path in paths:
                        root = _BROWSER_EVIDENCE if browser is not None and path == "preview.png" else "/workspace"
                        reader = self._exec_args(name, ("python3", "-I", "-S", "-B", "-c", _READ_ARTIFACT,
                                                        root, path, str(remaining)))
                        result = self._cli(
                            env, reader, deadline, cancel, limit=remaining + 4096,
                        )
                        if result[0] or len(result[1]) > remaining:
                            raise _fail("invalid_snapshot", "Requested artifact is unavailable or unsafe")
                        captured[path] = result[1]
                        remaining -= len(result[1])
                if isolated_backend and browser_report.get("passed") is not True:
                    remaining = _MAX_CAPTURE - len(stdout) - len(stderr) - len(work_out) - len(work_err)
                    work_err += self._backend_diagnostics(env, name, deadline, cancel, remaining)
                return SandboxResult(code, _text(stdout + work_out), _text(stderr + work_err), captured,
                                     round((time.monotonic() - started) * 1000))
            finally:
                self._cleanup(env, name)


def _text(data):
    return data.decode("utf-8", errors="replace")


def _bounded_process(argv, env, deadline, cancel, data, maximum):
    """Drain stdout and stderr concurrently and discard the process on hard bounds."""
    def remaining():
        if cancel is not None and cancel.is_set():
            raise _fail("sandbox_cancelled", "Sandbox execution cancelled")
        left = deadline - time.monotonic()
        if left <= 0:
            raise _fail("sandbox_timeout", "Sandbox deadline reached")
        return left

    remaining()
    chunks = {1: bytearray(), 2: bytearray()}
    pending = memoryview(data) if data is not None else None
    with selectors.DefaultSelector() as selector, subprocess.Popen(
        argv, env=env, cwd="/", stdin=subprocess.PIPE if pending is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    ) as process:
        try:
            for stream, index in ((process.stdout, 1), (process.stderr, 2)):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, index)
            if pending:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE, 0)
            elif process.stdin is not None:
                process.stdin.close()
            while selector.get_map():
                left = remaining()
                for ready, _ in selector.select(min(left, 0.1) if cancel is not None else left):
                    stream, index = ready.fileobj, ready.data
                    try:
                        if index == 0:
                            sent = os.write(stream.fileno(), pending[:8192])
                            pending = pending[sent:]
                            if pending:
                                continue
                        else:
                            read = os.read(stream.fileno(), 8192)
                            if read:
                                if len(chunks[1]) + len(chunks[2]) + len(read) > maximum:
                                    raise _fail("sandbox_output_limit", "Sandbox output exceeded the limit")
                                chunks[index].extend(read)
                                continue
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        pass
                    selector.unregister(stream)
                    stream.close()
            while process.poll() is None:
                left = remaining()
                try:
                    process.wait(timeout=min(left, 0.1) if cancel is not None else left)
                except subprocess.TimeoutExpired:
                    pass
            return process.returncode, bytes(chunks[1]), bytes(chunks[2])
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
