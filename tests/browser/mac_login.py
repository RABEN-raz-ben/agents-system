"""Run the Mac quick-login browser flow with a disposable Relay and Chrome profiles."""

import argparse
from contextlib import closing
from pathlib import Path
import secrets
import shutil
import socket
import tempfile
import threading
import time

import uvicorn

from backend.app import create_app
from scripts.check_application_preview import chromium_check
from security.mac_login import begin_pairing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="playwright-cli")
    parser.add_argument("--browser-executable", default="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    args = parser.parse_args()
    cli, browser = shutil.which(args.cli), shutil.which(args.browser_executable)
    if not cli or not browser:
        parser.error("Specify the installed Playwright CLI and Chrome executable")

    with tempfile.TemporaryDirectory(prefix="relay-mac-login-") as tmp, closing(socket.socket()) as sock:
        root = Path(tmp)
        pairing = root / "pairing.sqlite3"
        viewer = secrets.token_urlsafe(32)
        settings = dict(DATA_DIR=str(root / "state"), MODEL_PROVIDER="mock", VIEWER_TOKEN=viewer,
                        ADMIN_TOKEN=secrets.token_urlsafe(32), OPERATOR_TOKEN=secrets.token_urlsafe(32))
        app = create_app(settings, mac_login_path=pairing)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        if port == 8780:
            raise RuntimeError("Browser fixture requires a separate port")
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Disposable Relay failed to start")
                time.sleep(0.05)
            chromium_check(Path(__file__).with_suffix(".cjs"), cli, browser,
                           dict(port=port, code=begin_pairing(pairing), viewer=viewer))
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    print("PASS: Chrome pairing, operator sign-in after reopening, fresh profile, replay denial, manual viewer login and forgetting.")


if __name__ == "__main__":
    main()
