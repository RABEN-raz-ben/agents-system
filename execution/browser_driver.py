"""Trusted stdlib Chromium driver executed only inside a disposable sandbox."""


BROWSER_DRIVER = r'''
import base64
import ctypes
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


ORIGIN = "http://127.0.0.1:4173"
HEIGHT = 800
EVIDENCE = Path("/tmp/relay-controller/browser-evidence")
CHROMIUM = ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
            "/opt/google/chrome/chrome")
STATIC_SERVER = """
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
import sys

class Server(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(1.5)
        return connection, address

handler = partial(SimpleHTTPRequestHandler, directory=sys.argv[1])
with Server(('127.0.0.1', 4173), handler) as server:
    server.serve_forever()
"""


class BrowserError(RuntimeError):
    pass


def pipe():
    original = os.pipe()
    try:
        return tuple(fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10) for fd in original)
    finally:
        for fd in original:
            os.close(fd)


class Chrome:
    def __init__(self, executable, profile, deadline):
        source, self.writer = pipe()
        self.reader, output = pipe()
        self.deadline = deadline
        self.buffer = b""
        self.sequence = 0
        self.documents = {}
        self.diagnostics = {"console_errors": 0, "uncaught_exceptions": 0, "network_failures": 0, "http_errors": 0}
        self.page = None
        self.frame = None
        self.context = None
        self.pid = None
        args = [executable, "--headless=new", "--no-sandbox", "--disable-gpu",
                "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
                "--disable-extensions", "--disable-background-networking", "--no-proxy-server",
                "--remote-debugging-pipe", "--user-data-dir=" + profile, "about:blank"]
        try:
            with open(os.devnull, "wb") as null:
                ops = [(os.POSIX_SPAWN_DUP2, null.fileno(), 1), (os.POSIX_SPAWN_DUP2, null.fileno(), 2),
                       (os.POSIX_SPAWN_DUP2, source, 3), (os.POSIX_SPAWN_DUP2, output, 4)]
                ops.extend((os.POSIX_SPAWN_CLOSE, fd) for fd in (source, output, self.writer, self.reader))
                self.pid = os.posix_spawn(executable, args, os.environ, file_actions=ops, setpgroup=0)
            os.set_blocking(self.reader, False)
            os.set_blocking(self.writer, False)
        except BaseException:
            self.close()
            raise
        finally:
            os.close(source)
            os.close(output)

    def close(self):
        os.close(self.reader)
        os.close(self.writer)
        if self.pid is not None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(self.pid, 0)

    def _timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BrowserError("browser_timeout")
        return remaining

    def _next(self):
        while b"\0" not in self.buffer:
            ready, _, _ = select.select([self.reader], [], [], self._timeout())
            if not ready:
                raise BrowserError("browser_timeout")
            data = os.read(self.reader, 65536)
            if not data:
                raise BrowserError("browser_exited")
            self.buffer += data
            if len(self.buffer) > 3 * 1024 * 1024:
                raise BrowserError("browser_output_limit")
        payload, self.buffer = self.buffer.split(b"\0", 1)
        return json.loads(payload)

    def call(self, method, params=None, *, browser=False, tolerate_context=False):
        self.sequence += 1
        request = {"id": self.sequence, "method": method, "params": params or {}}
        if self.page and not browser:
            request["sessionId"] = self.page
        data = memoryview(json.dumps(request, ensure_ascii=True).encode() + b"\0")
        while data:
            _, ready, _ = select.select([], [self.writer], [], self._timeout())
            if not ready:
                raise BrowserError("browser_timeout")
            data = data[os.write(self.writer, data):]
        while True:
            reply = self._next()
            if reply.get("id") == self.sequence:
                if "error" in reply:
                    if tolerate_context and reply["error"].get("code") == -32000:
                        return {}
                    raise BrowserError("browser_command_failed")
                return reply.get("result", {})
            if reply.get("sessionId") != self.page:
                continue
            method = reply.get("method")
            item = reply.get("params", {})
            if method == "Runtime.consoleAPICalled" and item.get("type") == "error":
                self.diagnostics["console_errors"] += 1
            elif method == "Runtime.exceptionThrown":
                self.diagnostics["uncaught_exceptions"] += 1
            elif method == "Network.loadingFailed" and not item.get("canceled"):
                self.diagnostics["network_failures"] += 1
            if method == "Network.responseReceived":
                if item.get("response", {}).get("status", 0) >= 400:
                    self.diagnostics["http_errors"] += 1
                item = reply.get("params", {})
                if item.get("type") == "Document" and len(self.documents) < 128:
                    response = item.get("response", {})
                    self.documents[item.get("frameId"), item.get("loaderId")] = response.get("status")

    def attach(self):
        target = self.call("Target.createTarget", {"url": "about:blank"}, browser=True)["targetId"]
        self.page = self.call("Target.attachToTarget", {"targetId": target, "flatten": True},
                              browser=True)["sessionId"]
        self.call("Page.enable")
        self.call("Network.enable")
        self.call("Runtime.enable")

    def evaluate(self, expression):
        if self.context is None:
            world = self.call("Page.createIsolatedWorld", {"frameId": self.frame, "worldName": "Relay evidence"},
                              tolerate_context=True)
            self.context = world.get("executionContextId")
        if self.context is None:
            return None
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                               "contextId": self.context}, tolerate_context=True)
        if not result:
            self.context = None
        return result.get("result", {}).get("value")

    def viewport(self, width):
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": HEIGHT,
                                                        "deviceScaleFactor": 1, "mobile": False})

    def navigate(self, path):
        self.documents.clear()
        result = self.call("Page.navigate", {"url": ORIGIN + path})
        if result.get("errorText") or result.get("isDownload") or not result.get("loaderId"):
            raise BrowserError("navigation_failed")
        self.frame = result["frameId"]
        self.context = None
        key = self.frame, result["loaderId"]
        end = min(self.deadline, time.monotonic() + 5)
        while time.monotonic() < end:
            loaded = self.evaluate("location.origin === " + json.dumps(ORIGIN)
                                   + " && document.readyState === 'complete'")
            if loaded and key in self.documents and isinstance(self.documents[key], (int, float)):
                return int(self.documents[key])
            time.sleep(.05)
        raise BrowserError("navigation_failed")

    def action(self, step):
        if step["type"] == "navigate":
            return 200 <= self.navigate(step["path"]) < 400
        script = r"""(() => {
            if (location.origin !== ORIGIN) return false;
            if (ACTION.type === 'expect_direction') {
                return getComputedStyle(document.documentElement).direction === ACTION.direction;
            }
            const element = document.querySelector(ACTION.selector);
            if (!element || !element.getClientRects().length || getComputedStyle(element).visibility !== 'visible') return false;
            if (ACTION.type === 'expect_label') {
                const ids = (element.getAttribute('aria-labelledby') || '').trim().split(/\s+/).filter(Boolean);
                const reference = ids.map(id => document.getElementById(id)?.textContent || '').join(' ').trim();
                const label = reference || element.getAttribute('aria-label') ||
                    Array.from(element.labels || [], node => node.textContent).join(' ');
                return label.trim() === ACTION.text;
            }
            if (ACTION.type === 'expect_text' || ACTION.type === 'expect_text_exact') {
                const text = element.innerText;
                if (typeof text !== 'string') return false;
                return ACTION.type === 'expect_text' ? text.includes(ACTION.text) : text.trim() === ACTION.text;
            }
            if (ACTION.type === 'click') {
                if (element.disabled || !element.getClientRects().length) return false;
                element.click();
                return true;
            }
            if (!(element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement)
                || element.disabled || element.readOnly) return false;
            const prototype = element instanceof HTMLInputElement ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
            Object.getOwnPropertyDescriptor(prototype, 'value').set.call(element, ACTION.text);
            element.dispatchEvent(new Event('input', {bubbles: true}));
            element.dispatchEvent(new Event('change', {bubbles: true}));
            return true;
        })()"""
        prefix = "var ORIGIN = " + json.dumps(ORIGIN) + "; var ACTION = " + json.dumps(step, ensure_ascii=True) + "; "
        end = min(self.deadline, time.monotonic() + 1.5)
        while time.monotonic() < end:
            if self.evaluate(prefix + script) is True:
                return True
            time.sleep(.05)
        return False

    def screenshot(self):
        result = self.call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
        data = base64.b64decode(result["data"], validate=True)
        if len(data) > 2 * 1024 * 1024:
            raise BrowserError("screenshot_limit")
        fd = os.open(EVIDENCE / "preview.png", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)


def static_server(spec):
    entry = str(Path("/workspace") / spec["entry"])
    if not Path(entry).is_dir():
        raise BrowserError("server_entry_missing")
    argv = [sys.executable, "-I", "-B", "-c", STATIC_SERVER, entry]
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, cwd="/workspace", start_new_session=True)


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def wait_for_server(process, deadline):
    startup = min(deadline, time.monotonic() + 8)
    while time.monotonic() < startup and (process is None or process.poll() is None):
        try:
            with socket.create_connection(("127.0.0.1", 4173), timeout=.2):
                return
        except OSError:
            time.sleep(.05)
    raise BrowserError("server_unavailable")


def run(spec, isolated_backend):
    result = {"passed": False, "viewports": [], "error": None, "screenshot": False,
              "isolated_backend": isolated_backend}
    chrome = server = None
    try:
        # Project children must not open the runner's private pipes through /proc.
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
            raise BrowserError("browser_runtime_error")
        if (spec["server"] != "static") != isolated_backend:
            raise BrowserError("browser_isolation_required")
        EVIDENCE.mkdir(mode=0o700)
        executable = next((name for name in CHROMIUM if Path(name).is_file()), None)
        if not executable:
            raise BrowserError("chromium_unavailable")
        deadline = time.monotonic() + 25
        if not isolated_backend:
            server = static_server(spec)
        wait_for_server(server, deadline)
        with TemporaryDirectory(dir="/tmp", prefix="relay-chrome-") as profile:
            chrome = Chrome(executable, profile, deadline)
            try:
                chrome.attach()
                for width in spec["viewports"]:
                    chrome.viewport(width)
                    status = chrome.navigate(spec["path"])
                    checks = [{"type": "http_status", "passed": isinstance(status, int) and 200 <= status < 400}]
                    for step in spec["actions"]:
                        checks.append({"type": step["type"], "passed": chrome.action(step)})
                    width_css = chrome.evaluate("Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)")
                    valid_width = isinstance(width_css, int) and width_css <= width + 1
                    if spec["require_responsive"]:
                        checks.append({"type": "responsive", "passed": valid_width})
                    result["viewports"].append({"width": width, "height": HEIGHT, "document_width": width_css,
                                                "status": status, "checks": checks})
                if server is not None:
                    stop(server)
                    server = None
                chrome.screenshot()
                result["screenshot"] = True
                result["passed"] = all(check["passed"] for row in result["viewports"] for check in row["checks"])
                if chrome.diagnostics["uncaught_exceptions"]:
                    result["passed"] = False
                    result["error"] = "browser_runtime_error"
                elif not result["passed"]:
                    result["error"] = "browser_assertion_failed"
            finally:
                result["diagnostics"] = chrome.diagnostics
                chrome.close()
    except BrowserError as error:
        result["error"] = str(error)
    except (OSError, ValueError, KeyError):
        result["error"] = "browser_runtime_error"
    finally:
        if server is not None:
            stop(server)
    return result


print(json.dumps(run(json.loads(sys.argv[1]), sys.argv[2:] == ["attach-isolated-server"]), allow_nan=False))
'''
