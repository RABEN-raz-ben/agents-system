"""Exercise cold recovery of disposable Relay, broker, Git and managed application state."""

import argparse
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import httpx

from execution.broker import Broker
from execution.client import BrokerClient
from execution.development_cache import DevelopmentCache
from execution.protocol import digest as sha256
from scripts import lab_archive, system_archive
from scripts.accept_restore import (
    AUTOMATIONS, CONFIG, PROJECT, ROOT, check, credentials, evidence, populate, private_settings, serving,
)
from scripts.config import read_env
from scripts.validation_evidence import revision


SPEC = {
    "title": "Library", "locale": "en", "resource": "books", "singular": "Book", "plural": "Books",
    "fields": [
        {"key": "name", "label": "Name", "type": "text", "required": True},
        {"key": "state", "label": "State", "type": "choice", "required": True, "options": ["New", "Read"]}],
    "search": ["name"], "filters": ["state"], "dashboard_group": "state",
    "tests": [{"name": "Store a book", "record": {"name": "Guide", "state": "New"}, "valid": True},
              {"name": "Require a name", "record": {"state": "Read"}, "valid": False}],
}
ROW = {"name": "Synthetic recovery sample", "state": "Read"}


@contextmanager
def broker(root, sock):
    command = [sys.executable, "-m", "execution.broker", "--managed-apps-only", "--socket", str(sock), "--root", str(root)]
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        try:
            until = time.monotonic() + 8
            while not sock.is_socket():
                check(process.poll() is None and time.monotonic() < until, "broker_start")
                time.sleep(.025)
            client = BrokerClient(sock)
            def call(op, args=None):
                return asyncio.run(client.call(PROJECT, "application." + op, args or {}))
            yield call
        finally:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=4)


def login(http, url, credentials, role, expected=200):
    origin = url.rsplit("/", 2)[0]
    response = http.post(url + "api/login", headers={"Origin": origin},
                         json={"role": role, "password": credentials[role]})
    check(response.status_code == expected, "app_login")
    return {"Origin": origin, "X-CSRF-Token": response.json().get("csrf", "")}


def open_app(call, revision):
    start = call("start", {"revision": revision})
    return call("access", {"_expected_state": {"revision": revision, "instance_id": start["instance_id"]}})


def git_state(broker_root, *, create=False):
    # Exercise only approved source/Git operations; a sandbox engine is not required for these.
    embedded = Broker(broker_root, None, None)
    def op(name, args=None):
        return embedded.dispatch(PROJECT, name, args or {})
    if create:
        op("files.import", {"files": {"readme.txt": "Cold snapshot sample\n"}})
        op("git.commit", {"message": "Create synthetic baseline"})
        op("git.worktree", {"name": "review"})
        op("files.write", {"worktree": "review", "path": "review.txt", "content": "Only in review\n", "expected_sha256": None})
    return [op("git.status"), op("git.status", {"worktree": "review"}), op("git.branch"),
            op("files.list"), op("files.read", {"worktree": "review", "path": "review.txt"})]


def dependency_state(root, *, acquire=False):
    # Controlled HTTP transport supplies fixture bytes; never install or execute the wheel.
    contents = b"synthetic cached blob for recovery"
    name = "fixture-1.0-py3-none-any.whl"
    package = {"name": "fixture", "version": "1.0", "filename": name,
               "url": "https://files.pythonhosted.org/packages/ab/" + name,
               "size": len(contents), "sha256": sha256(contents)}
    lock = sha256(b"synthetic reviewed lock")
    directory = root / "development-dependencies" / sha256(PROJECT.encode())
    if acquire:
        def response(_):
            return httpx.Response(200, stream=httpx.ByteStream(contents))
        DevelopmentCache(directory, transport=httpx.MockTransport(response)).acquire(lock, [package])
    check(DevelopmentCache(directory).bundle(lock, [package]) == {name: contents}, "dependency_grant")


def denied(fn, kind, name):
    try:
        fn()
    except kind:
        return
    raise RuntimeError(name)


