"""Evaluate file submissions through Relay's checked networkless OCI backend."""

import asyncio
import csv
from io import StringIO
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
from threading import Event
from time import monotonic

from execution.browser import BrowserCheck, check_browser
from execution.sandbox import SandboxError

from ..cohort import canonical
from ..contract import AdapterUnavailable, CandidateSubmissionError
from ..grading import object_reply
from .db_probe import quote


_SOURCE_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*){0,4}")
_RESERVED = frozenset({"_relay_db_probe.py", "profile.json", "task-input.json", "state.sqlite", "report.csv"})
_SCHEMA_TYPES = frozenset({"TEXT", "TEXT PRIMARY KEY", "INTEGER", "INTEGER PRIMARY KEY"})
_MAX_DB = 512_000
_MAX_SOURCE = 65_536


def candidate_snapshot(inputs, reply):
    """Return bounded staged files, or None for an invalid candidate submission."""
    try:
        submitted = object_reply(reply)
        if set(submitted) != {"files"} or type(submitted["files"]) is not dict:
            return None
        files = submitted["files"]
        permitted = inputs["editable_files"]
        if not 1 <= len(files) <= 24 or permitted is not None and set(files) != set(permitted):
            return None
        if any(type(name) is not str or len(name) > 120 or not _SOURCE_PATH.fullmatch(name)
               or name in _RESERVED or type(content) is not str or not content.strip()
               for name, content in files.items()):
            return None
        staged = {name: content.encode("utf-8") for name, content in {**inputs["starter_files"], **files}.items()}
        if sum(map(len, staged.values())) > _MAX_SOURCE:
            return None
        if any(str(parent) in staged for name in staged for parent in PurePosixPath(name).parents):
            return None
        if ("client.py" if inputs["runner"] == "http" else "solution.py") not in staged:
            return None
        if inputs["browser_contract"] and "app.py" not in staged:
            return None
        return staged
    except (ValueError, RecursionError):
        return None


def _seed_db(spec):
    with sqlite3.connect(":memory:") as db:
        for name, definition in spec.items():
            definitions = []
            for column, kind in definition["columns"]:
                if kind not in _SCHEMA_TYPES:
                    raise ValueError("Invalid evaluator SQLite type")
                definitions.append(quote(column) + " " + kind)
            db.execute("CREATE TABLE " + quote(name) + " (" + ", ".join(definitions) + ")")
            binds = ",".join("?" for _ in definitions)
            db.executemany("INSERT INTO " + quote(name) + " VALUES (" + binds + ")", definition["rows"])
        db.commit()
        return db.serialize()


def _db_matches(sandbox, blob, expected, deadline, cancel):
    if type(blob) is not bytes or not 100 <= len(blob) <= _MAX_DB or not blob.startswith(b"SQLite format 3\0"):
        return False
    selectors = {table: {"columns": expectation["columns"], "limit": len(expectation["rows"]) + 1,
                         "foreign_key": "foreign_key" in expectation}
                 for table, expectation in expected.items()}
    snapshot = {"state.sqlite": blob, "selectors.json": canonical(selectors).encode("utf-8"),
                "_relay_db_probe.py": Path(__file__).with_name("db_probe.py").read_bytes()}
    result = _sandbox(sandbox, snapshot, ("python", "_relay_db_probe.py"), artifacts=(), deadline=deadline, cancel=cancel)
    observed = _read_reply(result.stdout) if result is not None and result.exit_code == 0 else None
    if observed is None or observed.keys() != expected.keys():
        return False
    return all(canonical(observed[name]["rows"]) == canonical(spec["rows"])
               and ("foreign_key" not in spec or spec["foreign_key"] in observed[name]["foreign_keys"])
               for name, spec in expected.items())


def _csv_matches(blob, expected):
    try:
        if type(blob) is not bytes or len(blob) > _MAX_DB:
            return False
        return list(csv.reader(StringIO(blob.decode("utf-8"), newline=""), strict=True)) == expected
    except (csv.Error, UnicodeDecodeError):
        return False


def _read_reply(raw):
    try:
        return object_reply(raw)
    except (UnicodeError, ValueError, RecursionError):
        return None


def _sandbox(sandbox, files, argv, *, artifacts, deadline, cancel, fixture=None):
    remaining = deadline - monotonic()
    if remaining < 1 or cancel is not None and cancel.is_set():
        raise TimeoutError("Artifact evaluation expired")
    try:
        if fixture is not None:
            return sandbox.run_dynamic_http_probe(files, fixture, timeout=min(90, remaining), cancel=cancel)
        return sandbox.run(files, argv, artifacts=artifacts, timeout=min(90, remaining), cancel=cancel)
    except SandboxError as error:
        if error.code in {"sandbox_timeout", "sandbox_cancelled"}:
            raise TimeoutError("Artifact evaluation expired") from None
        if error.code == "sandbox_unavailable":
            raise AdapterUnavailable("artifact_sandbox_unavailable") from None
        if error.code in {"invalid_snapshot", "sandbox_output_limit"}:
            return None
        raise


