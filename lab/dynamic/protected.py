"""Air-gapped exchange: the contestant receives a public packet, the evaluator retains the manifest."""

import os
from pathlib import Path
import re
import stat

from .cohort import canonical, digest
from .contract import Case, DIFFICULTIES, DIMENSIONS, Family, LANGUAGES, PublicTask
from .grading import object_reply, structured_grade

MAX_MANIFEST = 1_048_576


def _read(path, *, private=False):
    path = Path(path).absolute()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_MANIFEST
                or private and (stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid())):
            raise PermissionError("Invalid evaluator exchange file")
        raw = stream.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise ValueError("Evaluator exchange file is too large")
    import json
    from .grading import _non_json, _unique
    value = json.loads(raw, object_pairs_hook=_unique, parse_constant=_non_json)
    canonical(value).encode()
    return value


def load_manifest(path, commitment, repo=None):
    supplied = Path(path).absolute()
    if supplied.is_symlink():
        raise PermissionError("Use a regular protected manifest file")
    path = supplied.resolve(strict=True)
    if repo is None:
        repo = Path(__file__).resolve().parents[2]
    if path.is_relative_to(Path(repo).resolve()):
        raise PermissionError("Keep protected data outside the shared checkout")
    manifest = _read(path, private=True)
    if (type(manifest) is not dict or set(manifest) != {"version", "cohort_nonce", "tasks"}
            or type(manifest["version"]) is not int or manifest["version"] != 1
            or type(manifest["cohort_nonce"]) is not str or not re.fullmatch(r"[a-f0-9]{32,64}", manifest["cohort_nonce"])
            or digest(manifest) != commitment or type(manifest["tasks"]) is not list
            or not 1 <= len(manifest["tasks"]) <= 300):
        raise ValueError("Protected cohort does not match its reviewed commitment")
    seen = set()
    keys = {"id", "language", "difficulty", "prompt", "inputs", "expected", "rubric"}
    cases = []
    for task in manifest["tasks"]:
        if (type(task) is not dict or set(task) != keys or type(task["id"]) is not str
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", task["id"]) or task["id"] in seen
                or task["language"] not in LANGUAGES or task["difficulty"] not in DIFFICULTIES
                or type(task["prompt"]) is not str or not task["prompt"] or type(task["inputs"]) is not dict
                or len(canonical([task["prompt"], task["inputs"]]).encode()) > 65_536
                or type(task["expected"]) is not dict or not task["expected"] or type(task["rubric"]) is not dict
                or task["rubric"].keys() - task["expected"].keys()
                or any(type(v) is not str or v not in DIMENSIONS for v in task["rubric"].values())):
            raise ValueError("Malformed protected case")
        seen.add(task["id"])
        public = PublicTask(task["id"], task["prompt"], task["inputs"], task["language"], "structured")
        family = Family(0, "protected", "protected", None)
        cases.append(Case(public, family, task["difficulty"], task["expected"], task["rubric"]))
    return cases


def packet(cases):
    public = [{"id": case.public.id, "language": case.public.language, "prompt": case.public.prompt,
               "inputs": case.public.inputs} for case in cases]
    return {"version": 1, "packet": digest(public), "tasks": public}


def _outcomes(cases, submissions_path):
    replies = _read(submissions_path)
    if (type(replies) is not dict or set(replies) != {"packet", "answers"} or replies["packet"] != packet(cases)["packet"]
            or type(replies["answers"]) is not dict
            or set(replies["answers"]) - {case.public.id for case in cases}):
        raise ValueError("Submission does not match the public packet")
    return [structured_grade(case, replies["answers"].get(case.public.id, "")).passed for case in cases]


def score_packet(cases, submissions_path, challenger=None):
    outcomes = _outcomes(cases, submissions_path)
    # No task IDs, keys, prompts, answer values, or case-level oracle feedback cross this boundary.
    result = {"evidence": "unverified_external_submission", "tasks": len(outcomes), "passed": sum(outcomes)}
    if challenger is not None:
        candidate = _outcomes(cases, challenger)
        result.update(challenger_passed=sum(candidate),
                      gains=sum(not left and right for left, right in zip(outcomes, candidate)),
                      regressions=sum(left and not right for left, right in zip(outcomes, candidate)))
    return result
