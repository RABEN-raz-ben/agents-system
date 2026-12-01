"""Read-only reports for one project's approved schedule and checkpoint."""

import json
import re

from execution.protocol import SHA, source_path
from execution.repository_edits import eligible_source_path
from integrations.research import extract_excerpt
from memory.store import packed

from .state import AutomationError

_FIXES = {
    "KeyError": "Check which key the failing contract requires. Restore the producer's key or handle its documented absence at the lookup.",
    "IndexError": "Check the empty and last-element cases, then correct the sequence bounds used by the application.",
    "TypeError": "Compare the caller's value with the callee's expected type and correct the mismatched argument or return value.",
    "ValueError": "Check input normalization against the failing example and handle the documented input before conversion.",
    "NameError": "Check the unresolved name at the application frame and restore its intended binding.",
    "AttributeError": "Check the receiver's type at the failing access and correct the object supplied by the caller.",
    "ZeroDivisionError": "Check the expected behavior for a zero denominator and handle that case before dividing.",
    "ImportError": "Verify the module's public name and correct the import against the reviewed package layout.",
    "ModuleNotFoundError": "Check the module path against the reviewed package layout and dependency lock.",
}


def previous_observation(store, project, schedule_id, step_id, run_id):
    """A completed observation remains durable even if a later workflow step failed."""
    with store._lock:
        row = store._db.execute("""
            SELECT s.result FROM automation_schedules a JOIN automation_runs r ON r.schedule_id=a.id
            JOIN automation_run_steps s ON s.run_id=r.id
            WHERE a.project=? AND a.id=? AND s.step_id=? AND s.status='completed'
                AND r.sequence<(SELECT sequence FROM automation_runs WHERE id=? AND schedule_id=a.id)
            ORDER BY r.sequence DESC LIMIT 1
        """, (project, schedule_id, step_id, run_id)).fetchone()
    return json.loads(row["result"]) if row else None


def project_changes(files, previous):
    manifest = {}
    for entry in files:
        path, checksum = source_path(entry["path"]), entry["sha256"]
        if not isinstance(checksum, str) or not SHA.fullmatch(checksum) or path in manifest:
            raise AutomationError("invalid_receipt", "The managed file manifest was invalid")
        manifest[path] = checksum
    try:
        packed(manifest, 10_000)
    except ValueError:
        raise AutomationError("limit", "The managed file manifest exceeded the schedule checkpoint limit") from None
    old = previous["manifest"] if previous is not None else manifest
    changes = {"added": sorted(manifest.keys() - old.keys()), "removed": sorted(old.keys() - manifest.keys()),
               "modified": sorted(path for path in old.keys() & manifest.keys() if old[path] != manifest[path])}
    # Report all counts, with bounded path samples. The full checkpoint drives the next comparison.
    return {"source": "managed-workspace", "baseline": previous is None, "files": len(manifest),
            "manifest": manifest, "counts": {kind: len(paths) for kind, paths in changes.items()},
            "changes": {kind: paths[:10] for kind, paths in changes.items()}}


def new_issues(items, previous, repository):
    highest = previous["highest_observed_number"] if previous is not None else 0
    seen = {item["number"]: item for item in items}
    fresh = [dict(number=number, title=seen[number]["title"], url=seen[number]["url"])
             for number in sorted(seen) if previous is not None and number > highest]
    return {"repository": repository, "baseline": previous is None, "observed": len(seen), "page_limit": 10,
            "highest_observed_number": max([highest, *seen]), "new_issues": fresh}


def test_failures(store, project):
    # Only the latest actual verification per run is relevant. A later passing check clears an earlier failure.
    with store._lock:
        rows = store._db.execute("""
            WITH recent AS (
                SELECT r.id,r.sequence,json_extract(s.checkpoint,'$.verification.source_sha256') AS checked_source,
                    json_extract(s.checkpoint,'$.verification.failure_details') AS details
                FROM conversation_runs r JOIN conversations c ON c.id=r.conversation
                JOIN conversation_run_steps s ON s.run_id=r.id AND s.node_id='repository'
                WHERE c.project=? ORDER BY r.sequence DESC LIMIT 32
            )
            SELECT recent.*,e.id AS event_id,e.detail FROM recent LEFT JOIN conversation_run_events e
            ON e.id=(SELECT latest.id FROM conversation_run_events latest WHERE latest.run_id=recent.id
                AND latest.kind='repository.receipt' AND json_extract(latest.detail,'$.tool')='repository.verify'
                AND json_extract(latest.detail,'$.outcome')='returned' ORDER BY latest.id DESC LIMIT 1)
            ORDER BY recent.sequence DESC
        """, (project,)).fetchall()
    proposals = []
    for row in rows:
        if row["detail"] is None:
            continue
        receipt = json.loads(row["detail"])
        if receipt.get("check_status") != "failed":
            continue
        diagnostic = receipt.get("diagnostic")
        tests = receipt.get("tests", {})
        if diagnostic == "missing_test_summary":
            advice = "Inspect how the test entry point finishes and restore its expected terminal summary."
        elif diagnostic == "test_inventory_mismatch":
            advice = "Compare the discovered tests with the reviewed inventory and repair test discovery."
        elif tests.get("errors", 0):
            advice = "Inspect the error in the run's failed test, then propose an application-code fix and rerun the frozen suite."
        else:
            advice = "Trace the failed assertion to the application behavior, propose a correction, and rerun the frozen suite."
        counts = {key: tests[key] for key in ("run", "failures", "errors", "skipped")
                  if type(tests.get(key)) is int and 0 <= tests[key] < 10**7}
        source = receipt.get("source_sha256")
        hints = []
        if row["checked_source"] and row["checked_source"] == source:
            for detail in json.loads(row["details"] or "[]")[:2]:
                test = detail.get("test")
                if not isinstance(test, str) or not re.fullmatch(r"test[A-Za-z0-9_]{0,90}", test):
                    continue
                hint = {"test": test}
                exception = detail.get("exception")
                if isinstance(exception, str) and exception in _FIXES:
                    hint["exception"] = exception
                    hint["suggestion"] = _FIXES[exception]
                for frame in detail.get("frames", [])[::-1]:
                    if (isinstance(frame, dict) and isinstance(frame.get("path"), str)
                            and eligible_source_path(frame["path"]) and type(frame.get("line")) is int
                            and 0 < frame["line"] < 10**7):
                        hint.update(path=frame["path"], line=frame["line"])
                        break
                hints.append(hint)
        proposals.append({"run_id": row["id"], "event_id": row["event_id"],
                          "source_sha256": source if isinstance(source, str) and SHA.fullmatch(source) else None,
                          "tests": counts, "diagnostic": diagnostic if diagnostic in {
                              "tests_failed", "missing_test_summary", "test_inventory_mismatch"} else "verification_failed",
                          "locations": hints, "proposal": advice})
    return {"source": "project-repository-verification-receipts", "runs_inspected": len(rows),
            "latest_checks_found": sum(row["detail"] is not None for row in rows), "failure_count": len(proposals),
            "proposals": proposals[:12], "method": "diagnostic_rules", "applied": False}


def topic_report(source, topic):
    excerpt, score = extract_excerpt(source, topic)
    return {"topic": topic, "method": "extractive", "matched": score > 0, "excerpt": excerpt if score else "",
            "source": {field: source[field] for field in ("url", "title", "retrieved_at", "sha256", "truncated")}}
