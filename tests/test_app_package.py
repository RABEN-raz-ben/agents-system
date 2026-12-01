"""Independent download, offline installation, role enforcement and state recovery."""

from contextlib import closing, contextmanager
import copy
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.parse import urlsplit
from zipfile import ZipFile

from execution.app_package import package_files, release_id
from execution.app_schema import revision
from execution.delivery import DeliveryService


def inventory():
    return {
        "title": "Observatory instruments", "locale": "en", "resource": "instruments",
        "singular": "Instrument", "plural": "Instruments",
        "fields": [
            {"key": "name", "label": "Name", "type": "text", "required": True},
            {"key": "state", "label": "State", "type": "choice", "options": ["stored", "active"], "required": True},
        ],
        "search": ["name"], "filters": ["state"], "dashboard_group": "state",
        "tests": [{"name": "Valid instrument", "record": {"name": "Clock", "state": "active"}, "valid": True},
                  {"name": "Missing name", "record": {"state": "stored"}, "valid": False}],
    }


def download(service, spec):
    receipt = service.publish("synthetic-observatory", package_files(spec), entry=None)
    url = urlsplit(receipt["download_url"])
    with closing(HTTPConnection(url.hostname, url.port, timeout=3)) as connection:
        connection.request("GET", url.path)
        response = connection.getresponse()
        if response.status != 200:
            raise AssertionError("Private delivery failed")
        payload = response.read()
    if sha256(payload).hexdigest() != receipt["sha256"] or len(payload) != receipt["bytes"]:
        raise AssertionError("Source bytes do not match their receipt")
    return payload


def cli(root, *args, script="run.py", cwd=None):
    return subprocess.run([sys.executable, "-I", "-S", "-B", str(root / script), *args],
                          env={"LANG": "C.UTF-8"}, cwd=cwd or root.parent, timeout=10, capture_output=True)


def request(url, route, *, data=None, auth=None):
    headers = {"Origin": "http://" + url.netloc}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if auth:
        headers["Cookie"], headers["X-CSRF-Token"] = auth
    with closing(HTTPConnection(url.hostname, url.port, timeout=2)) as connection:
        connection.request("GET" if data is None else "POST", url.path + route,
                           None if data is None else json.dumps(data).encode(), headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read()), response.getheader("Set-Cookie")


def login(url, state, role):
    secret = (state / (role + ".pass")).read_text().strip()
    status, session, cookie = request(url, "api/login", data={"role": role, "password": secret})
    if status != 200 or session.get("role") != role or not cookie:
        raise AssertionError("Expected role login")
    return cookie.split(";", 1)[0], session["csrf"]


