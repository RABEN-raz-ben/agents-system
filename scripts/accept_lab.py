"""Exercise reviewed scheduling, a real isolated candidate and a disposable release rehearsal."""

import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

import httpx

from backend.app import create_app
from memory.store import (CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, KNOWLEDGE_SCHEMA,
                          SCHEMA, check_schema)


async def handoff(directory):
    secret = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    app = create_app({**secret, "DATA_DIR": str(directory / "relay"), "RELAY_LAB_OUTBOX": str(directory / "outbox")})
    admin = {"Authorization": "Bearer " + secret["ADMIN_TOKEN"]}
    base = "/api/projects/default/automations"
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test",
                                     headers=admin) as api:
            async def send(method, path, body=None, status=200):
                response = await api.request(method, path, json=body)
                if response.status_code != status:
                    raise RuntimeError(f"Automation acceptance received {response.status_code}: {response.text[:500]}")
                return response.json()

            await send("POST", "/api/automations/kill-switch", {"enabled": True})
            draft = await send("POST", base + "/interpret", {"timezone": "Asia/Jerusalem", "instruction":
                "Every Sunday, examine your recent failures and propose a measured improvement and draft pull request."})
            assert draft["trigger"]["weekdays"] == [6] and draft["steps"][0]["action"] == "lab.enqueue", draft
            review = await send("POST", base + "/review", {
                "title": "Sunday improvement experiment", "trigger": draft["trigger"], "steps": draft["steps"],
                "budget": {"max_tokens": 0, "timeout_seconds": 20}, "misfire": "skip",
            })
            schedule = await send("POST", base, {k: review[k] for k in ("definition", "approval")}, status=201)
            run = await send("POST", f"{base}/{schedule['id']}/run", {"idempotency_key": "lab-acceptance"}, status=202)
            async with asyncio.timeout(8):
                while (row := await send("GET", f"{base}/runs/{run['id']}"))["status"] in {"queued", "running"}:
                    await asyncio.sleep(.15)
            assert row["status"] == "completed", row
            evidence = row["steps"][0]["result"]
            assert evidence["status"] == "queued_for_lab"
            return {"workflow": schedule["id"], "trigger": draft["trigger"], "run": row["id"],
                    "source": row["source"], **evidence}


def seed_legacy(path):
    path.mkdir(mode=0o700)
    (path / "workspace").mkdir(mode=0o700)
    db = path / "workbench.sqlite3"
    with closing(sqlite3.connect(db)) as handle, handle:
        schema = (SCHEMA, CONVERSATION_SCHEMA, ENGINEERING_SCHEMA, INTEGRATION_SCHEMA, KNOWLEDGE_SCHEMA)
        handle.executescript("".join(file.read_text() for file in schema))
        handle.execute("PRAGMA user_version=5")
        handle.execute("INSERT INTO projects VALUES('review-fixture','Restorable fixture','before','before')")
        assert check_schema(handle) == 5
    db.chmod(0o600)


def lab_command(home, *arguments):
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR") if key in os.environ}
    process = subprocess.run([sys.executable, "-m", "lab", "--home", str(home), *map(str, arguments)],
                             env=env, capture_output=True, text=True, timeout=150)
    if process.returncode:
        raise RuntimeError(process.stderr.strip() or "The separate lab did not finish")
    return json.loads(process.stdout)


def exercise(args):
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    lab_home = output / "ledger"
    source = args.repository / "memory" / "retrieval.py"
    incumbent = sha256(source.read_bytes()).hexdigest()
    with TemporaryDirectory(prefix="relay-lab-accept-", dir="/tmp") as name:
        temporary = Path(name)
        (temporary / "outbox").mkdir(mode=0o700)
        receipt = asyncio.run(handoff(temporary))
        seed_legacy(temporary / "legacy")
        experiment = lab_command(lab_home, "worker", "--once", "--outbox", temporary / "outbox",
                                 "--profile", "improvement", "--repository", args.repository, "--base", args.base,
                                 "--image", args.image, "--rehearse-state", temporary / "legacy",
                                 "--release-version", "0.2.0-lab1")
        assert experiment["verdict"] == "qualified_for_review", experiment
        assert not list((temporary / "outbox").glob("*.json"))
        request = next(row for row in lab_command(lab_home, "status", "--requests")
                       if row["id"] == receipt["request_id"])
        assert request["id"] == receipt["request_id"] and request["status"] == "completed"
        assert request["run_id"] == experiment["run_id"]
        assert lab_command(lab_home, "worker", "--once", "--outbox", temporary / "outbox", "--profile", "improvement",
                           "--repository", args.repository, "--base", args.base, "--image", args.image) is None
        run_directory = Path(experiment["report"]).parent
        report = json.loads(Path(experiment["report"]).read_bytes())
        assert report["baseline"]["correct"] < report["candidate"]["correct"]
        assert report["comparison"]["regressions"] == [] and report["release"]["rollback_verified"]
        stage, rollback = temporary / "stage", temporary / "rollback"
        release = run_directory / "release"
        staging_review = lab_command(lab_home, "review-install", release, stage)
        lab_command(lab_home, "install", release, stage, "--approval", staging_review["approval"])
        rollback_review = lab_command(lab_home, "review-install", release, rollback, "--rollback")
        lab_command(lab_home, "install", release, rollback, "--approval", rollback_review["approval"], "--rollback")
        with closing(sqlite3.connect(stage / "workbench.sqlite3")) as db:
            staged_schema = check_schema(db)
            assert staged_schema == report["release"]["staged_schema"]
            assert db.execute("SELECT enabled FROM automation_settings").fetchone()[0] == 0
            assert db.execute("SELECT title FROM projects WHERE id='review-fixture'").fetchone()[0] == "Restorable fixture"
        with closing(sqlite3.connect(rollback / "workbench.sqlite3")) as db:
            assert check_schema(db) == 5
        assert sha256(source.read_bytes()).hexdigest() == incumbent
        output_path = output / "acceptance.json"
        output_path.write_text(json.dumps({
            "handoff": receipt, "experiment": experiment, "score": [report["baseline"]["correct"],
                                                                    report["candidate"]["correct"]],
            "cohort": report["baseline"]["cases"], "regressions": report["comparison"]["regressions"],
            "trusted_control_checks": report["verified_controls"]["correct"],
            "release": {"staged_schema": staged_schema, "rollback_schema": 5, "stage_automation_enabled": False},
            "approval_used_for_disposable_copies_only": True, "original_source_unchanged": True,
            "draft_pull_request": str(run_directory / "PR.md"), "patch": str(run_directory / "candidate.patch"),
        }, ensure_ascii=False, indent=2) + "\n")
        print(output_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--base", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--repository", type=Path, default=Path(__file__).resolve().parents[1])
    exercise(parser.parse_args())


if __name__ == "__main__":
    main()
