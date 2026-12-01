"""Bounded, read-only laboratory review summaries for the operator console."""

import json
import os
import re
import stat
from pathlib import Path

from .triggers import instant


MAX_REVIEWS = 20
MAX_V1_BYTES = 8192
MAX_BYTES = 65536
MAX_CANDIDATES = 8
STAGES = ("observe", "reproduce", "hypothesis", "candidate", "evaluate", "compare", "report", "request-review")
OUTCOMES = {"qualified_for_review", "regressed", "inconclusive", "failed", "blocked"}
CANDIDATE_FIELDS = {"id", "kind", "verdict", "baseline", "candidate", "cohort", "regressions"}
_EXPERIMENT = {"experiment", "kind", "created_at", "status", "verdict", "stages", "candidates"}
_LEARNING = {"experiment", "recorded_at", "verdict", "qualified", "rejected", "reproduced"}
_STUDY = {"experiment", "kind", "created_at", "status", "verdict", "evidence", "reason", "calls", "candidates"}
STUDY_EVIDENCE = {
    "model-policy-study": {"inventory_only", "local_model", "fixture", "unattributed"},
    "improvement": {"reviewed_recipe", "local_model_oci", "fixture", "unavailable", "unattributed"},
}
STUDY_REASONS = {"installed_loopback_model_unavailable", "model_unavailable", "sandbox_unavailable"}
_SHA = re.compile(r"[a-f0-9]{64}")
_ID = re.compile(r"[a-f0-9]{32}")
_RECIPE = re.compile(r"[a-z][a-z0-9-]{0,63}")
_FIELDS = {"experiment", "created_at", "recipe", "state", "baseline", "candidate", "cohort", "regressions"}


def _legacy(document):
    if (type(document) is not dict or set(document) != {"version", "items"}
            or type(document["version"]) is not int or document["version"] != 1
            or type(document["items"]) is not list or len(document["items"]) > MAX_REVIEWS):
        raise ValueError("Invalid lab review document")
    ids = set()
    for item in document["items"]:
        if (type(item) is not dict or set(item) != _FIELDS
                or not all(isinstance(item[key], str) for key in ("experiment", "created_at", "recipe", "state"))
                or not _ID.fullmatch(item["experiment"]) or item["experiment"] in ids
                or not _RECIPE.fullmatch(item["recipe"]) or not 20 <= len(item["created_at"]) <= 40
                or item["state"] not in {"review", "rejected"}
                or not all(type(item[key]) is int for key in ("baseline", "candidate", "cohort", "regressions"))):
            raise ValueError("Invalid lab review record")
        instant(item["created_at"])
        cohort = item["cohort"]
        if (not 1 <= cohort <= 1000 or not 0 <= item["baseline"] <= cohort
                or not 0 <= item["candidate"] <= cohort
                or not 0 <= item["regressions"] <= min(item["baseline"], cohort - item["candidate"])
                or item["state"] == "review" and (item["regressions"] or item["candidate"] <= item["baseline"])):
            raise ValueError("Invalid lab review metrics")
        ids.add(item["experiment"])
    return document


