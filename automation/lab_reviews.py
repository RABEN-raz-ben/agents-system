"""Bounded, read-only laboratory review summaries for the operator console."""

import json
import os
import re
import stat
from pathlib import Path

from .triggers import instant


MAX_REVIEWS = 20
MAX_BYTES = 8192
_ID = re.compile(r"[a-f0-9]{32}")
_RECIPE = re.compile(r"[a-z][a-z0-9-]{0,63}")
_FIELDS = {"experiment", "created_at", "recipe", "state", "baseline", "candidate", "cohort", "regressions"}


def validate_reviews(document):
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
    return validate_reviews(json.loads(raw))
