"""Web service reader for the lab's read-only Dynamic Evaluation projection."""

import json
import math
import os
from pathlib import Path
import re
import stat

from .triggers import instant

MAX_BYTES = 196_608
MAX_RUNS = 12
_ID = r"[a-f0-9]{32}"
_CODE = r"[A-Za-z0-9_-]{1,64}"


def _match(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def _count(value):
    return type(value) is int and 0 <= value <= 10_000_000


def _number(value, maximum):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= maximum


def _score(row):
    if (type(row) is not dict or set(row) != {"passed", "scored", "sample"}
            or not all(_count(value) for value in row.values())
            or not 0 <= row["passed"] <= row["scored"] <= row["sample"] <= 300):
        raise ValueError("Invalid dynamic score")


def _run(run):
    if (type(run) is not dict or set(run) != {"id", "profile", "evidence", "state", "seed", "revision", "model", "mode",
                                             "timestamp", "overall", "groups", "seconds", "calls", "tokens", "cost_usd",
                                             "issues", "paired"}
            or not _match(run["id"], _ID) or not _match(run["seed"], _CODE)
            or not _match(run["revision"], r"[a-f0-9]{40}")
            or run["profile"] not in {"pr", "quick", "standard", "deep", "release"}
            or run["evidence"] not in {"evaluator_controls", "local_model"}
            or run["state"] not in {"finished", "paused", "identity_changed", "interrupted", "running"}
            or not _match(run["mode"], _CODE)
            or run["model"] is not None and not _match(run["model"], r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
            or type(run["timestamp"]) is not str or len(run["timestamp"]) > 40
            or not _number(run["seconds"], 86_400) or not _number(run["cost_usd"], 0)
            or not _count(run["calls"]) or not _count(run["tokens"])):
        raise ValueError("Invalid dynamic run summary")
    instant(run["timestamp"])
    _score(run["overall"])
    groups = run["groups"]
    if type(groups) is not dict or groups.keys() - {"category", "difficulty", "lane"}:
        raise ValueError("Invalid dynamic groups")
    for group in groups.values():
        if type(group) is not dict or len(group) > 12:
            raise ValueError("Invalid dynamic group")
        for key, score in group.items():
            if not _match(key, _CODE):
                raise ValueError("Invalid dynamic group name")
            _score(score)
    if type(run["issues"]) is not list or len(run["issues"]) > 20:
        raise ValueError("Invalid dynamic run issues")
    for issue in run["issues"]:
        if (type(issue) is not dict or set(issue) != {"id", "family", "slug", "outcome", "reason"}
                or not _match(issue["id"], r"d[0-9]{2,4}-[a-f0-9]{20}") or not _count(issue["family"])
                or not _match(issue["slug"], _CODE) or not _match(issue["reason"], _CODE)
                or issue["outcome"] not in {"fail", "error", "timeout", "budget", "interrupted", "blocked", "undecidable"}):
            raise ValueError("Invalid dynamic issue")
    pair = run["paired"]
    if pair is not None and (type(pair) is not dict or set(pair) != {"before", "count", "regressions", "gains"}
                             or not _match(pair["before"], _ID)
                             or not all(_count(pair[key]) for key in ("count", "regressions", "gains"))):
        raise ValueError("Invalid dynamic comparison")


def validate(document):
    if (type(document) is not dict or set(document) != {"version", "runs"}
            or type(document["version"]) is not int or document["version"] != 1
            or type(document["runs"]) is not list or len(document["runs"]) > MAX_RUNS):
        raise ValueError("Invalid dynamic evaluation projection")
    for run in document["runs"]:
        _run(run)
    return document


def read_dynamic(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("Use an absolute dynamic review file path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
                or info.st_mode & 0o027):
            raise PermissionError("Dynamic review requires a private regular file")
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Dynamic review exceeds byte limit")
    return validate(json.loads(data))