def _identifier(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _count(value, maximum):
    return type(value) is int and 0 <= value <= maximum


def _choice(value, choices):
    return type(value) is str and value in choices


def _candidate(item):
    if (type(item) is not dict or set(item) != CANDIDATE_FIELDS or not _identifier(item["id"], _SHA)
            or not _choice(item["kind"], {"workflow", "routing", "prompt"})
            or not _choice(item["verdict"], {"qualified_for_review", "regressed", "inconclusive"})):
        raise ValueError("Invalid candidate summary")
    cohort = item["cohort"]
    if (not _count(cohort, 1000) or not cohort or not _count(item["baseline"], cohort)
            # Regression totals also include independent control cases outside the held-out score.
            or not _count(item["candidate"], cohort) or not _count(item["regressions"], 8192)
            or item["verdict"] == "qualified_for_review" and (item["regressions"] or item["candidate"] <= item["baseline"])):
        raise ValueError("Invalid candidate metrics")


def _studies(rows):
    if type(rows) is not list or len(rows) > MAX_REVIEWS:
        raise ValueError("Invalid study history")
    seen = set()
    for row in rows:
        if (type(row) is not dict or set(row) != _STUDY or not _identifier(row["experiment"], _ID)
                or row["experiment"] in seen or not _choice(row["kind"], STUDY_EVIDENCE)
                or not _choice(row["evidence"], STUDY_EVIDENCE[row["kind"]])
                or not _choice(row["status"], {"running", "completed", "failed", "interrupted"})
                or row["reason"] is not None and not _choice(row["reason"], STUDY_REASONS)
                or row["calls"] is not None and not _count(row["calls"], 1000)
                or row["candidates"] is not None and not _count(row["candidates"], MAX_CANDIDATES)):
            raise ValueError("Invalid study summary")
        instant(row["created_at"])
        if row["status"] in {"running", "interrupted"}:
            if row["verdict"] is not None:
                raise ValueError("Unfinished study has a verdict")
        elif not _choice(row["verdict"], OUTCOMES):
            raise ValueError("Invalid study verdict")
        if row["status"] == "failed" and row["verdict"] not in {"failed", "blocked"}:
            raise ValueError("Failed study cannot report success")
        if row["reason"] is not None and row["verdict"] != "blocked":
            raise ValueError("Unavailable resource attached to an unblocked study")
        if row["evidence"] == "inventory_only" and (row["verdict"], row["calls"], row["candidates"], row["reason"]) != (
                "blocked", 0, 0, "installed_loopback_model_unavailable"):
            raise ValueError("Invalid model preflight outcome")
        if row["evidence"] in {"fixture", "unavailable"} and row["verdict"] == "qualified_for_review":
            raise ValueError("Unmeasured study cannot qualify for review")
        seen.add(row["experiment"])


def validate_reviews(document):
    if type(document) is not dict or type(document.get("version")) is not int:
        raise ValueError("Invalid lab review version")
    if document["version"] == 1:
        return _legacy(document)
    if document["version"] == 3:
        if set(document) != {"version", "items", "experiments", "learnings", "studies"}:
            raise ValueError("Invalid lab study projection")
        validate_reviews({key: document[key] for key in ("items", "experiments", "learnings")} | {"version": 2})
        _studies(document["studies"])
        experiment_ids = {row["experiment"] for row in document["experiments"]}
        if any(study["experiment"] in experiment_ids for study in document["studies"]):
            raise ValueError("Conflicting experiment and study identities")
        return document
    if (document["version"] != 2 or set(document) != {"version", "items", "experiments", "learnings"}
            or not all(type(document[key]) is list and len(document[key]) <= MAX_REVIEWS
                       for key in ("experiments", "learnings"))):
        raise ValueError("Invalid lab dashboard document")
    _legacy({"version": 1, "items": document["items"]})
    results = {}
    for run in document["experiments"]:
        if (type(run) is not dict or set(run) != _EXPERIMENT or not _identifier(run["experiment"], _ID)
                or run["experiment"] in results or run["kind"] != "general-improvement"
                or not _choice(run["status"], {"running", "completed", "failed", "interrupted"})
                or type(run["stages"]) is not list or len(run["stages"]) > len(STAGES)
                or any(not _choice(s, STAGES) for s in run["stages"])
                or len(set(run["stages"])) != len(run["stages"])
                or type(run["candidates"]) is not list or len(run["candidates"]) > MAX_CANDIDATES):
            raise ValueError("Invalid experiment history")
        instant(run["created_at"])
        if run["status"] in {"running", "interrupted"}:
            if run["verdict"] is not None or run["candidates"]:
                raise ValueError("Unfinished experiment has a terminal result")
        elif not _choice(run["verdict"], OUTCOMES):
            raise ValueError("Invalid terminal verdict")
        if run["status"] == "failed" and run["verdict"] not in {"failed", "blocked"}:
            raise ValueError("Invalid failed experiment")
        for candidate in run["candidates"]:
            _candidate(candidate)
        if len({c["id"] for c in run["candidates"]}) != len(run["candidates"]):
            raise ValueError("Duplicate candidate")
        qualified = sum(candidate["verdict"] == "qualified_for_review" for candidate in run["candidates"])
        if bool(qualified) != (run["verdict"] == "qualified_for_review") or (qualified and "request-review" not in run["stages"]):
            raise ValueError("Candidate review counts disagree with the terminal verdict")
        results[run["experiment"]] = (run["verdict"], qualified, len(run["candidates"]) - qualified)
    seen = set()
    for record in document["learnings"]:
        if (type(record) is not dict or set(record) != _LEARNING or not _identifier(record["experiment"], _ID)
                or record["experiment"] in seen or not _choice(record["verdict"], OUTCOMES)
                or not all(_count(record[key], 1000) for key in ("qualified", "rejected", "reproduced"))
                or results.get(record["experiment"]) != (record["verdict"], record["qualified"], record["rejected"])):
            raise ValueError("Invalid learning record")
        instant(record["recorded_at"])
        seen.add(record["experiment"])
    return document


def read_reviews(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("Use an absolute lab review file path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
                or stat.S_IMODE(info.st_mode) & 0o037):
            raise ValueError("Invalid lab review file")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Lab review file exceeds its byte limit")
    document = validate_reviews(json.loads(raw))
    if document["version"] == 1 and len(raw) > MAX_V1_BYTES:
        raise ValueError("Legacy lab review file exceeds its byte limit")
    return document
