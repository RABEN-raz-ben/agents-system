"""Project fixed aggregate evidence from the lab ledger into the administrator review feed."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from automation.lab_reviews import CANDIDATE_FIELDS, MAX_BYTES, MAX_CANDIDATES, MAX_REVIEWS, STAGES, STUDY_REASONS, read_reviews, validate_reviews

from .state import encoded


def _general(ledger):
    experiments, learnings = [], []
    rows = ledger.db.execute("""SELECT id,kind,status,created_at,json_extract(result,'$.verdict') AS verdict,
        json_type(result,'$.candidates') AS candidate_type,json_extract(result,'$.candidates') AS candidates FROM runs WHERE kind='general-improvement'
        ORDER BY created_at DESC,id DESC LIMIT ?""", (MAX_REVIEWS,))
    for row in rows:
        if row["candidate_type"] not in {None, "array"}:
            raise ValueError("Invalid candidate list in the lab ledger")
        raw = json.loads(row["candidates"]) if row["candidates"] is not None else []
        if type(raw) is not list or len(raw) > MAX_CANDIDATES:
            raise ValueError("Invalid candidate inventory")
        completed = {step[0] for step in ledger.db.execute(
            "SELECT step FROM checkpoints WHERE run_id=? AND step IN (" + ",".join("?" for _ in STAGES) + ")",
            (row["id"], *STAGES))}
        experiments.append({"experiment": row["id"], "kind": row["kind"], "created_at": row["created_at"],
                            "status": row["status"], "verdict": row["verdict"],
                            "stages": [step for step in STAGES if step in completed],
                            "candidates": [{key: candidate[key] for key in CANDIDATE_FIELDS} for candidate in raw]})
        learning = ledger.db.execute("""SELECT recorded_at,verdict,
            CASE json_type(note,'$.qualified') WHEN 'integer' THEN json_extract(note,'$.qualified') END AS qualified,
            CASE json_type(note,'$.rejected') WHEN 'integer' THEN json_extract(note,'$.rejected') END AS rejected,
            CASE json_type(note,'$.reproduced') WHEN 'integer' THEN json_extract(note,'$.reproduced') END AS reproduced
            FROM learnings WHERE run_id=?""", (row["id"],)).fetchone()
        if learning is not None and row["status"] in {"completed", "failed"}:
            learnings.append({"experiment": row["id"], **dict(learning)})
    return experiments, learnings


def _study_history(ledger):
    # Select fixed scalar columns only. Policies, model names, patches, protected cases and paths stay in the lab.
    rows = ledger.db.execute("""
        SELECT id AS experiment,kind,created_at,status,json_extract(result,'$.verdict') AS verdict,
               json_extract(result,'$.reason') AS reason,json_extract(result,'$.evidence') AS model_evidence,
               json_extract(result,'$.generation.method') AS method,json_extract(result,'$.generation.runtime') AS runtime,
               json_extract(result,'$.generation.model_source') AS model_source,
               CASE WHEN json_type(result,'$.inference_calls')='integer' THEN json_extract(result,'$.inference_calls')
                    WHEN json_type(result,'$.generation.calls')='integer' THEN json_extract(result,'$.generation.calls') END AS calls,
               CASE WHEN json_type(result,'$.candidates')='array' THEN json_array_length(result,'$.candidates')
                    WHEN kind='improvement' AND json_type(result,'$.candidate')='object' THEN 1 END AS candidates
        FROM runs WHERE kind IN ('improvement','model-policy-study') ORDER BY created_at DESC,id DESC LIMIT ?""", (MAX_REVIEWS,))
    summaries = []
    for row in rows:
        reason = row["reason"] if row["reason"] in STUDY_REASONS else None
        evidence = "unattributed"
        if row["kind"] == "model-policy-study":
            if row["model_evidence"] in {"inventory_only", "local_model"}:
                evidence = row["model_evidence"]
            elif row["model_evidence"] in {"mock", "simulated", "transport_fixture"}:
                evidence = "fixture"
        elif row["runtime"] == "simulated_fixture" or row["model_source"] == "deterministic_fixture":
            evidence = "fixture"
        elif row["method"] == "reviewed_recipe":
            evidence = "reviewed_recipe"
        elif row["method"] == "relay_repository_agent" and row["runtime"] == "immutable_oci" and row["model_source"] == "local_inference":
            evidence = "local_model_oci"
        elif reason in {"sandbox_unavailable", "model_unavailable"}:
            evidence = "unavailable"
        summary = {key: row[key] for key in ("experiment", "kind", "created_at", "status", "verdict", "calls", "candidates")}
        summaries.append(dict(summary, evidence=evidence, reason=reason))
    return summaries


def export_reviews(ledger, path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Use an absolute regular path for the lab review export")
    if path.exists():
        read_reviews(path)
    # Match the original 100-run window without reading private inputs or checkpoint bodies into the exporter.
    items = [dict(row) for row in ledger.db.execute("""
        WITH recent AS (SELECT id,created_at,status,kind FROM runs ORDER BY created_at DESC,id DESC LIMIT 100)
        SELECT recent.id AS experiment,recent.created_at,
               json_extract(h.evidence,'$.proposal.recipe') AS recipe,
               CASE json_extract(r.result,'$.verdict') WHEN 'qualified_for_review' THEN 'review' ELSE 'rejected' END AS state,
               CASE json_type(r.result,'$.baseline.correct') WHEN 'integer' THEN json_extract(r.result,'$.baseline.correct') END AS baseline,
               CASE json_type(r.result,'$.candidate.correct') WHEN 'integer' THEN json_extract(r.result,'$.candidate.correct') END AS candidate,
               CASE json_type(r.result,'$.baseline.cases') WHEN 'integer' THEN json_extract(r.result,'$.baseline.cases') END AS cohort,
               CASE WHEN json_type(r.result,'$.comparison.regressions')='array'
                    THEN json_array_length(r.result,'$.comparison.regressions') END AS regressions
        FROM recent JOIN runs AS r ON r.id=recent.id
        LEFT JOIN checkpoints AS h ON h.run_id=recent.id AND h.step='hypothesis'
        WHERE recent.kind='improvement' AND recent.status='completed' AND json_type(h.evidence,'$.proposal.recipe')='text'
        ORDER BY recent.created_at DESC,recent.id DESC
        LIMIT ?""", (MAX_REVIEWS,))]
    experiments, learnings = _general(ledger)
    payload = ({"version": 2, "items": items, "experiments": experiments, "learnings": learnings}
               if experiments else {"version": 1, "items": items})
    studies = _study_history(ledger)
    legacy_ids = {item["experiment"] for item in items}
    if any(row["experiment"] not in legacy_ids or row["evidence"] != "unattributed" for row in studies):
        payload = {"version": 3, "items": items, "experiments": experiments, "learnings": learnings, "studies": studies}
    raw = (encoded(validate_reviews(payload)) + "\n").encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Lab review export exceeds its byte limit")
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".relay-review-", delete=False) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), 0o640)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    summary = {"items": len(items)}
    if experiments:
        summary.update(experiments=len(experiments), learnings=len(learnings))
    if payload["version"] == 3:
        summary["studies"] = len(studies)
    return summary