def evaluator_rehearsal(root):
    from datetime import UTC, datetime
    from automation.triggers import stamp
    from lab.state import LabLedger, report_directory, write_artifact

    home, bundle, restored = (root / name for name in ("evaluator", "protected-bundle", "evaluator-restore"))
    with LabLedger(home) as ledger:
        run = ledger.begin("recovery-control")
        ledger.finish(run, {"checks": 1})
        with report_directory(home, run) as directory:
            write_artifact(directory / "result.json", '{"checks":1}')
        configuration = home / "configuration-stage"
        configuration.mkdir(0o700)
        write_artifact(configuration / "state.json", "synthetic-stage-evidence")
        ledger.queue({"version": 1, "id": "ab" * 16, "profile": "improvement", "project": "default",
                      "schedule_id": "cd" * 16, "issued_at": stamp(datetime.now(UTC)), "failure_signals": {}})
        denied(lambda: lab_archive.backup(home, bundle), RuntimeError, "live_evaluator")
    pin = lab_archive.backup(home, bundle)["manifest_sha256"]
    result = lab_archive.restore(bundle, restored, pin)
    with LabLedger(restored / "lab") as recovered:
        check(recovered.inspect(run)["result"] == {"checks": 1}, "evaluator_history")
        check((recovered.home / "reports" / run / "result.json").read_text() == '{"checks":1}', "evaluator_report")
        check(not (recovered.home / "configuration-stage").exists(), "evaluator_stage_active")
        check(recovered.take(["improvement"]) is None, "evaluator_queue_active")
        check(recovered.request_history()[0]["status"] == "interrupted", "evaluator_queue_not_held")
    check((restored / "quarantined-configuration-stage/state.json").read_text() == "synthetic-stage-evidence", "evaluator_stage")
    lab_archive.verify(bundle, pin)
    with LabLedger(home) as source:
        check(source.request_history()[0]["status"] == "queued", "source_evaluator_mutated")
    return {"held_requests": result["requests_held"], "completed_experiment": True, "private_report_verified": True,
            "configuration_stage_quarantined": True, "original_queue_preserved": True}


