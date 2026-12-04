"""Bounded project performance summaries for the operator workspace."""

import json
import math
from statistics import median

from fastapi import APIRouter, Depends, Request

from backend.schemas import Project
from security.ingress import writer


router = APIRouter(prefix="/api/projects", dependencies=[Depends(writer)])
SAMPLE = 24
THREADS = 24
# Project only scalar counters. Historical/corrupt usage cannot cause a transcript or
# an oversized stored value to be loaded into the dashboard.
COLUMNS = "status, CASE WHEN length(usage) <= 4096 THEN usage END AS usage"


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 2**53 and math.isfinite(value)


def _summarize(rows):
    states = [row["status"] for row in rows]
    usage = []
    for row in rows:
        try:
            entry = json.loads(row["usage"]) if row["usage"] else None
        except (ValueError, RecursionError):
            entry = None
        if isinstance(entry, dict):
            usage.append((row["status"], entry))
    def measures(key, *, terminal=False, integers=False):
        return [v[key] for state, v in usage if _number(v.get(key))
                and (not integers or type(v[key]) is int)
                and (not terminal or state not in {"running", "queued"})]
    tokens = measures("total_tokens", integers=True)
    elapsed = measures("elapsed_ms", terminal=True)
    costs = measures("cost_usd")
    uncertain = measures("uncertain_calls", integers=True)
    return {
        "sampled": len(states), "completed": states.count("completed"), "failed": states.count("failed"),
        "cancelled": states.count("cancelled"), "interrupted": states.count("interrupted"),
        "active": states.count("running") + states.count("queued"), "usage_records": len(tokens),
        "total_tokens": sum(tokens) if tokens else None, "cost_records": len(costs),
        "cost_usd": round(math.fsum(costs), 8) if costs else None, "uncertain_records": len(uncertain),
        "uncertain_calls": sum(uncertain) if uncertain else None, "elapsed_records": len(elapsed),
        "median_elapsed_ms": median(elapsed) if elapsed else None,
    }


@router.get("/{project}/insights")
def insights(project: Project, request: Request):
    return project_sample(request.app.state.store, project)


def project_sample(store, project):
    with store._lock:
        store.conversations.project(project)
        tasks = store._db.execute(
            f"SELECT {COLUMNS} FROM tasks WHERE project=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (project, SAMPLE)).fetchall()
        threads = store._db.execute(
            "SELECT id FROM conversations WHERE project=? ORDER BY created_at DESC, id DESC LIMIT ?",
            (project, THREADS + 1)).fetchall()
        sequences = []
        for thread in threads[:THREADS]:
            sequences.extend(row[0] for row in store._db.execute(
                "SELECT sequence FROM conversation_runs WHERE conversation=? ORDER BY sequence DESC LIMIT ?",
                (thread["id"], SAMPLE)))
        latest = sorted(sequences, reverse=True)[:SAMPLE]
        runs = []
        if latest:
            slots = ",".join("?" for _ in latest)
            runs = store._db.execute(
                f"SELECT {COLUMNS} FROM conversation_runs WHERE sequence IN ({slots})", latest).fetchall()
    return {"project": project, "sample_limit": SAMPLE, "conversation_thread_limit": THREADS,
            "threads_sampled": min(len(threads), THREADS), "more_threads": len(threads) > THREADS,
            "tasks": _summarize(tasks), "conversation_runs": _summarize(runs)}
