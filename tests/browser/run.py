"""Launch a disposable loopback instance and test it using Chrome and playwright-cli."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import httpx

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cli", default="playwright-cli", help="Installed playwright-cli executable"
    )
    parser.add_argument("--screenshot", type=Path, help="Optional completed Hebrew conversation screenshot")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="relay-browser-") as tmp, closing(
        socket.socket()
    ) as sock:
        root = Path(tmp)
        key = secrets.token_urlsafe(32)
        settings = dict(
            DATA_DIR=str(root / "state"),
            MODEL_PROVIDER="mock",
            MODEL_ROUTES="{}",
            MODEL_FALLBACK="",
            MODEL_MOCK_DELAY_MS="800",
            WORKBENCH_AGENT_PROFILES="",
            ADMIN_TOKEN=key,
            OPERATOR_TOKEN=secrets.token_urlsafe(32),
            VIEWER_TOKEN=secrets.token_urlsafe(32),
        )
        # A source checkout's .env and any model credentials stay outside this isolated factory.
        factory = root / "browser_fixture.py"
        factory.write_text(
            "from backend.app import create_app\ndef app():\n    return create_app("
            + repr(settings)
            + ")\n"
        )
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "--app-dir",
                str(root),
                "--factory",
                "browser_fixture:app",
                "--fd",
                str(sock.fileno()),
                "--no-access-log",
                "--log-level",
                "warning",
            ],
            pass_fds=(sock.fileno(),),
            cwd=ROOT,
        )
        session = "relay-" + secrets.token_hex(5)

        def cli(*parts):
            result = subprocess.run(
                [args.cli, "--session", session, *parts],
                cwd=root,
                text=True,
                capture_output=True,
                timeout=100,
            )
            if result.returncode or "### Error" in result.stdout:
                raise RuntimeError(
                    (result.stderr + result.stdout)[-2400:].replace(
                        key, "[fixture key]"
                    )
                )
            return result.stdout

        try:
            with httpx.Client(trust_env=False, timeout=0.6) as client:
                for _ in range(20):
                    try:
                        if client.get(url + "/healthz").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    if server.poll() is not None:
                        raise RuntimeError("Server exited during startup")
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Server failed readiness")
            flow = root / "console.js"
            # playwright-cli evaluates the callback as an expression inside parentheses.
            source = (
                Path(__file__)
                .with_name("console.js")
                .read_text()
                .strip()
                .removesuffix(";")
            )
            screenshot = str(args.screenshot.resolve()) if args.screenshot else None
            flow.write_text(source.replace("FIXTURE_ROLE_KEY", json.dumps(key)).replace(
                "FIXTURE_SCREENSHOT_PATH", json.dumps(screenshot)
            ))
            cli("open", url, "--browser", "chrome")
            cli("snapshot")
            result = cli("run-code", "--filename", str(flow))
            outcome = result.split("### Ran Playwright code")[0].replace(
                key, "[fixture key]"
            )
            if "RELAY_BROWSER_PASS" not in outcome:
                raise RuntimeError(
                    f"Chrome scenarios did not complete: {outcome[:1200]}"
                )
            # The CLI gives each native confirmation dialog its own browser command.
            approve = "async page => page.getByRole('button', {name:'Approve deletion', exact:true}).click()"
            file_path = "/api/projects/empty-project/files/read"
            with httpx.Client(
                base_url=url,
                headers={"Authorization": "Bearer " + key},
                trust_env=False,
            ) as client:
                cli("run-code", approve)
                cli("dialog-dismiss")
                read = client.post(file_path, json={"path": "audit-proof.txt"})
                if (
                    read.status_code != 200
                    or read.json()["content"] != "קובץ בדיקה זמני"
                ):
                    raise RuntimeError(
                        "File changed after the operator dismissed the confirmation"
                    )
                cli("run-code", approve)
                cli("dialog-accept")
                cli("run-code", "async page => page.getByText(/executed ·/).waitFor()")
                if (
                    client.post(file_path, json={"path": "audit-proof.txt"}).status_code
                    != 404
                ):
                    raise RuntimeError("Approved test file is still readable")
            print(
                "Chrome E2E passed: RTL, project selection, shared document, worker tree, follow-up draft, "
                "active cancellation, in-flight project switch, recipe run, file approval, English mobile layout, "
                "persistent conversations, SSE plan progress, checkpoint resume and conversational follow-up (Mock)."
            )
        finally:
            try:
                cli("close")
            finally:
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    main()
