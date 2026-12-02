"""Rehearse clean restore, migration and rollback over real loopback Relay processes."""

from argparse import ArgumentParser
from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import time

import httpx

from backend.runtime import AUTOMATION_RESTORE_HOLD
from memory.store import SCHEMA_VERSION
from scripts.accept_automations import require
from scripts.accept_engineering import stop, wait_ready
from scripts.archive import MANIFEST, backup, restore, verify
from scripts.config import ROLES, ROOT, read_env

PROJECT = "recovery-drill"
SCOPE = "/api/projects/" + PROJECT
AUTOMATIONS = SCOPE + "/automations"
INTEGRATIONS = SCOPE + "/integrations"
PROMPT = "Summarize the synthetic decision about an independent backup. גיבוי עצמאי"
FILE = "Restore acceptance\nגיבוי עצמאי\n"
CONFIG = {"MODEL_PROVIDER": "mock", "MODEL_ROUTES": '{"general":"mock"}',
          "MODEL_LOCAL_NAME": "rehearsal-model:1", "TASK_ACTIVE": "1", "TASK_QUEUED": "3"}
REVIEWED_V5_RELEASE = "b2edecf079ebaea69496ccbb5760e1b3ec5a63d6"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def private_settings(path, settings):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.writelines(f"{key}={value}\n" for key, value in settings.items())
    return path


def credentials():
    return {role: secrets.token_urlsafe(32) for role in ROLES}


@contextmanager
def serving(release, fixture_dir, data, settings, *, held):
    env = {key: val for key, val in os.environ.items() if not key.startswith("PYTHON")}
    env.update(RELAY_RESTORE_SETTINGS=str(settings), RELAY_RESTORE_DATA=str(data),
               RELAY_RESTORE_HELD="1" if held else "0", PYTHONDONTWRITEBYTECODE="1")
    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        app = subprocess.Popen([
            sys.executable, "-m", "uvicorn", "--app-dir", str(fixture_dir),
            "--factory", "relay_restore_fixture:app", "--fd", str(listener.fileno()),
            "--no-access-log", "--no-proxy-headers", "--log-level", "warning",
        ], cwd=release, env=env, pass_fds=(listener.fileno(),))
        headers = {"Authorization": "Bearer " + read_env(settings)["ADMIN_TOKEN"]}
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{listener.getsockname()[1]}",
                              headers=headers, trust_env=False, timeout=3) as client:
                wait_ready(app, lambda: client.get("/api/readiness").status_code == 200)
                yield client
        finally:
            stop(app)


def wait_terminal(client, path):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        result = require(client.get(path))
        if result["status"] not in {"queued", "running"}:
            return result
        time.sleep(0.1)
    raise RuntimeError(f"Task or schedule did not reach terminal state for {path}")


def populate(client, *, scheduled):
    require(client.post("/api/projects", json={"id": PROJECT, "title": "Recovery / התאוששות"}), 201)
    chat = require(client.post(SCOPE + "/conversations", json={"title": "Synthetic decision log"}), 201)
    chat_path = f"{SCOPE}/conversations/{chat['id']}"
    job = require(client.post(chat_path + "/messages", json={"prompt": PROMPT, "mode": "direct"}), 202)
    conversation_run = wait_terminal(client, f"{chat_path}/runs/{job['id']}")
    check(conversation_run["status"] == "completed" and conversation_run["result"]["simulated"] is True,
          "Expected a completed conversation with deterministic Mock inference")
    require(client.post(SCOPE + "/files", json={"path": "source.txt", "content": FILE}), 201)
    memory = require(client.post(SCOPE + "/memory", json={
        "title": "Backup media", "category": "decision", "content": FILE, "key": "independent-backup",
    }), 201)
    require(client.post(INTEGRATIONS, json={"id": "reviewed-http", "kind": "http", "config": {
        "origin": "https://recovery.invalid", "auth": "bearer",
        "operations": {"health": {"method": "GET", "path": "/health", "effect": "read", "format": "text"}},
    }}), 201)
    require(client.put(INTEGRATIONS + "/reviewed-http/credential", json={"secret": secrets.token_urlsafe(32)}))
    require(client.post(INTEGRATIONS + "/reviewed-http/state", json={"enabled": True}))
    pending = require(client.post(INTEGRATIONS + "/actions", json={
        "integration": "reviewed-http", "capability": "health", "arguments": {},
    }), 202)
    ids = {"chat": chat["id"], "run": job["id"], "memory": memory["id"], "pending": pending["id"]}
    if scheduled:
        require(client.post("/api/automations/kill-switch", json={"enabled": True}))
        draft = require(client.post(AUTOMATIONS + "/review", json={"title": "Synthetic recovery event",
            "trigger": {"kind": "event", "event": "service.failed"},
            "steps": [{"id": "summary", "action": "project.summary"}]}))
        schedule = require(client.post(AUTOMATIONS, json={
            "definition": draft["definition"], "approval": draft["approval"],
        }), 201)
        require(client.post(f"{AUTOMATIONS}/{schedule['id']}/webhook-key"))
        manual = require(client.post(f"{AUTOMATIONS}/{schedule['id']}/run",
                                     json={"idempotency_key": "before-backup"}), 202)
        run = wait_terminal(client, f"{AUTOMATIONS}/runs/{manual['id']}")
        check(run["status"] == "completed", "The original workflow did not finish before backup")
        ids.update(schedule=schedule["id"], automation_run=manual["id"])
    return ids