def _observe(sandbox, original, probe, *, http, previous_db, deadline, cancel):
    files = {**original, **{name: value.encode("utf-8") for name, value in probe["files"].items()}}
    if not http:
        files["task-input.json"] = canonical(probe["stimulus"]).encode("utf-8")
    if previous_db is not None:
        files["state.sqlite"] = previous_db
    elif probe["seed_db"]:
        files["state.sqlite"] = _seed_db(probe["seed_db"])
    names = []
    if probe["tables"]:
        names.append("state.sqlite")
    if probe["csv_rows"] is not None:
        names.append("report.csv")
    result = _sandbox(sandbox, files, ("python", "solution.py"), artifacts=tuple(names), deadline=deadline,
                      cancel=cancel, fixture=probe["stimulus"] if http else None)
    if result is None or result.exit_code:
        return {"behavior": False, "persistence": False, "artifact": False, "transport": False}, None
    reply = _read_reply(result.stdout)
    db = result.artifacts.get("state.sqlite")
    scores = {}
    scores["persistence"] = bool(probe["tables"]) and _db_matches(sandbox, db, probe["tables"], deadline, cancel)
    scores["artifact"] = _csv_matches(result.artifacts.get("report.csv"), probe["csv_rows"])
    expected = probe["observed"]
    if http:
        requests = result.artifacts.get("requests.json", b"")
        try:
            scores["transport"] = canonical(json.loads(requests)) == canonical(expected["requests"])
        except (ValueError, RecursionError):
            scores["transport"] = False
        expected = expected["result"]
    scores["behavior"] = reply is not None and canonical(reply) == canonical(expected)
    return scores, db


def _browser(sandbox, inputs, files, deadline, cancel):
    remaining = deadline - monotonic()
    if remaining < 1:
        raise TimeoutError("Browser evaluation expired")
    started = monotonic()
    spec = BrowserCheck.model_validate(inputs["browser_contract"])
    snapshot = {**files, **{name: value.encode("utf-8") for name, value in inputs["browser_files"].items()}}
    try:
        obs, _ = check_browser(sandbox, snapshot, spec, timeout=min(35, remaining), cancel=cancel)
    except SandboxError as error:
        if error.code in {"sandbox_timeout", "sandbox_cancelled"} or monotonic() - started > remaining:
            raise TimeoutError("Browser evaluation expired") from None
        if error.code == "sandbox_unavailable":
            raise AdapterUnavailable("artifact_sandbox_unavailable") from None
        if error.code in {"invalid_snapshot", "sandbox_output_limit"}:
            return False
        raise
    if obs["error"] == "chromium_unavailable":
        raise AdapterUnavailable("artifact_browser_unavailable")
    return obs.get("passed") is True and obs.get("isolated_backend") is True


def verify_artifact(case, reply, sandbox, *, timeout=25, cancel=None):
    """Stage bounded source and challenge stimuli; score independent observations in the host."""
    inputs = case.public.inputs
    snapshot = candidate_snapshot(inputs, reply)
    if snapshot is None:
        return dict.fromkeys(case.rubric, False)
    deadline = monotonic() + timeout
    checks = dict.fromkeys(case.rubric, True)
    http = inputs["runner"] == "http"
    for probe in case.expected["trials"]:
        scores, db = _observe(sandbox, snapshot, probe, http=http, previous_db=None, deadline=deadline, cancel=cancel)
        for key in scores.keys() & checks.keys():
            checks[key] &= scores[key]
        steps = [probe] if case.expected["repeat"] else probe["steps"]
        if steps:
            if db is None or not scores.get("persistence"):
                checks["restart"] = False
            else:
                for phase in steps:
                    scores, db = _observe(sandbox, snapshot, phase, http=http, previous_db=db, deadline=deadline, cancel=cancel)
                    checks["restart"] &= scores["behavior"] and scores["persistence"]
                    if db is None or not scores["persistence"]:
                        break
    if "browser" in checks:
        checks["browser"] = _browser(sandbox, inputs, snapshot, deadline, cancel)
    return checks


def artifact_adapter(sandbox):
    """Async adapter with a cancellation signal for the blocking OCI broker."""
    async def run(case, reply, timeout):
        if candidate_snapshot(case.public.inputs, reply) is None:
            raise CandidateSubmissionError("Invalid artifact submission")
        cancel = Event()
        task = asyncio.create_task(asyncio.to_thread(verify_artifact, case, reply, sandbox, timeout=timeout, cancel=cancel))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            cancel.set()
            # Cleanup belongs to the broker and may complete after the run deadline.
            def consume_result(finished):
                if not finished.cancelled():
                    finished.exception()
            task.add_done_callback(consume_result)
            raise
    return run
