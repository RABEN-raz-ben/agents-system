"""Run the disposable invoice scenario through real HTTP and the private broker socket."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import subprocess
from unittest.mock import patch

import httpx

from backend.app import create_app
from execution.broker import Broker, UnixBroker
from execution.protocol import FRAME_LIMIT
from models import Gateway
from tests.test_repository_workflow import InvoiceModel, InvoiceSandbox


def create_repository_fixture(settings):
    root = Path(settings["DATA_DIR"]).parent
    socket = root / "browser-repository.sock"
    config = dict(settings, MODEL_PROVIDER="local", MODEL_LOCAL_NAME="invoice-fixture",
                  MODEL_LOCAL_URL="http://127.0.0.1:1/v1", RELAY_EXECUTION_SOCKET=str(socket),
                  TASK_TOKENS="56000", TASK_TIMEOUT_SECONDS="120", RELAY_AUTOMATIONS_DISABLED="1")
    gateway = Gateway.from_env(config, transport=httpx.MockTransport(InvoiceModel().respond))
    with patch("backend.app.Gateway.from_env", return_value=gateway):
        app = create_app(config)
    return with_browser_broker(app, socket, Broker(root / "browser-repository", InvoiceSandbox(), None,
                                                  repository_catalog=root / "catalog"))


def seed_checkout(root):
    """An owner-installed local mirror, reachable only from the catalog-demo project."""
    source = root / "checkout-fixture"
    source.mkdir()
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    (source / "example.py").write_text("def total():\n    return 67\n")
    for i in range(26):
        (source / f"note-{i:02d}.txt").write_text("Fixture documentation\n")
    subprocess.run(["git", "-C", str(source), "add", "."], check=True)
    subprocess.run(["git", "-C", str(source), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "-c", "commit.gpgSign=false", "commit", "-qm", "Create catalog example"], check=True)
    catalog = root / "catalog/catalog-demo"
    catalog.mkdir(parents=True)
    subprocess.run(["git", "clone", "--bare", "--no-local", "-q", str(source), str(catalog / "sample.git")], check=True)
    return subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()


def with_browser_broker(app, socket, broker):
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(asgi):
        service = UnixBroker(broker)
        server = await asyncio.start_unix_server(service.handle, str(socket), limit=FRAME_LIMIT)
        socket.chmod(0o600)
        try:
            async with previous_lifespan(asgi):
                yield
        finally:
            server.close()
            await server.wait_closed()
            await service.shutdown()
            if broker.delivery is not None:
                await asyncio.to_thread(broker.delivery.close)
            socket.unlink(missing_ok=True)

    app.router.lifespan_context = lifespan
    return app