def read_records(client, ids):
    session = require(client.get("/api/session"))
    chat = f"{SCOPE}/conversations/{ids['chat']}"
    state = {
        "project": require(client.get(SCOPE)),
        "conversation": require(client.get(chat)),
        "run": require(client.get(f"{chat}/runs/{ids['run']}")),
        "workspace_file": require(client.post(SCOPE + "/files/read", json={"path": "source.txt"}))["content"],
        "versioned_knowledge": require(client.get(f"{SCOPE}/memory/{ids['memory']}")),
        "integration_configuration": require(client.get(INTEGRATIONS))["integrations"][0]["config"],
        "host_configuration": {"models": session["models"], "limits": session["limits"]},
    }
    if "schedule" in ids:
        automation = require(client.get(AUTOMATIONS))
        state["schedule"] = next(row for row in automation["items"] if row["id"] == ids["schedule"])
        state["automation_run"] = require(client.get(f"{AUTOMATIONS}/runs/{ids['automation_run']}"))
    return state


def record_hashes(records):
    return {name: sha256(json.dumps(item, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            for name, item in records.items()}


def evidence(client, ids):
    return record_hashes(read_records(client, ids))


def expected_upgrade(records, revision):
    if revision != REVIEWED_V5_RELEASE:
        return records
    # Project the source forward. Keep the actual migrated read untouched so every
    # old field and the reviewed values of the two new API defaults are compared.
    expected = deepcopy(records)
    for run in [expected["run"], *expected["conversation"]["runs"]]:
        check("strength" not in run, "Unexpected strength field in the v5 API")
        run["strength"] = None
    limits = expected["host_configuration"]["limits"]
    check(limits["max_workers"] == 3, "Unexpected v5 worker limit")
    limits["max_workers"] = 4  # Public strong-mode ceiling in the current application.
    return expected


def export_verified(data, archive, version):
    written = backup(data, archive)
    manifest = verify(archive)
    check(written == manifest, "Written and verified manifests differ")
    check(manifest["schema"] == version, "Archive schema does not match the expected source release")
    return {"schema": version, "manifest_sha256": sha256((archive / MANIFEST).read_bytes()).hexdigest()}


def current_roundtrip(root):
    first = private_settings(root / "source.env", CONFIG | credentials())
    source, archive, target = (root / name for name in ("source", "archive", "restore"))
    with serving(ROOT, root, source, first, held=False) as client:
        ids = populate(client, scheduled=True)
        before = evidence(client, ids)
        try:
            backup(source, root / "must-not-publish")
        except RuntimeError as error:
            check("data directory is in use" in str(error), "Live backup failed for an unexpected reason")
        else:
            raise RuntimeError("Live backup was allowed to publish")
    archive_result = export_verified(source, archive, SCHEMA_VERSION)
    restore(archive, target)
    check({path.name for path in archive.iterdir()} == {"workbench.sqlite3", "workspace", MANIFEST},
          "Archive contains files outside its database, workspace and manifest")
    check({path.name for path in target.iterdir()} == {"workbench.sqlite3", "workspace", AUTOMATION_RESTORE_HOLD},
          "Restored target contains unexpected files or lacks its scheduler hold")
    try:
        restore(archive, target)
    except FileExistsError:
        pass
    else:
        raise RuntimeError("Restore overwrote an occupied destination")

    settings_copy = root / "host-settings-backup.env"
    shutil.copy2(first, settings_copy)
    second = private_settings(root / "restored.env", read_env(settings_copy) | credentials())
    with serving(ROOT, root, target, second, held=True) as client:
        check(evidence(client, ids) == before, "An authenticated restored record or host setting differs")
        check(sha256((archive / MANIFEST).read_bytes()).hexdigest() == archive_result["manifest_sha256"],
              "Target startup modified the verified snapshot")
        old_token = {"Authorization": "Bearer " + read_env(first)["ADMIN_TOKEN"]}
        check(client.get("/api/session", headers=old_token).status_code == 401, "Old role key retained access")
        pending = next(item for item in require(client.get(INTEGRATIONS))["approvals"] if item["id"] == ids["pending"])
        check(pending["status"] == "invalidated", "Pending external action survived server restart")
        response = client.post(f"{AUTOMATIONS}/{ids['schedule']}/run", json={"idempotency_key": "while-held"})
        check(response.status_code == 409 and response.json()["code"] == "global_disabled",
              "Held restore accepted a manual scheduled run")
        response = client.post("/api/automations/kill-switch", json={"enabled": True})
        check(response.status_code == 409 and response.json()["code"] == "disabled",
              "Restore host hold can be overridden from the console")
    return {"archive": archive_result, "records_sha256": before, "source_ids": ids,
            "live_backup_refused": True, "occupied_restore_refused": True, "old_role_key_refused": True,
            "credential_files_excluded": True, "pending_external_approval_invalidated": True,
            "target_automations_held": True}


def migration_and_rollback(root, revision):
    legacy = root / "legacy-release"
    legacy.mkdir(mode=0o700)
    tar_path = root / "trusted-release.tar"
    subprocess.run(["git", "archive", "--format=tar", "-o", str(tar_path), revision], cwd=ROOT, check=True)
    with tarfile.open(tar_path) as tar:
        tar.extractall(legacy, filter="data")
    settings = private_settings(root / "legacy.env", CONFIG | credentials())
    source, archive, stage, staged_archive, rollback = (root / name for name in
        ("legacy-source", "legacy-archive", "migration-stage", "stage-archive", "rollback"))
    with serving(legacy, root, source, settings, held=True) as client:
        ids = populate(client, scheduled=False)
        records = read_records(client, ids)
        before = record_hashes(records)
        expected = record_hashes(expected_upgrade(records, revision))
    previous = export_verified(source, archive, 5)
    restore(archive, stage)
    with serving(ROOT, root, stage, settings, held=True) as client:
        check(evidence(client, ids) == expected, "Migration changed a persisted record")
    migrated = export_verified(stage, staged_archive, SCHEMA_VERSION)
    restore(archive, rollback)
    with serving(legacy, root, rollback, settings, held=True) as client:
        check(evidence(client, ids) == before, "Rolled-back service returned different records")
    check(export_verified(rollback, root / "rollback-verified", 5)["schema"] == 5
          and verify(archive)["schema"] == 5
          and sha256((archive / MANIFEST).read_bytes()).hexdigest() == previous["manifest_sha256"],
          "Rollback or migration rewrote the pre-upgrade snapshot")
    return {"trusted_prior_release": revision, "source_archive": previous, "staged_archive": migrated,
            "rollback_schema": 5, "rollback_verified_over_http": True, "records_sha256": before}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--from-revision", required=True, help="Full commit ID of trusted Relay schema-v5 release")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.from_revision):
        parser.error("Use the exact reviewed schema-v5 commit ID")
    os.umask(0o077)
    with TemporaryDirectory(prefix="relay-recovery-", dir="/tmp") as directory:
        root = Path(directory)
        (root / "relay_restore_fixture.py").write_text(
            'import os\nfrom backend.app import create_app\nfrom scripts.config import read_env\n'
            'def app():\n    return create_app(dict(read_env(os.environ["RELAY_RESTORE_SETTINGS"]),\n'
            '        DATA_DIR=os.environ["RELAY_RESTORE_DATA"],\n'
            '        RELAY_AUTOMATIONS_DISABLED=os.environ["RELAY_RESTORE_HELD"]))\n', encoding="utf-8")
        receipt = {"transport": "native loopback HTTP and verified SQLite archive",
                   "inference": "deterministic Mock",
                   "current_restore": current_roundtrip(root),
                   "migration": migration_and_rollback(root, args.from_revision)}
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = args.output / "restore.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(path)


if __name__ == "__main__":
    main()
