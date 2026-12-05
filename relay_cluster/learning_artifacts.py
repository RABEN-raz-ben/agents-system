"""Coordinator-owned admission and observation of the synthetic quote repair."""

from contextlib import contextmanager
from functools import lru_cache
import os
import re
from threading import BoundedSemaphore
from time import monotonic

from lab.dynamic.cohort import digest
from lab.dynamic.contract import AdapterUnavailable
from lab.dynamic.grading import Grade, checks_grade

from .db import ClusterError


MAX_ANSWER_BYTES = 4_000
GRADE_SECONDS = 12
FINISH_RESERVE_SECONDS = 20
_IMAGE = re.compile(r"sha256:[a-f0-9]{64}")
_SLOT = BoundedSemaphore(1)


def is_public_repair(public):
    """A Worker may receive bounded source text for a single synthetic module."""
    if (type(public) is not dict or public.get("lane") != "artifact"
            or not isinstance(public.get("id"), str) or not re.fullmatch(r"d12-[a-f0-9]{20}", public["id"])):
        return False
    inputs = public.get("inputs")
    if (type(inputs) is not dict or set(inputs) != {"editable_files", "starter_files", "browser_contract",
                                                     "browser_files", "runner", "example"}
            or inputs["runner"] != "command" or inputs["browser_files"] != {} or inputs["browser_contract"] is not None):
        return False
    paths = inputs["editable_files"]
    if (type(paths) is not list or len(paths) != 1 or type(paths[0]) is not str
            or not re.fullmatch(r"ship_[0-9]{4}/rules\.py", paths[0])):
        return False
    files = inputs["starter_files"]
    if (type(files) is not dict or set(files) != {"solution.py", paths[0]}
            or any(type(body) is not str or not 0 < len(body) <= 1024 for body in files.values())):
        return False
    example = inputs["example"]
    if type(example) is not dict or set(example) != {"orders"}:
        return False
    orders = example["orders"]
    schemas = ({"weight", "rate"}, {"start", "end"}, {"count", "cents"})
    return (type(orders) is list and len(orders) == 2
            and all(type(row) is dict and set(row) in schemas
                    and all(type(value) is int and 0 <= value <= 1440 for value in row.values()) for row in orders))


def repair_task(task):
    payload = task.get("payload", {})
    return (task.get("kind") == "learning" and type(payload) is dict and payload.get("protocol") == 2
            and type(payload.get("cases")) is list
            and any(type(case) is dict and case.get("lane") == "artifact" for case in payload["cases"]))


def _sandbox(image, socket):
    from execution.sandbox import ContainerSandbox

    return ContainerSandbox(image=image, engine="docker", profile="python", socket_path=socket)


@lru_cache(maxsize=4)
def _probe(image, socket, minute):
    try:
        from execution.sandbox import SandboxError
    except ImportError:
        # The serverless control plane intentionally omits the execution package.
        return None
    try:
        _sandbox(image, socket).check_available()
    except SandboxError:
        return None
    return image


def configured_image():
    image = os.getenv("RELAY_LEARNING_ARTIFACT_IMAGE", "")
    return image if _IMAGE.fullmatch(image) else None


def repair_image():
    """Return only a pinned, preinstalled image on a checked local engine."""
    image = configured_image()
    if image is None:
        return None
    return _probe(image, os.getenv("RELAY_LEARNING_ARTIFACT_SOCKET"), int(monotonic() // 60))


@contextmanager
def grading_window():
    """Admit at most one isolated repair evaluation per Coordinator process."""
    if not _SLOT.acquire(blocking=False):
        raise ClusterError("capacity")
    try:
        yield
    finally:
        _SLOT.release()


def grade_repair(case, answer, *, image):
    """Grade source against held-out runtime observations, return only bounded evidence."""
    if case.family.number != 12 or case.public.lane != "artifact":
        raise ValueError("Unsupported research artifact")
    image = image if isinstance(image, str) and _IMAGE.fullmatch(image) else None
    receipt = {"status": "invalid_submission", "source_sha256": None, "image": image,
               "checks_passed": 0, "checks_total": len(case.rubric)}
    try:
        from execution.sandbox import SandboxError
        from lab.dynamic.artifacts.verify import candidate_snapshot, verify_artifact
    except ImportError:
        return None, {**receipt, "status": "unavailable"}
    try:
        bounded = type(answer) is str and len(answer.encode()) <= MAX_ANSWER_BYTES
    except UnicodeError:
        bounded = False
    snapshot = candidate_snapshot(case.public.inputs, answer) if bounded else None
    if snapshot is None:
        return Grade(False, {}, "invalid_artifact_submission"), receipt
    submitted = {path: snapshot[path].decode() for path in case.public.inputs["editable_files"]}
    receipt["source_sha256"] = digest(submitted)
    if image is None or image != os.getenv("RELAY_LEARNING_ARTIFACT_IMAGE"):
        return None, {**receipt, "status": "unavailable"}
    try:
        with grading_window():
            sandbox = _sandbox(image, os.getenv("RELAY_LEARNING_ARTIFACT_SOCKET"))
            checks = verify_artifact(case, answer, sandbox, timeout=GRADE_SECONDS)
    except (AdapterUnavailable, SandboxError):
        return None, {**receipt, "status": "unavailable"}
    except TimeoutError:
        return None, {**receipt, "status": "timeout"}
    grade = checks_grade(case, checks)
    return grade, {**receipt, "status": "passed" if grade.passed else "failed", "checks_passed": sum(checks.values())}
