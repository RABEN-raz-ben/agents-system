"""Cloud supervisor gates against disposable SQLite databases and real loopback workers."""

from concurrent.futures import ThreadPoolExecutor
import asyncio
import copy
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx

from execution.app_runtime import AppRuntime
from execution.app_schema import AppStore, revision
from execution.client import BrokerClient
from execution.protocol import ExecutionError, VERSION, digest


SPEC = {
    "title": "Samples", "locale": "en", "resource": "samples", "singular": "Sample", "plural": "Samples",
    "fields": [
        {"key": "name", "label": "Name", "type": "text", "required": True},
        {"key": "state", "label": "State", "type": "choice", "required": True, "options": ["Ready", "Used"]}],
    "search": ["name"], "filters": ["state"], "dashboard_group": "state",
    "tests": [{"name": "Accept named sample", "record": {"name": "One", "state": "Ready"}, "valid": True},
              {"name": "Require a name", "record": {"state": "Used"}, "valid": False}],
}


class AppRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "apps"
        self.app = AppRuntime(self.root)
        self.addCleanup(self.app.close)
        self.http = self.enterContext(httpx.Client(trust_env=False, timeout=2))

    def expect(self, code, function):
        with self.assertRaises(ExecutionError) as err:
            function()
        self.assertEqual(err.exception.code, code)

    def propose(self, project="one", spec=None, base=None):
        result = self.app.dispatch(project, "application.propose", {"base_revision": base, "spec": spec or SPEC})
        return {k: result[k] for k in ("base_revision", "candidate_revision")}

    def install(self, project="one"):
        proof = self.propose(project)
        return self.app.dispatch(project, "application.adopt", proof)["revision"]

    def test_retry_review_and_stale_followup_preserve_installed_data(self):
        proof = self.propose()
        self.assertEqual(self.propose(), proof)
        self.expect("review_expired", lambda: self.app.dispatch("other", "application.review", proof))
        self.assertEqual(self.app.dispatch("one", "application.review", proof)["tests"]["passed"], 2)
        previous = self.app.dispatch("one", "application.adopt", proof)["revision"]
        self.assertEqual(self.app.dispatch("one", "application.adopt", proof)["revision"], previous)
        self.expect("unchanged_application", lambda: self.propose(base=previous))
        path = self.root / (digest(b"one") + ".sqlite")
        conn = sqlite3.connect(path)
        self.addCleanup(conn.close)
        record = AppStore(conn).create({"name": "Keep", "state": "Ready"})
        updated = copy.deepcopy(SPEC)
        updated["fields"].append({"key": "note", "label": "Note", "type": "text", "required": False})
        p2 = self.propose(spec=updated, base=previous)
        incompatible = copy.deepcopy(SPEC)
        incompatible["resource"] = "substituted"
        self.expect("incompatible_migration", lambda: self.propose(spec=incompatible, base=previous))
        alt = dict(SPEC, title="Alternative")
        stale = self.propose(spec=alt, base=previous)
        self.app.dispatch("one", "application.adopt", p2)
        self.expect("conflict", lambda: self.app.dispatch("one", "application.adopt", stale))
        saved = AppStore(conn).get(record["id"])
        self.assertEqual((saved["id"], saved["name"], saved["note"]), (record["id"], "Keep", None))
        self.assertEqual(self.app.dispatch("one", "application.inspect", {})["revision"], revision(updated))

    def test_concurrent_supervisors_cannot_both_adopt_different_initial_schemas(self):
        choices = [self.propose(), self.propose(spec=dict(SPEC, title="Another"))]
        def choose(proof):
            try:
                return AppRuntime(self.root).dispatch("one", "application.adopt", proof)["status"]
            except ExecutionError as error:
                return error.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(choose, choices)), ["adopted", "conflict"])

    def test_candidate_gc_project_capacity_and_live_capacity(self):
        with patch("execution.app_runtime.MAX_CANDIDATES", 1):
            expired = self.propose()
            retained = self.propose(spec=dict(SPEC, title="Retained"))
        self.expect("review_expired", lambda: self.app.dispatch("one", "application.review", expired))
        self.app.dispatch("one", "application.adopt", retained)
        other = self.propose("two")
        with patch("execution.app_runtime.MAX_PROJECTS", 1):
            self.expect("limit", lambda: self.app.dispatch("two", "application.adopt", other))
        self.assertIsNone(self.app.dispatch("two", "application.inspect", {})["revision"])
        rev = self.app.dispatch("two", "application.adopt", other)["revision"]
        self.app.dispatch("two", "application.start", {"revision": rev})
        with patch("execution.app_runtime.MAX_LIVE", 1):
            self.expect("limit", lambda: self.app.dispatch("one", "application.start", {"revision": retained["candidate_revision"]}))
        self.assertEqual(self.app.dispatch("two", "application.status", {})["health"], "ready")

    def test_invalid_and_failing_specs_create_no_candidate(self):
        spec = copy.deepcopy(SPEC)
        spec["tests"][0]["record"].pop("name")
        self.expect("checks_failed", lambda: self.propose(spec=spec))
        self.expect("invalid_spec", lambda: self.propose(spec=dict(SPEC, command="unregistered")))
        self.assertEqual(self.app.dispatch("one", "application.inspect", {})["candidates"], [])

    def test_separate_workers_credentials_binding_restart_and_failure_rollback(self):
        rev = self.install()
        self.install("two")
        original = self.app.dispatch("one", "application.start", {"revision": rev})
        other = self.app.dispatch("two", "application.start", {"revision": rev})
        self.assertEqual(self.app.dispatch("one", "application.status", {})["health"], "ready")
        with patch.object(self.app, "_healthy", return_value=False):
            self.assertEqual(self.app.dispatch("one", "application.status", {})["health"], "unavailable")
        old_state = {"revision": rev, "instance_id": original["instance_id"]}
        self.assertEqual(self.http.get(original["url"] + "health").json(), {"status": "ready"})
        access = self.app.dispatch("one", "application.access", {"_expected_state": old_state})
        wrong = self.http.post(other["url"] + "api/login", headers={"Origin": other["url"].rsplit("/", 2)[0]}, json={"role": "editor", "password": access["credentials"]["editor"]})
        self.assertEqual(wrong.status_code, 401)
        first = self.http.post(original["url"] + "api/login", headers={"Origin": original["url"].rsplit("/", 2)[0]}, json={"role": "editor", "password": access["credentials"]["editor"]})
        self.assertEqual(first.status_code, 200)
        altered = self.propose(base=rev, spec=dict(SPEC, title="Revised"))
        self.expect("app_running", lambda: self.app.dispatch("one", "application.adopt", altered))
        with patch.object(self.app, "_ready", side_effect=ExecutionError("app_unavailable", "injected")):
            self.expect("app_unavailable", lambda: self.app.dispatch("one", "application.restart", {"revision": rev}))
        self.assertEqual(self.app.dispatch("one", "application.status", {})["instance_id"], original["instance_id"])
        self.assertEqual(self.http.get(original["url"] + "health").status_code, 200)
        second = AppRuntime(self.root)
        self.addCleanup(second.close)
        new = second.dispatch("one", "application.restart", {"revision": rev, "_expected_state": old_state})
        self.assertNotEqual(new["instance_id"], original["instance_id"])
        self.assertNotEqual(new["url"], original["url"])
        self.expect("conflict", lambda: self.app.dispatch("one", "application.stop", {"_expected_state": old_state}))
        self.expect("conflict", lambda: self.app.dispatch("one", "application.access", {"_expected_state": old_state}))
        for op in ("inspect", "logs", "status"):
            safe = json.dumps(self.app.dispatch("one", "application." + op, {}))
            for secret in [access["url"].split("/")[-2], *access["credentials"].values()]:
                self.assertNotIn(secret, safe)
        self.app.dispatch("one", "application.stop", {})
        self.expect("app_stopped", lambda: self.app.dispatch("one", "application.access", {}))
        self.assertEqual(self.http.get(other["url"] + "health").status_code, 200)

    def test_expiry_survives_supervisor_process_death(self):
        rev = self.install()
        command = """
import json, os, sys
from execution.app_runtime import AppRuntime
app = AppRuntime(sys.argv[1], ttl_seconds=2)
print(json.dumps(app.dispatch('one', 'application.start', {'revision':sys.argv[2]})), flush=True)
os._exit(0)
"""
        process = subprocess.run([sys.executable, "-c", command, str(self.root), rev],
                                 capture_output=True, timeout=8, check=True)
        url = json.loads(process.stdout)["url"]
        self.assertEqual(self.http.get(url + "health").status_code, 200)
        # The hard child alarm must work while no broker calls collect state.
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                self.http.get(url + "health")
            except httpx.TransportError:
                break
            time.sleep(.09)
        else:
            self.fail("Worker still answered after its lifetime")
        self.assertEqual(self.app.dispatch("one", "application.status", {})["status"], "stopped")

    def test_private_database_alias_is_rejected(self):
        self.install()
        original = self.root / (digest(b"one") + ".sqlite")
        foreign = self.root / (digest(b"two") + ".sqlite")
        os.link(original, foreign)
        try:
            self.expect("app_storage", lambda: self.app.dispatch("two", "application.inspect", {}))
        finally:
            foreign.unlink()
        foreign.symlink_to(original)
        self.expect("app_storage", lambda: self.app.dispatch("two", "application.inspect", {}))

    def test_managed_only_cli_denies_other_capabilities_and_serves_trusted_release(self):
        private = self.root.parent
        address = private / "broker.sock"
        storage = private / "broker"
        command = [sys.executable, "-m", "execution.broker", "--socket", str(address),
                   "--root", str(storage), "--managed-apps-only"]
        env = dict(os.environ, PATH=str(private / "empty"), DOCKER_HOST="unix:///nonexistent")
        proc = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 6
            while not address.is_socket():
                if proc.poll() is not None:
                    self.fail("App-only broker failed at startup: " + proc.stderr.read(2048).decode())
                if time.monotonic() >= deadline:
                    self.fail("App-only broker did not open its socket")
                time.sleep(.03)
            client = BrokerClient(address)
            def call(op, args=None):
                return asyncio.run(client.call("one", op, args))
            self.assertEqual(call("probe"), {"version": VERSION, "profile": "managed_apps_only",
                                            "strategies": ["application"]})
            for op in ("files.write", "files.import", "terminal.run", "engineering.deliver", "artifact.export",
                       "repository.inspect", "environment.acquire", "dependency.fetch", "browser.check",
                       "browser.snapshot", "knowledge.parse", "git.commit", "unknown"):
                with self.subTest(operation=op):
                    self.expect("capability_denied", lambda: call(op))
            self.assertEqual(list(storage.iterdir()), [])
            self.expect("capability_denied", lambda: call("application.unknown"))

            candidate = call("application.propose", {"base_revision": None, "spec": SPEC})
            rev = candidate["candidate_revision"]
            call("application.adopt", {"base_revision": None, "candidate_revision": rev})
            url = call("application.start", {"revision": rev})["url"]
            self.assertEqual(self.http.get(url + "health").json(), {"status": "ready"})
            exported = call("application.export", {"revision": rev})
            response = self.http.get(exported["delivery"]["download_url"])
            response.raise_for_status()
            with ZipFile(BytesIO(response.content)) as archive:
                manifest = json.loads(archive.read("release.json"))
                self.assertEqual(manifest["schema_revision"], rev)
                self.assertEqual(manifest["release_id"], exported["release_id"])
                self.assertEqual(json.loads(archive.read("app.json"))["title"], SPEC["title"])
            proc.terminate()
            self.assertEqual(proc.wait(timeout=8), 0)
            self.assertFalse(address.exists())
            with self.assertRaises(httpx.TransportError):
                self.http.get(url + "health")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            proc.stderr.close()

    def test_broker_cli_requires_one_profile_and_rejects_engine_inputs_for_apps_only(self):
        private = self.root.parent
        storage = private / "unused"
        command = [sys.executable, "-m", "execution.broker", "--socket", str(private / "unused.sock"),
                   "--root", str(storage)]
        for options in ([], ["--managed-apps-only", "--image", "unused"],
                        ["--managed-apps-only", "--engine", "docker"],
                        ["--managed-apps-only", "--registry-proxy", "http://example.invalid"]):
            with self.subTest(options=options):
                result = subprocess.run(command + options, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(storage.exists())
