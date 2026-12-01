"""Measure pinned wheel acquisition or two fresh offline builds through Relay HTTP and its Unix broker."""

import argparse
import asyncio
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from email.parser import BytesParser
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import platform
import re
import secrets
import socket
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from zipfile import ZipFile

import httpx
import uvicorn

from backend.app import create_app
from execution.broker import Broker, UnixBroker
from execution.delivery import DeliveryService
from execution.protocol import FRAME_LIMIT
from execution.sandbox import ContainerSandbox, SandboxError
from scripts.validation_evidence import oci_environment, revision, write_receipt


VERSION = "0.13.4"
WHEEL_SHA = "045684fbd2764eac9cdeb824861d1551d113e8b683d8d26e296898d3dd99a12e"
WHEEL_SIZE = 103807
WHEEL_FILENAME = "bottle-0.13.4-py2.py3-none-any.whl"
WHEEL_URL = "https://files.pythonhosted.org/packages/83/f6/b55ec74cfe68c6584163faa311503c20b0da4c09883a41e8e00d6726c954/" + WHEEL_FILENAME
MARKER = "Bottle 0.13.4 ready"
PROJECT = "bottle-acceptance"
ROUTE = "/api/projects/" + PROJECT + "/engineering"
FILES = {
    "requirements.txt": "bottle==0.13.4\n",
    "requirements.lock": "bottle==0.13.4 --hash=sha256:" + WHEEL_SHA + "\n",
    "app.py": '''from importlib.metadata import version
from pathlib import Path
import os

from bottle import Bottle, static_file

app = Bottle()
ROOT = str(Path(__file__).resolve().parent)


@app.get("/")
def home():
    return static_file("index.html", root=ROOT)


@app.get("/app.js")
def script():
    return static_file("app.js", root=ROOT, mimetype="application/javascript")


@app.get("/api/status")
def status():
    return {"package": "Bottle", "version": version("bottle"), "ready": True}


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "4173")), quiet=True)
''',
    "index.html": '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Package status</title><script defer src="/app.js"></script></head>
<body><main><h1>Package status</h1><p id="status">Loading</p></main></body></html>
''',
    "app.js": '''async function loadStatus() {
  const response = await fetch("/api/status");
  if (!response.ok) throw new Error("Status request failed");
  const status = await response.json();
  if (status.ready === true) {
    document.getElementById("status").textContent = status.package + " " + status.version + " ready";
  }
}
loadStatus();
''',
    # These checks are supervisor-authored. They run only inside the development sandbox.
    "test_app.py": '''import http.client
from importlib.metadata import version
import json
from threading import Thread
import unittest
from wsgiref.simple_server import make_server

from app import app


class InstalledAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server("127.0.0.1", 0, app)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=2)
        cls.server.server_close()

    def request(self, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            return response.getheader("Content-Type"), response.read().decode()
        finally:
            connection.close()

    def test_installed_distribution_and_json_endpoint(self):
        self.assertEqual(version("bottle"), "0.13.4")
        media, body = self.request("/api/status")
        self.assertIn("application/json", media)
        self.assertEqual(json.loads(body), {"package": "Bottle", "version": "0.13.4", "ready": True})

    def test_frontend_uses_the_json_endpoint(self):
        media, html = self.request("/")
        self.assertIn("text/html", media)
        self.assertIn('id="status">Loading', html)
        self.assertIn('src="/app.js"', html)
        media, javascript = self.request("/app.js")
        self.assertIn("javascript", media)
        self.assertIn('fetch("/api/status")', javascript)
''',
}


class ObservedDelivery(DeliveryService):
    """Remember the last URL actually issued by this disposable loopback listener."""
    last_url = None

    def publish(self, *args, **kwargs):
        result = super().publish(*args, **kwargs)
        self.last_url = result["download_url"]
        return result


class CriterionFailed(Exception):
    pass


def require(passed, code):
    if not passed:
        raise CriterionFailed(code)


@asynccontextmanager
async def services(root, sandbox, *, broker_factory=Broker, model_settings=None, client_role='ADMIN'):
    # Bind both listeners before starting the application. No ambient Relay settings,
    # image provisioning, provider credentials or model route enter these fixtures.
    path = root / "broker.sock"
    delivery = ObservedDelivery()
    endpoint = UnixBroker(broker_factory(root / "broker", sandbox, delivery))
    broker_server = await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT)
    path.chmod(0o600)
    config = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    app = create_app({"MODEL_PROVIDER": "mock", **(model_settings or {}), **config, "DATA_DIR": str(root / "state"),
                      "RELAY_AUTOMATIONS_DISABLED": "1", "RELAY_EXECUTION_SOCKET": str(path)})
    try:
        with closing(socket.socket()) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            http = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, lifespan="on"))
            task = asyncio.create_task(http.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not http.started:
                        if task.done():
                            raise CriterionFailed("relay_http_startup_failed")
                        await asyncio.sleep(0.025)
                async with httpx.AsyncClient(base_url=url, timeout=75, follow_redirects=False, trust_env=False,
                                             headers={"Authorization": "Bearer " + config[client_role + "_TOKEN"]}) as client:
                    yield client, delivery
            finally:
                http.should_exit = True
                await task
    finally:
        broker_server.close()
        await broker_server.wait_closed()
        await endpoint.shutdown()
        await asyncio.to_thread(delivery.close)


async def action(client, operation, args, *, approved=False):
    body = {"operation": operation, "arguments": args}
    if approved:
        reviewed = (await client.post(ROUTE + "/approval", json=body)).raise_for_status().json()
        require(reviewed["project"] == PROJECT and reviewed["operation"] == operation and reviewed["arguments"] == args,
                "approval_scope_mismatch")
        if operation == "environment.acquire":
            plan = reviewed["review"]
            require(all(plan[k] == v for k, v in args.items()) and len(plan["packages"]) == 1,
                    "approval_does_not_match_environment_plan")
            wheel = plan["packages"][0]
            check_package(wheel)
            require(wheel["url"] == WHEEL_URL, "approval_destination_mismatch")
        body["approval"] = reviewed["approval"]
    result = (await client.post(ROUTE + "/actions", json=body)).raise_for_status().json()
    if operation == "environment.acquire":
        replay = await client.post(ROUTE + "/actions", json=body)
        require(replay.status_code == 403 and replay.json().get("code") == "approval_required",
                "consumed_approval_replayed")
    return result


def check_package(row):
    require(row["filename"] == WHEEL_FILENAME and row["sha256"] == WHEEL_SHA and row["size"] == WHEEL_SIZE,
            "unexpected_registry_artifact")


def check_cached_artifact(root):
    # Independently read the disposable broker's CAS object. This supervisor never
    # imports a wheel or adds it to the host interpreter's package path.
    matches = list(root.rglob("wheel-" + WHEEL_SHA))
    require(len(matches) == 1 and matches[0].is_file() and not matches[0].is_symlink()
            and matches[0].stat().st_size == WHEEL_SIZE, "missing_downloaded_object")
    data = matches[0].read_bytes()
    require(sha256(data).hexdigest() == WHEEL_SHA, "cached_object_digest_mismatch")
    with ZipFile(BytesIO(data)) as archive:
        metadata = archive.getinfo("bottle-0.13.4.dist-info/METADATA")
        require(0 < metadata.file_size <= 65536, "wheel_metadata_size_mismatch")
        headers = BytesParser().parsebytes(archive.read(metadata), headersonly=True)
        require(headers["Name"].lower() == "bottle" and headers["Version"] == VERSION,
                "wheel_metadata_identity_mismatch")


async def verify_archive(build, expected_url):
    info = build["artifact"]
    require(info["kind"] == "source-zip" and info["files"] == len(FILES) and 0 < info["bytes"] <= 65536,
            "invalid_build_artifact")
    locator = build["delivery"]["download_url"]
    require(locator == expected_url, "unexpected_delivery_origin")
    url = urlsplit(locator)
    require(url.scheme == "http" and url.hostname == "127.0.0.1" and url.port and not url.username
            and not url.password and not url.query and not url.fragment
            and re.fullmatch(r"/d/[A-Za-z0-9_-]{43}/project\.zip", url.path), "unexpected_delivery_origin")
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5) as client:
        async with client.stream("GET", locator) as response:
            response.raise_for_status()
            payload = bytearray()
            async for chunk in response.aiter_bytes():
                require(len(payload) + len(chunk) <= info["bytes"], "oversized_archive")
                payload.extend(chunk)
    require(len(payload) == info["bytes"] and sha256(payload).hexdigest() == info["sha256"], "download_digest_mismatch")
    with ZipFile(BytesIO(payload)) as archive:
        require(sorted(archive.namelist()) == sorted(FILES), "unexpected_archive_inventory")
        for path, source in FILES.items():
            entry = archive.getinfo(path)
            expected = source.encode()
            require(entry.file_size == len(expected) and archive.read(entry) == expected, "archive_contents_mismatch")
    return info["sha256"]


def check_commands(action_name, steps):
    commands = {
        "build": [["python", "-m", "compileall", "-q", "."], ["node", "--check", "app.js"],
                  ["dev-check-html", "index.html"]],
        "test": [["python", "-m", "unittest", "discover"]],
        "lint": [["dev-lint-py"], ["dev-lint-js", "app.js"]],
    }
    require([step["argv"] for step in steps] == commands[action_name] and
            all(type(step["exit_code"]) is int and step["exit_code"] == 0 for step in steps),
            "required_commands_incomplete")


def check_serve(result):
    browser = result["browser"]
    require(browser["passed"] is True and browser["isolated_backend"] is True, "isolated_frontend_failed")
    require([row["width"] for row in browser["viewports"]] == [390, 1280], "missing_browser_viewports")
    for row in browser["viewports"]:
        require(row["status"] == 200 and any(a["type"] == "expect_text" and a["passed"] is True for a in row["checks"])
                and all(a["passed"] is True for a in row["checks"]), "browser_assertion_missing")


async def exercise(root, sandbox, tier, image, observation, *, proxy=None):
    factory = Broker
    if proxy is not None:
        from execution.development_cache import DevelopmentCache, registry_transport

        def factory(directory, runner, delivery):
            return Broker(directory, runner, delivery, development_cache=lambda path:
                          DevelopmentCache(path, transport_factory=lambda: registry_transport(proxy)))

    async with services(root, sandbox, broker_factory=factory) as (client, delivery):
        (await client.post("/api/projects", json={"id": PROJECT, "title": "Disposable locked Bottle service"})).raise_for_status()
        await action(client, "files.import", {"files": FILES}, approved=True)
        inventory = await action(client, "environment.inspect", {})
        require(inventory["profile"] == "bottle-web" and set(inventory["actions"]) >= {"build", "test", "lint", "serve"},
                "incorrect_environment_plan")
        package, = inventory["packages"]
        check_package(package)
        require(package["name"] == "bottle" and package["version"] == VERSION and package["url"] == WHEEL_URL,
                "unreviewed_catalog_package")
        pins = {name: inventory[name] for name in ("revision", "lock_id")}
        require(all(re.fullmatch("[0-9a-f]{64}", value) for value in pins.values()), "invalid_plan_pins")
        observation.update(pins)
        require(inventory["approved"] is False, "fresh_project_unexpectedly_approved")
        denied = await client.post(ROUTE + "/actions", json={"operation": "environment.acquire", "arguments": pins})
        require(denied.status_code == 403 and denied.json().get("code") == "approval_required",
                "unapproved_download_accepted")
        for cached in (False, True):
            acquired = await action(client, "environment.acquire", pins, approved=True)
            pkg, = acquired["packages"]
            check_package(pkg)
            require(acquired["approved"] is True and acquired["lock_id"] == pins["lock_id"]
                    and acquired["revision"] == pins["revision"] and pkg["cached"] is cached, "cache_receipt_mismatch")
        check_cached_artifact(root / "broker")
        approved_plan = await action(client, "environment.inspect", {})
        require(approved_plan["approved"] is True and all(approved_plan[k] == v for k, v in pins.items()),
                "approved_lock_unavailable")
        observation["acquisition"] = {
            "name": "bottle", "version": VERSION, "first_download_bytes": WHEEL_SIZE,
            "filename": WHEEL_FILENAME, "sha256": WHEEL_SHA, "wheel_metadata_verified": True,
            "unauthorized_request_denied": True, "approval_replays_denied": 2, "cache_hit_after_reapproval": True,
        }
        if tier == "acquisition":
            return
        archive_hash = None
        for trial in range(1, 3):
            iteration = {"trial": trial, "completed": []}
            observation["rounds"].append(iteration)
            for name in ("build", "lint", "test", "serve"):
                args = {**pins, "action": name}
                if name == "serve":
                    args["expect_text"] = MARKER
                result = await action(client, "environment.run", args)
                require(result["ok"] is True and result["image_id"] == image and result["action"] == name
                        and result["revision"] == pins["revision"] and result["lock_id"] == pins["lock_id"],
                        "action_receipt_mismatch")
                if name == "serve":
                    check_serve(result)
                    iteration["browser_widths"] = [390, 1280]
                else:
                    check_commands(name, result["steps"])
                    if name == "build":
                        sha = await verify_archive(result, delivery.last_url)
                        require(archive_hash in {None, sha}, "nonreproducible_build")
                        archive_hash = iteration["archive_sha256"] = sha
                    if name == "test":
                        counts = result["tests"]
                        require(counts["run"] == 2 and all(counts.get(k) == 0 for k in (
                            "errors", "failures", "skipped")), "application_tests_incomplete")
                        iteration["passed_tests"] = 2
                iteration["completed"].append(name)


def measure(tier, allow, image, cloud_registry_proxy=False):
    sha, dirty = revision()
    command = ["python", "-m", "scripts.accept_development", tier]
    if allow:
        command.append("--allow-wheel-download")
    if cloud_registry_proxy:
        command.append("--cloud-registry-proxy")
    if image:
        command.extend(["--image", image])
    command.extend(["--output", f"output/validation/development-{tier}.json"])
    receipt = {"schema_version": 1, "suite": "development-" + tier, "fixture": "bottle-status-v1",
               "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "commit_sha": sha, "dirty_before": dirty, "image_id": image, "command": command,
               "environment": {"system": platform.system(), "architecture": platform.machine(),
                               "python": platform.python_version()}, "model": {"provider": "none", "calls": 0},
               "actor": "Codex fixture; Relay HTTP, broker and cache", "executed": False, "blockers": [], "rounds": []}
    t0 = time.monotonic()
    sandbox = None
    proxy = os.environ.get("HTTPS_PROXY") if cloud_registry_proxy else None
    receipt["registry_route"] = "operator_selected_cloud_proxy" if cloud_registry_proxy else "direct"
    if cloud_registry_proxy and not proxy:
        receipt["blockers"].append("cloud_registry_proxy_unavailable")
    if not allow:
        receipt["blockers"].append("explicit_wheel_download_opt_in_required")
    if tier == "runtime":
        if image is None:
            receipt["blockers"].append("immutable_local_image_id_required")
        else:
            try:
                options = oci_environment(image)
                sandbox = ContainerSandbox(image=image, socket_path=options["RELAY_TEST_DOCKER_SOCKET"])
            except SandboxError as error:
                blocker = {"Container engine lacks required isolation or cgroup v2 limits": "required_oci_isolation_or_cgroups_unavailable",
                           "The pinned sandbox image is unavailable locally": "local_image_unavailable"}
                receipt["blockers"].append(blocker.get(str(error), "local_engine_unavailable"))
    if receipt["blockers"]:
        receipt["status"] = "BLOCKED"
    else:
        receipt.update(executed=True, status="FAILED")
        try:
            with TemporaryDirectory(prefix="relay-env-", dir="/tmp") as directory:
                asyncio.run(exercise(Path(directory), sandbox, tier, image, receipt, proxy=proxy))
            receipt["status"] = "VERIFIED"
        except CriterionFailed as error:
            receipt["reason"] = str(error)
        except httpx.HTTPStatusError as error:
            try:
                code = error.response.json().get("code")
            except (ValueError, AttributeError):
                code = None
            receipt["http_status"] = error.response.status_code
            if code == "download_failed":
                receipt.update(status="BLOCKED", blockers=["approved_public_registry_unavailable"])
            else:
                receipt["reason"] = code if code in {"digest_mismatch", "size_mismatch", "conflict", "download_denied"} else "relay_http_error"
        except Exception as error:
            receipt["reason"] = type(error).__name__
    end, receipt["dirty_after"] = revision()
    if end != sha or not dirty and receipt["dirty_after"]:
        receipt.update(status="FAILED", reason="checkout_changed_during_gate")
    receipt["duration_seconds"] = round(time.monotonic() - t0, 3)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tier", choices=("acquisition", "runtime"))
    parser.add_argument("--allow-wheel-download", action="store_true", help="Permit the one fixed public wheel transfer")
    parser.add_argument("--cloud-registry-proxy", action="store_true",
                        help="Use this Cloud host's HTTPS_PROXY only for the approved public wheel")
    parser.add_argument("--image", help="Preinstalled immutable Docker execution image for runtime")
    parser.add_argument("--output", required=True, type=Path, help="Fresh sanitized evidence file")
    args = parser.parse_args()
    if os.path.lexists(args.output) or args.image and (
        args.tier != "runtime" or not re.fullmatch("sha256:[0-9a-f]{64}", args.image)
    ):
        parser.error("Use a fresh output path and an immutable image ID only for runtime")
    receipt = measure(args.tier, args.allow_wheel_download, args.image, args.cloud_registry_proxy)
    write_receipt(args.output, receipt)
    print(receipt["suite"], receipt["status"])
    return {"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[receipt["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
