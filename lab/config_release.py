"""Owner-reviewed declarative release rehearsal confined to one private lab stage."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import hmac
import json
import os
import re
import secrets
import stat
import time

from orchestration.improvement_policy import DEFAULT_CONFIG, config_digest, validate_config

from .config_experiments import evaluate_config
from .general import verified_config_candidate
from .release import _VERSION
from .state import encoded, identity

_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_STATE = "state.json"
_STAGE = "configuration-stage"
_ARCHIVE = "incumbent.json"
_LIMIT = 128_000
_DIGEST = re.compile(r"[0-9a-f]{64}")
_INITIAL = "incumbent"


def _target(ledger, run_id, candidate_id, version):
    if not isinstance(version, str) or len(version) > 64 or not _VERSION.fullmatch(version):
        raise ValueError("Choose an explicit semantic release version")
    packet = verified_config_candidate(ledger, run_id, candidate_id)
    baseline = validate_config(packet["baseline"])
    candidate = validate_config(packet["candidate"])
    evaluation = evaluate_config(packet["family"], candidate, incumbent=baseline, frozen_manifest=packet["manifest"])
    independently_bound = identity({k: v for k, v in evaluation.items() if k != "evidence_sha256"})
    if (evaluation.get("passed") is not True or identity(packet["evaluation"]) != identity(evaluation)
            or evaluation["evidence_sha256"] != independently_bound or config_digest(candidate) != candidate_id
            or evaluation["candidate_sha256"] != candidate_id or evaluation["baseline_sha256"] != config_digest(baseline)
            or evaluation["dataset_sha256"] != sha256(packet["manifest"]).hexdigest()
            or evaluation["baseline_sha256"] == candidate_id):
        raise PermissionError("The exact candidate must independently pass its frozen comparison")
    release = {"run_id": run_id, "candidate_id": candidate_id, "version": version, "family": packet["family"],
               "baseline_sha256": evaluation["baseline_sha256"], "dataset_sha256": evaluation["dataset_sha256"],
               "preregistration_sha256": evaluation["preregistration_sha256"], "evidence_sha256": independently_bound}
    return release, candidate


@contextmanager
def _locked(ledger):
    if ledger.db is None or ledger.lock is None:
        raise ValueError("Open the private lab ledger before accessing its configuration stage")
    parent = os.open(ledger.home, _DIR)
    try:
        try:
            os.mkdir(_STAGE, mode=0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            pass
        directory = os.open(_STAGE, _DIR, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PermissionError("The configuration stage must be owner-only")
        fcntl.flock(directory, fcntl.LOCK_EX)
        if set(os.listdir(directory)) - {_STATE, _ARCHIVE, ".next"}:
            raise PermissionError("Unexpected files in the private lab configuration stage")
        yield directory
    finally:
        os.close(directory)


def _private_file(directory, name):
    descriptor = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT):
            raise PermissionError("Unsafe private configuration stage file")
        data = stream.read(_LIMIT + 1)
        if len(data) != info.st_size:
            raise ValueError("Configuration stage changed while reading")
        return data


def _save(directory, value, name=_STATE):
    data = encoded(value).encode()
    if len(data) > _LIMIT:
        raise ValueError("Staging journal capacity reached")
    # Clean up a private, unpublished write if the previous owner process stopped before rename.
    try:
        _private_file(directory, ".next")
    except FileNotFoundError:
        pass
    else:
        os.unlink(".next", dir_fd=directory)
    fd = os.open(".next", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(".next", name, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


def _load(directory):
    try:
        raw = _private_file(directory, _STATE)
    except FileNotFoundError:
        raw = None
    try:
        archive = _private_file(directory, _ARCHIVE)
        baseline = validate_config(json.loads(archive))
        if encoded(baseline).encode() != archive:
            raise ValueError("The staged incumbent archive is not canonical")
    except FileNotFoundError:
        if raw is not None:
            raise ValueError("The archived staging incumbent is missing") from None
        baseline = validate_config(DEFAULT_CONFIG)
        _save(directory, baseline, _ARCHIVE)
    if raw is None:
        if config_digest(baseline) != config_digest(DEFAULT_CONFIG):
            raise ValueError("An uninitialized configuration stage needs its exact registered incumbent")
        state = {"format": 1, "stage_id": secrets.token_hex(16), "generation": 0, "version": _INITIAL,
                 "config": baseline, "config_sha256": config_digest(baseline),
                 "release": None, "versions": {}, "pending": {}, "history": []}
        _save(directory, state)
        return state, baseline
    state = json.loads(raw)
    if (type(state) is not dict or set(state) != {"format", "stage_id", "generation", "version", "config",
            "config_sha256", "release", "versions", "pending", "history"} or encoded(state).encode() != raw
            or type(state["format"]) is not int or state["format"] != 1
            or type(state["generation"]) is not int or state["generation"] < 0
            or not isinstance(state["stage_id"], str) or not re.fullmatch("[0-9a-f]{32}", state["stage_id"])
            or config_digest(validate_config(state["config"])) != state["config_sha256"]
            or type(state["versions"]) is not dict or len(state["versions"]) > 64
            or type(state["pending"]) is not dict or len(state["pending"]) > 32
            or type(state["history"]) is not list or len(state["history"]) > 32):
        raise ValueError("Invalid configuration stage journal")
    release = state["release"]
    if state["generation"] and (not state["history"] or not isinstance(state["history"][-1], dict)
            or state["history"][-1].get("applied_generation") != state["generation"]
            or state["history"][-1].get("after_sha256") != state["config_sha256"]
            or state["history"][-1].get("stage_id") != state["stage_id"]):
        raise ValueError("Active content differs from the installed staging receipt")
    if release is None:
        if state["version"] != _INITIAL or state["config_sha256"] != config_digest(baseline):
            raise ValueError("Staging incumbent content changed")
    elif (type(release) is not dict or not state["history"] or state["history"][-1].get("operation") != "stage"
          or any(state["history"][-1].get(k) != v for k, v in release.items())
          or release.get("baseline_sha256") != config_digest(baseline) or release.get("candidate_id") != state["config_sha256"]
          or release.get("version") != state["version"] or state["versions"].get(state["version"]) != state["config_sha256"]):
        raise ValueError("Staged candidate content changed")
    return state, baseline


def config_stage_status(ledger):
    """Read the actual staged configuration; materialize the lab-only incumbent on first access."""
    with _locked(ledger) as directory:
        state, _ = _load(directory)
    return {key: state[key] for key in ("stage_id", "generation", "version", "config", "config_sha256", "release")}


def _transition(ledger, state, baseline, run_id, candidate_id, version, rollback):
    if type(rollback) is not bool:
        raise ValueError("Specify the configuration review operation")
    if rollback:
        # Only the exact installed receipt and independently archived former content
        # can authorize this direction. A later grader change cannot strand a lab stage.
        release = state["release"]
        if (not release or (run_id, candidate_id, version) !=
                (release["run_id"], release["candidate_id"], release["version"])):
            raise PermissionError("Rollback requires the exact active staging release")
        config, version = baseline, _INITIAL
    else:
        release, config = _target(ledger, run_id, candidate_id, version)
        if state["release"] is not None or state["config_sha256"] != release["baseline_sha256"]:
            raise PermissionError("Staging requires the exact independently measured incumbent")
        bound = state["versions"].get(release["version"])
        if bound is not None and bound != release["candidate_id"]:
            raise PermissionError("The release version already identifies different configuration content")
        if bound is None and len(state["versions"]) >= 64:
            raise ValueError("Staging version capacity reached")
    plan = {**release, "stage_id": state["stage_id"], "generation": state["generation"],
            "operation": "rollback" if rollback else "stage", "from_version": state["version"], "to_version": version,
            "before_sha256": state["config_sha256"], "after_sha256": config_digest(config)}
    return plan, release, config


def review_config_release(ledger, run_id, candidate_id, *, version, rollback=False):
    with _locked(ledger) as directory:
        state, baseline = _load(directory)
        plan, _, _ = _transition(ledger, state, baseline, run_id, candidate_id, version, rollback)
        issued = int(time.time())
        pending = {key: entry for key, entry in state["pending"].items() if entry["issued"] <= issued < entry["expires"]}
        if len(pending) >= 32:
            raise ValueError("Outstanding configuration review limit reached")
        token, expires = secrets.token_hex(32), issued + 900
        pending[sha256(token.encode()).hexdigest()] = {"issued": issued, "expires": expires, "plan": identity(plan)}
        state["pending"] = pending
        _save(directory, state)
    return {**plan, "expires_at": expires, "approval": token}


def apply_config_release(ledger, run_id, candidate_id, *, version, approval, rollback=False):
    if not isinstance(approval, str) or not _DIGEST.fullmatch(approval):
        raise PermissionError("Supply an unexpired exact configuration review approval")
    with _locked(ledger) as directory:
        state, baseline = _load(directory)
        plan, release, config = _transition(ledger, state, baseline, run_id, candidate_id, version, rollback)
        entry = state["pending"].get(sha256(approval.encode()).hexdigest())
        if (not entry or not entry["issued"] <= time.time() < entry["expires"]
                or not hmac.compare_digest(entry["plan"], identity(plan))):
            raise PermissionError("The exact current configuration transition requires a fresh review")
        # One durable rename commits the actual new content, the receipt, and consumption of every stale grant.
        receipt = {**plan, "applied_generation": state["generation"] + 1}
        state["versions"][release["version"]] = release["candidate_id"]
        state.update(config=config, config_sha256=plan["after_sha256"], generation=receipt["applied_generation"],
                     version=plan["to_version"], release=None if rollback else release, pending={},
                     history=[*state["history"][-31:], receipt])
        _save(directory, state)
    return receipt
