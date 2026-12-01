"""Disposable project workbench with real broker source/ZIP handling and one scripted terminal receipt."""

from pathlib import Path

from backend.app import create_app
from execution.broker import Broker
from execution.delivery import DeliveryService
from execution.sandbox import SandboxResult
from tests.browser.repository_fixture import with_browser_broker


class DiagnosticSandbox:
    image = "sha256:" + "a" * 64

    def run(self, files, argv, **options):
        if tuple(argv) != ("node", "--version") or files != {"project.txt": b"First project source"}:
            raise AssertionError("Unexpected diagnostic command or project source")
        return SandboxResult(0, "Scripted Node version for platform QA", "", {}, 10)


def create_platform_fixture(settings):
    root = Path(settings["DATA_DIR"]).parent
    socket = root / "platform.sock"
    app = create_app(dict(settings, RELAY_EXECUTION_SOCKET=str(socket)))
    return with_browser_broker(app, socket, Broker(root / "platform-source", DiagnosticSandbox(), DeliveryService()))
