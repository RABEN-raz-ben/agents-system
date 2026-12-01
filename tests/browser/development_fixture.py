"""A synthetic catalog entry, injected registry transport and scripted command receipts."""

from contextlib import asynccontextmanager
from dataclasses import replace
import hashlib
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.app import create_app
from execution import development_lock
from execution.broker import Broker
from execution.development_cache import DevelopmentCache
from execution.sandbox import SandboxResult
from scripts.accept_development import FILES, VERSION, WHEEL_FILENAME, WHEEL_SHA, WHEEL_URL
from tests.browser.repository_fixture import with_browser_broker


# The scripted sandbox checks staged bytes and never imports or installs a project.
FIXTURE_BYTES = b"Relay development browser fixture. Synthetic package bytes."
FIXTURE_SHA = hashlib.sha256(FIXTURE_BYTES).hexdigest()
IMAGE = "sha256:" + hashlib.sha256(b"Relay browser fixture image").hexdigest()


def project_files():
    return {**FILES, "requirements.lock": FILES["requirements.lock"].replace(WHEEL_SHA, FIXTURE_SHA)}


class BrowserSandbox:
    image = IMAGE

    def run_development(self, files, argv, *, wheels=None, **options):
        expected = {path: source.encode() for path, source in project_files().items()}
        expected_wheels = {WHEEL_FILENAME: FIXTURE_BYTES} if argv[0] == "python" else {}
        if files != expected or (wheels or {}) != expected_wheels:
            raise AssertionError("Unexpected staged development source or dependency bytes")
        if tuple(argv) == ("python", "-m", "unittest", "discover"):
            summary = "-" * 70 + "\nRan 2 tests in 0.001s\n\nFAILED (failures=1)\n"
            return SandboxResult(1, "", summary, {}, 5)
        if tuple(argv) not in {("python", "-m", "compileall", "-q", "."), ("node", "--check", "app.js"),
                                ("dev-check-html", "index.html")}:
            raise AssertionError("Unexpected development build command")
        return SandboxResult(0, "Synthetic command receipt", "", {}, 5)


def create_development_fixture(settings):
    root = Path(settings["DATA_DIR"]).parent
    socket = root / "browser-development.sock"
    app = create_app(dict(settings, RELAY_EXECUTION_SOCKET=str(socket), RELAY_AUTOMATIONS_DISABLED="1"))

    def transport(request):
        if request.method != "GET" or str(request.url) != WHEEL_URL or "Authorization" in request.headers:
            raise AssertionError("Unexpected registry request in the development fixture")
        return httpx.Response(200, stream=httpx.ByteStream(FIXTURE_BYTES))

    def cache(path):
        return DevelopmentCache(path, transport=httpx.MockTransport(transport))

    broker = Broker(root / "browser-development", BrowserSandbox(), None, development_cache=cache)
    with_browser_broker(app, socket, broker)
    previous = app.router.lifespan_context
    key = ("bottle", VERSION)
    synthetic = replace(development_lock.CATALOG[key], sha256=FIXTURE_SHA, size=len(FIXTURE_BYTES))

    @asynccontextmanager
    async def lifespan(asgi):
        with patch.object(development_lock, "CATALOG", {key: synthetic}):
            async with previous(asgi):
                yield

    app.router.lifespan_context = lifespan
    return app