def rehearse(root):
    source, original, bundle, restored = (root / name for name in ("data", "exec", "backup", "restored"))
    # This disposable app factory admits only settings supplied by the drill.
    (root / "relay_restore_fixture.py").write_text(
        'import os\nfrom backend.app import create_app\nfrom scripts.config import read_env\n'
        'def app():\n    return create_app(dict(read_env(os.environ["RELAY_RESTORE_SETTINGS"]),\n'
        '        DATA_DIR=os.environ["RELAY_RESTORE_DATA"], RELAY_AUTOMATIONS_DISABLED="0"))\n')
    settings = private_settings(root / "source.env", CONFIG | credentials())
    other_settings = private_settings(root / "target.env", CONFIG | credentials())
    before_git = git_state(original, create=True)
    dependency_state(original, acquire=True)
    with serving(ROOT, root, source, settings, held=False) as api:
        ids = populate(api, scheduled=True)
        before = evidence(api, ids)
        denied(lambda: system_archive.backup(source, original, bundle), RuntimeError, "live_relay")
    with broker(original, root / "a.sock") as call, httpx.Client(trust_env=False, timeout=3) as http:
        proposed = call("propose", {"base_revision": None, "spec": SPEC})["candidate_revision"]
        installed = call("adopt", {"base_revision": None, "candidate_revision": proposed})["revision"]
        old = open_app(call, installed)
        headers = login(http, old["url"], old["credentials"], "editor")
        response = http.post(old["url"] + "api/records", headers=headers, json=ROW)
        check(response.status_code == 201, "source_app_create")
        row = response.json()
        call("propose", {"base_revision": installed, "spec": dict(SPEC, title="Pending review")})
        denied(lambda: system_archive.backup(source, original, bundle), RuntimeError, "live_broker")
        call("stop")
    check(not bundle.exists(), "failed_backup_visible")
    checkpoint = time.monotonic()
    manifest = system_archive.backup(source, original, bundle)
    digest = manifest["manifest_sha256"]
    system_archive.verify(bundle, digest)
    duration = time.monotonic() - checkpoint
    denied(lambda: system_archive.restore(bundle, restored, "0" * 64), ValueError, "manifest_pin")
    check(not restored.exists(), "failed_restore_visible")
    recovery = time.monotonic()
    system_archive.restore(bundle, restored, digest)
    target = restored / "data"
    check(not any((target / name).exists() for name in ("integration-credentials", "automation-webhooks")),
          "source_vault_copied")
    check(git_state(restored / "broker") == before_git, "restored_git")
    dependency_state(restored / "broker")
    with serving(ROOT, root, target, other_settings, held=False) as api:
        check(evidence(api, ids) == before, "restored_workbench")
        check(api.get("/api/session", headers={"Authorization": "Bearer " + read_env(settings)["ADMIN_TOKEN"]}).status_code == 401,
              "restored_old_key_accepted")
        response = api.post(f"{AUTOMATIONS}/{ids['schedule']}/run", json={"idempotency_key": "no-replay"})
        check(response.status_code == 409 and response.json()["code"] == "global_disabled", "restored_scheduler_active")
    with broker(restored / "broker", root / "b.sock") as call, httpx.Client(trust_env=False, timeout=3) as http:
        current = call("inspect")
        check(current["revision"] == installed and not current["candidates"], "restored_app_review")
        check(call("status")["status"] == "stopped", "restored_app_running")
        fresh = open_app(call, installed)
        check(fresh["url"] != old["url"], "restored_preview_reused")
        login(http, fresh["url"], old["credentials"], "editor", expected=401)
        headers = login(http, fresh["url"], fresh["credentials"], "reader")
        response = http.get(fresh["url"] + "api/records")
        check(response.status_code == 200 and response.json()["items"] == [row], "restored_rows")
        check(http.post(fresh["url"] + "api/records", headers=headers, json=ROW).status_code == 403, "reader_write")
        call("stop")
    system_archive.verify(bundle, digest)
    check(git_state(original) == before_git, "source_git_changed")
    return {"checks": ["live_services_fenced", "manifest_pin", "failed_publication_absent", "relay_history",
                       "persistent_scheduler_hold", "rotated_admin_key", "credential_vaults_excluded",
                       "git_branches_and_linked_worktree_relocated", "project_dependency_grant_and_blob", "installed_schema_and_row",
                       "app_restore_stopped", "pending_app_proof_discarded", "fresh_preview_and_password",
                       "reader_write_denied", "master_snapshot_unchanged", "original_source_preserved"],
            "broker_files": manifest["broker_files"], "app_rows": 1, "workbench_records_checked": len(before),
            "independent_evaluator": evaluator_rehearsal(root),
            "backup_verify_seconds": round(duration, 3), "restore_and_rehearse_seconds": round(time.monotonic() - recovery, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh sanitized JSON file")
    args = parser.parse_args()
    sha, dirty = revision()
    receipt = {"commit_sha": sha, "dirty": dirty, "environment": {"platform": sys.platform, "python": platform.python_version()},
               "command": "python -m scripts.accept_system_restore --output <fresh.json>",
               "model": "deterministic Mock for Relay history", "transport": "native Unix broker, HTTP and SQLite"}
    try:
        if sys.platform != "linux" or os.getuid() == 0 or not hasattr(os, "pidfd_open"):
            receipt.update(status="BLOCKED", reason="unprivileged_linux_pidfd_required")
        else:
            with TemporaryDirectory(prefix="relay-cold-", dir="/tmp") as tmp:
                receipt.update(result=rehearse(Path(tmp)), status="VERIFIED")
    except Exception as error:
        reason = str(error) if isinstance(error, RuntimeError) and re.fullmatch(r"[a-z_]{1,50}", str(error)) else type(error).__name__
        receipt.update(status="FAILED", reason=reason)
    args.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with args.output.open("x") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(receipt["status"])
    return {"VERIFIED": 0, "FAILED": 1, "BLOCKED": 2}[receipt["status"]]


if __name__ == "__main__":
    sys.exit(main())
