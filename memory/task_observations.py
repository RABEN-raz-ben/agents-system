"""Project-scoped, text-free task observations for a reviewed handoff to the lab."""

from hashlib import sha256
import json
import re
import sqlite3
from time import monotonic


MAX_ROWS = 64
_MAX_SIGNALS = 5
_MAX_EVENTS = 48
_PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
_REF = re.compile(r"[0-9a-f]{32}")
_SHA = re.compile(r"[0-9a-f]{64}")
SOURCES = {"task", "conversation", "automation"}
STATES = {"completed", "failed", "interrupted", "cancelled", "expired", "uncertain", "skipped"}
PROVENANCE = {"simulated", "local_reported", "external_reported", "deterministic", "unattributed"}
SIGNALS = {
    "invalid_plan": "planning",
    "frozen_tests_failed": "coding", "check_inventory_mismatch": "coding",
    "tool_call_rejected": "tool_use", "tool_unavailable": "tool_use",
    "index_timeout": "memory", "lexical_fallback": "memory",
    "model_unavailable": "model_routing", "model_error": "model_routing",
    "interrupted": "reliability", "uncertain": "reliability", "attempt_limit": "reliability",
    "deadline": "execution", "budget_exhausted": "execution", "sandbox_unavailable": "execution",
    "checks_failed": "execution",
}
_ERRORS = {"invalid_plan", "index_timeout", "model_unavailable", "model_error", "attempt_limit",
           "deadline", "budget_exhausted", "sandbox_unavailable", "checks_failed"}
# SQL projects only a bounded discriminator from structured errors. Never read provider messages.
_ERROR_SQL = """CASE WHEN json_valid(r.error) THEN substr(json_extract(r.error,'$.code'),1,48) END"""
_SAMPLES = {
    "task": """SELECT r.id,r.status,r.updated_at,NULL AS error,NULL AS strategy,NULL AS simulated
        FROM tasks r WHERE r.project=?""",
    "conversation": f"""SELECT r.id,r.status,r.updated_at,{_ERROR_SQL} AS error,
        CASE WHEN json_valid(r.plan) THEN json_extract(r.plan,'$.strategy')='skill' END AS strategy,
        CASE WHEN json_valid(r.result) THEN json_type(r.result,'$.simulated') END AS simulated
        FROM conversation_runs r JOIN conversations c ON c.id=r.conversation WHERE c.project=?""",
    "automation": f"""SELECT r.id,r.status,r.updated_at,{_ERROR_SQL} AS error,NULL AS strategy,NULL AS simulated
        FROM automation_runs r JOIN automation_schedules s ON s.id=r.schedule_id WHERE s.project=?""",
}
# Each window has a hard row limit. Pre-filter only at the outer query so unlimited streams of
# private event types cannot cause an unbounded scan for the last interesting event.
_EVENT_SQL = """SELECT kind,
    json_extract(detail,'$.provider') AS provider, json_type(detail,'$.simulated') AS simulated,
    json_extract(detail,'$.method') AS method, json_extract(detail,'$.tool') AS tool,
    json_extract(detail,'$.status') AS status, json_extract(detail,'$.error.code') AS code,
    json_extract(detail,'$.outcome') AS outcome, json_extract(detail,'$.check_status') AS checked,
    json_extract(detail,'$.diagnostic') AS diagnostic, json_extract(detail,'$.source_sha256') AS source_sha,
    json_extract(detail,'$.base') AS base, json_extract(detail,'$.argv') AS argv,
    json_type(detail,'$.declared_cases') AS count_type, json_extract(detail,'$.declared_cases') AS declared
    FROM (SELECT kind,detail FROM {table} WHERE {key}=? ORDER BY id DESC LIMIT ?)
    WHERE kind IN ('model.call','memory.retrieved','tool.receipt','repository.receipt','skill.completed')
    AND json_valid(detail)"""


def _digest(value):
    return sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def _records(db, sql, args):
    cursor = db.execute(sql, args)
    columns = [col[0] for col in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor]


def _scheduled_provenance(db, run_id):
    # Ordinary schedule checkpoints can include report bodies. Request only trusted action
    # names, step state and the summary's simulation flag; neither arguments nor results leave SQLite.
    steps = _records(db, """SELECT json_extract(s.spec,'$.steps[' || t.position || '].action') AS action,
                t.status, CASE WHEN json_valid(t.result) THEN json_type(t.result,'$.simulated') END AS simulated
            FROM automation_run_steps t JOIN automation_runs r ON r.id=t.run_id
            JOIN automation_schedules s ON s.id=r.schedule_id
            WHERE t.run_id=? ORDER BY t.position LIMIT 16""", (run_id,))
    ran = [s for s in steps if s["status"] in {"completed", "failed", "uncertain", "running"}]
    if any(s["action"] == "model.summarize" and s["simulated"] == "true" for s in ran):
        return "simulated"
    local_actions = {"project.summary", "project.source_status", "project.changes", "project.test_failures",
                     "models.catalog", "host.health", "skill.run", "lab.enqueue"}
    if ran and all(s["action"] in local_actions for s in ran):
        return "deterministic"
    return "unattributed"


