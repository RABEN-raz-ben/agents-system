"""Export bounded metrics without exposing the evaluator database to the web app."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from automation.dynamic_reviews import MAX_BYTES, MAX_RUNS, read_dynamic, validate

from .cohort import canonical
from .results import paired
from .runner import KIND


def _score(metrics):
    return {key: metrics.get(key, 0) for key in ("passed", "scored", "sample")}


def snapshot(ledger):
    exported, completed = [], []
    entries = ledger.db.execute(
        "SELECT id,inputs,result,status,created_at FROM runs WHERE kind=? ORDER BY created_at DESC,id DESC LIMIT ?",
        (KIND, MAX_RUNS)).fetchall()
    for entry in reversed(entries):
        inputs = json.loads(entry["inputs"])
        result = json.loads(entry["result"] or "{}")
        metrics = result.get("metrics", {})
        overall = metrics.get("overall", {})
        comparable = None
        if result.get("state") == "finished":
            for previous in reversed(completed):
                try:
                    report = paired(previous, result)
                except ValueError:
                    continue
                comparable = {"before": previous["run_id"], "count": report["paired"],
                              "regressions": len(report["regressions"]), "gains": len(report["gains"])}
                break
            completed.append(result)
        issues = [row for row in result.get("rows", []) if row["outcome"] != "pass"]
        issues.sort(key=lambda row: row["outcome"] in {"blocked", "undecidable"})
        exported.append({
            "id": entry["id"], "timestamp": entry["created_at"], "profile": inputs["profile"], "seed": inputs["seed"],
            "evidence": inputs["evidence"], "state": result.get("state", entry["status"]),
            "revision": inputs["revision"]["sha"], "mode": inputs["config"]["mode"], "model": inputs["config"].get("model"),
            **({"proposal": inputs["config"]["proposal_id"]} if "proposal_id" in inputs["config"] else {}),
            "overall": _score(overall), "groups": {key: {group: _score(scores) for group, scores in values.items()}
                                                   for key, values in metrics.get("groups", {}).items()},
            "seconds": result.get("wall_seconds", 0), "calls": overall.get("calls", 0), "tokens": overall.get("tokens", 0),
            "cost_usd": overall.get("cost_usd", 0), "paired": comparable,
            "issues": [{key: row[key] for key in ("id", "family", "slug", "outcome", "reason")} for row in issues[:20]],
        })
    return validate({"version": 1, "runs": exported[::-1], "strategies": _strategies(ledger)})



def _strategies(ledger):
    from .strategy import EXPERIMENT_KIND, PROPOSAL_KIND

    candidates = ledger.db.execute(
        "SELECT id,result FROM runs WHERE kind=? AND status='completed' ORDER BY created_at DESC,id DESC LIMIT ?",
        (PROPOSAL_KIND, MAX_RUNS),
    ).fetchall()
    projected = []
    for row in candidates:
        candidate = json.loads(row["result"])
        experiments = ledger.db.execute(
            "SELECT id,inputs,result,status FROM runs WHERE kind=? AND json_extract(inputs,'$.proposal_id')=? "
            "ORDER BY created_at DESC,id DESC LIMIT 3",
            (EXPERIMENT_KIND, row["id"]),
        ).fetchall()
        trials = []
        for stored in experiments:
            result = json.loads(stored["result"] or "{}")
            inputs = json.loads(stored["inputs"])
            config = inputs["variants"]["baseline"]
            comparisons = {}
            for stage, effect in result.get("comparisons", {}).items():
                comparisons[stage] = {
                    "paired": effect["paired"], "gains": len(effect["gains"]),
                    "regressions": len(effect["regressions"]), "baseline": _score(effect["baseline"]),
                    "candidate": _score(effect["candidate"]),
                }
            trials.append({
                "id": stored["id"], "state": result.get("state", stored["status"]), "reason": result.get("reason"),
                "baseline": config["mode"], "model": config["model"], "revision": inputs["revision"]["sha"],
                "comparisons": comparisons,
            })
        projected.append({"id": row["id"], "digest": candidate["digest"], "source": candidate["source"],
                          "settings": candidate["settings"], "trials": trials})
    return projected


def export(ledger, path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Use an absolute regular path for the dynamic evaluation export")
    if path.exists():
        read_dynamic(path)
    doc = snapshot(ledger)
    raw = (canonical(doc) + "\n").encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Dynamic evaluation export exceeds byte limit")
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".relay-dynamic-", delete=False) as file:
            temporary = Path(file.name)
            os.fchmod(file.fileno(), 0o640)
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"runs": len(doc["runs"])}