@contextmanager
def running(root, state, ttl=20):
    address = state / "open-url.txt"
    before = address.read_text() if address.exists() else ""
    process = subprocess.Popen([sys.executable, "-I", "-S", "-B", str(root / "run.py"), "serve",
                                "--state", str(state), "--ttl-seconds", str(ttl)], cwd=root.parent,
                               env={"LANG": "C.UTF-8"}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("Installed worker exited before readiness")
            raw = address.read_text() if address.exists() else ""
            if raw and raw != before:
                url = urlsplit(raw.strip())
                if url.hostname != "127.0.0.1":
                    raise AssertionError("Installed worker must use loopback")
                try:
                    ready = request(url, "health")[:2] == (200, {"status": "ready"})
                except OSError:
                    ready = False
                if ready:
                    yield url, process
                    return
            time.sleep(0.03)
        raise AssertionError("Installed worker failed its readiness check")
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


class PortableApplicationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = DeliveryService()
        self.addCleanup(self.service.close)
        self.spec = inventory()

    def extract(self, spec, name):
        root = self.root / name
        with ZipFile(BytesIO(download(self.service, spec))) as archive:
            self.assertEqual(set(archive.namelist()), {"README.md", "app.json",
                             "app_schema.py", "app_server.py", "app_ui.py", "run.py", "test_application.py",
                             "release.json"})
            archive.extractall(root)
        return root

    def test_exact_repeatable_source_release_and_tamper_detection(self):
        self.assertEqual(download(self.service, self.spec), download(self.service, dict(reversed(self.spec.items()))))
        extracted = self.extract(self.spec, "release")
        manifest = json.loads((extracted / "release.json").read_bytes())
        self.assertEqual(manifest["schema_revision"], revision(self.spec))
        self.assertEqual(manifest["release_id"], release_id(self.spec))
        self.assertEqual(manifest["files"], {file.name: sha256(file.read_bytes()).hexdigest()
                         for file in extracted.iterdir() if file.name != "release.json"})
        result = cli(extracted, "verify")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["tests_passed"], 2)
        self.assertEqual(cli(extracted, script="test_application.py").returncode, 0)
        with (extracted / "app_ui.py").open("ab") as writer:
            writer.write(b"\n")
        self.assertNotEqual(cli(extracted, "verify").returncode, 0)
        with self.assertRaises(ValueError):
            package_files({**self.spec, "server": "custom project code"})

    def test_offline_install_update_restart_and_recovery(self):
        old = self.extract(self.spec, "release1")
        new_spec = copy.deepcopy(self.spec)
        new_spec["fields"].append({"key": "notes", "label": "Notes", "type": "text", "required": False})
        new = self.extract(new_spec, "release2")
        self.assertNotEqual(release_id(self.spec), release_id(new_spec))
        state, backup = self.root / "data", self.root / "before-update"
        self.assertNotEqual(cli(old, "install", "--state", old / "data").returncode, 0)
        self.assertEqual(cli(old, "install", "--state", "../data", cwd=old).returncode, 0)
        keys = [(state / name).read_bytes() for name in ("editor.pass", "reader.pass")]
        self.assertTrue(keys[0] != keys[1])
        self.assertEqual(cli(old, "install", "--state", state).returncode, 0)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) & 0o077 == 0 for p in [state, *state.iterdir()]))
        with running(old, state) as (url, _):
            self.assertEqual(request(url, "api/records")[0], 401)
            editor, reader = login(url, state, "editor"), login(url, state, "reader")
            row = {"name": "Transit telescope", "state": "active"}
            self.assertEqual(request(url, "api/records", auth=reader, data=row)[0], 403)
            self.assertEqual(request(url, "api/records", auth=editor, data=row)[:2], (201, {"id": 1, **row}))
            self.assertEqual(request(url, "api/records", auth=reader)[1]["total"], 1)
            self.assertNotEqual(cli(old, "install", "--state", state).returncode, 0)
        self.assertNotEqual(cli(new, "install", "--state", state).returncode, 0)
        self.assertNotEqual(cli(new, "migrate", "--state", state, "--from-revision", "0" * 64,
                                "--backup", backup).returncode, 0)
        self.assertFalse(backup.exists())
        occupied = self.root / "already-used"
        occupied.mkdir()
        self.assertNotEqual(cli(new, "migrate", "--state", state, "--from-revision", revision(self.spec),
                                "--backup", occupied).returncode, 0)
        self.assertEqual(list(occupied.iterdir()), [])
        self.assertEqual(cli(old, "install", "--state", state).returncode, 0)
        result = cli(new, "migrate", "--state", state, "--from-revision", revision(self.spec), "--backup", backup)
        self.assertEqual(result.returncode, 0, result.stderr)
        for snapshot, release, updated in ((state, new, True), (backup, old, False)):
            self.assertTrue(keys == [(snapshot / name).read_bytes() for name in ("editor.pass", "reader.pass")])
            with running(release, snapshot) as (url, _):
                record = request(url, "api/records/1", auth=login(url, snapshot, "reader"))
                self.assertEqual(record[:2], (200, {"id": 1, **row, **({"notes": None} if updated else {})}))
        artifact = download(self.service, new_spec)
        self.assertTrue(all(key.strip() not in artifact for key in keys))
        self.assertNotIn(b"Transit telescope", artifact)

    def test_expired_worker_releases_instance_lock(self):
        release = self.extract(self.spec, "release")
        state = self.root / "state"
        self.assertEqual(cli(release, "install", "--state", state).returncode, 0)
        with running(release, state, ttl=1) as (_, process):
            process.wait(timeout=4)
        self.assertEqual(cli(release, "install", "--state", state).returncode, 0)