def _observation(db, project, source, row):
    direct_code = row["error"] if isinstance(row["error"], str) else None
    signals = {direct_code} if direct_code in _ERRORS else set()
    if row["status"] in ("interrupted", "uncertain"):
        signals.add(row["status"])
    origins = set()
    check = None
    verification_seen = False
    if source == "automation":
        origins.add(_scheduled_provenance(db, row["id"]))
    else:
        table, key = ("events", "task_id") if source == "task" else ("conversation_run_events", "run_id")
        for event in _records(db, _EVENT_SQL.format(table=table, key=key), (row["id"], _MAX_EVENTS)):
            kind = event["kind"]
            if kind == "model.call":
                if event["provider"] == "mock" or event["simulated"] == "true":
                    origins.add("simulated")
                elif event["provider"] in ("local", "external") and event["simulated"] == "false":
                    origins.add(event["provider"] + "_reported")
                else:
                    origins.add("unattributed")
            elif kind == "memory.retrieved" and event["method"] == "lexical_fallback":
                signals.add("lexical_fallback")
            elif kind == "tool.receipt" and event["status"] == "error":
                if event["code"] in ("invalid_call", "invalid_arguments"):
                    signals.add("tool_call_rejected")
                elif event["code"] == "tool_unavailable":
                    signals.add("tool_unavailable")
            elif kind == "skill.completed" and row["strategy"] == 1:
                origins.add("deterministic")
            elif (kind == "repository.receipt" and event["tool"] == "repository.verify"
                  and event["outcome"] == "returned" and not verification_seen):
                verification_seen = True
                if event["checked"] == "failed" and event["diagnostic"] in ("tests_failed", "test_inventory_mismatch"):
                    signals.add("frozen_tests_failed" if event["diagnostic"] == "tests_failed" else "check_inventory_mismatch")
                    # A matching binding lets triage identify *observed* repeat failures.
                    # It does not identify the interpreter, runtime image, test data or failure cause.
                    digest_fields = (event["base"], event["source_sha"])
                    if (all(isinstance(x, str) and _SHA.fullmatch(x) for x in digest_fields)
                            and event["count_type"] == "integer" and 1 <= event["declared"] <= 10**6
                            and event["argv"] in ('["python","-m","unittest","discover"]',
                                                  '["python","-m","unittest","discover","-s","test"]',
                                                  '["python","-m","unittest","discover","-s","tests"]')):
                        check = _digest([project, *digest_fields, event["argv"], event["declared"], event["diagnostic"]])
    if row["simulated"] == "true":
        origins.add("simulated")
    provenance = next(iter(origins)) if len(origins) == 1 else "unattributed"
    if "simulated" in origins:
        provenance = "simulated"
    ordered = [code for code in SIGNALS if code in signals]
    return {"ref": _digest([project, source, row["id"]])[:32], "source": source, "status": row["status"],
            "provenance": provenance, "signals": ordered[:_MAX_SIGNALS], "check": check}


def collect_outcomes(db, *, project, limit=8):
    """Collect a window in a bounded read. The caller owns the connection and its lock."""
    if (not isinstance(project, str) or not _PROJECT.fullmatch(project)
            or type(limit) is not int or not 1 <= limit <= MAX_ROWS):
        raise ValueError("Select a project and a bounded task observation window")
    deadline = monotonic() + 1.0
    db.set_progress_handler(lambda: int(monotonic() > deadline), 2000)
    try:
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
            raise KeyError("Project unavailable")
        rows = []
        statuses = ",".join("?" for _ in STATES)
        for source, sql in _SAMPLES.items():
            sql += f" AND r.status IN ({statuses}) ORDER BY r.updated_at DESC,r.id DESC LIMIT ?"
            rows.extend((source, row) for row in _records(db, sql, (project, *sorted(STATES), limit)))
        rows.sort(key=lambda entry: (entry[1]["updated_at"], entry[0], entry[1]["id"]), reverse=True)
        return {"version": 1, "rows": [_observation(db, project, source, row) for source, row in rows[:limit]]}
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            raise ValueError("Task observation window exceeded its read budget") from None
        raise
    finally:
        db.set_progress_handler(None, 0)


def validate_observations(packet, *, max_rows=MAX_ROWS):
    if (type(max_rows) is not int or not 1 <= max_rows <= MAX_ROWS or type(packet) is not dict
            or packet.keys() != {"version", "rows"} or type(packet["version"]) is not int or packet["version"] != 1
            or type(packet["rows"]) is not list or len(packet["rows"]) > max_rows):
        raise ValueError("Invalid lab observation window")
    seen = set()
    rows = []
    for row in packet["rows"]:
        if (type(row) is not dict or row.keys() != {"ref", "source", "status", "provenance", "signals", "check"}
                or type(row["ref"]) is not str or not _REF.fullmatch(row["ref"]) or row["ref"] in seen
                or type(row["source"]) is not str or row["source"] not in SOURCES
                or type(row["status"]) is not str or row["status"] not in STATES
                or type(row["provenance"]) is not str or row["provenance"] not in PROVENANCE
                or type(row["signals"]) is not list or len(row["signals"]) > _MAX_SIGNALS
                or any(type(s) is not str or s not in SIGNALS for s in row["signals"])
                or len(set(row["signals"])) != len(row["signals"])):
            raise ValueError("Invalid task observation")
        if row["check"] is not None and (
            type(row["check"]) is not str or not _SHA.fullmatch(row["check"]) or row["source"] != "conversation"
            or not set(row["signals"]) & {"frozen_tests_failed", "check_inventory_mismatch"}
        ):
            raise ValueError("Invalid observation check binding")
        seen.add(row["ref"])
        rows.append({**row, "signals": list(row["signals"])})
    return {"version": 1, "rows": rows}
