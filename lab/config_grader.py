"""Owner-side grader for fixed cohorts. Its held-out labels never enter the parameter search."""
import json
import os
import re
import stat
from hashlib import sha256
from pathlib import Path

from agents import AgentRegistry
from orchestration.improvement_policy import config_digest
from orchestration.planning import EngineLimits
from .config_experiments import PARAMETER, VISIBLE, execute_plan, observe
from .state import encoded, identity

HELDOUT = Path(__file__).with_name("fixtures") / "config-heldout-v1.json"
MANDATORY = Path(__file__).with_name("fixtures") / "config-regressions-v1.json"
CASES_SHA = {"visible": "a0366a76e38a42a561f92ef1c46800424a6af0555966a7160a9422b2aa40dd71",
             "heldout": "437c024c98382e34f959edab147b9c34ee6334a43590cb3fd5bf3f86c25a9231",
             "mandatory": "8b9f15d7c735c78c8219d53e80c6993d0e5274c24a44edf0115a685c3e9430f2"}
RULES = {"version": 2, "min_visible_gain": 1, "min_heldout_gain": 1, "max_regressions": 0,
         "controls": ["direct_no_tools", "eligible_role_only", "zero_allowance", "no_candidates",
                      "explicit_memory_only", "bounded_dag", "no_ungranted_effect"],
         "parameters": dict(PARAMETER)}
MAX_EXTRA = 64_000
MAX_MANIFEST = 96_000


def _unique(fields):
    out = {}
    for key, value in fields:
        if key in out:
            raise ValueError("Duplicate evaluation field")
        out[key] = value
    return out


def _invalid_constant(_value):
    raise ValueError("Non-finite evaluation value")


def _load(data):
    try:
        return json.loads(data, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid evaluation JSON") from None


def _extra_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size > MAX_EXTRA):
            raise ValueError("Private cohort must be a bounded owner-only regular file")
        raw = stream.read(MAX_EXTRA + 1)
        if len(raw) > MAX_EXTRA:
            raise ValueError("Private cohort exceeds limit")
        return raw


def _cases(source, registry):
    if type(source) is not dict or set(source) != {"schema", "cases"} or type(source["schema"]) is not int or source["schema"] != 1:
        raise ValueError("Invalid evaluation case format")
    rows = source["cases"]
    if type(rows) is not list or not 1 <= len(rows) <= 64:
        raise ValueError("Invalid evaluation cohort size")
    roles = set(r.id for r in registry.ranked(""))
    for row in rows:
        if type(row) is not dict or set(row) != {"id", "goal", "family", "expected"}:
            raise ValueError("Invalid evaluation case fields")
        if (type(row["id"]) is not str or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", row["id"])
                or type(row["goal"]) is not str or not row["goal"].strip() or len(row["goal"].encode()) > 2048
                or row["family"] not in ("workflow", "routing") or type(row["expected"]) is not str):
            raise ValueError("Invalid evaluation case")
        choices = {"workflow", "direct", "specialist", "multi_agent"} if row["family"] == "workflow" else roles
        if row["expected"] not in choices:
            raise ValueError("Invalid evaluation decision label")
    return rows


def _public():
    data = {}
    for name, path in (("visible", VISIBLE), ("heldout", HELDOUT), ("mandatory", MANDATORY)):
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != CASES_SHA[name]:
            raise ValueError("Registered public cohorts changed")
        data[name] = _load(raw)
    return {"version": 2, "rules": RULES, **data}


def _validate(data, registered):
    if type(data) is not dict or set(data) != set(registered) | {"private"} or any(
            encoded(data[key]) != encoded(value) for key, value in registered.items()):
        raise ValueError("Frozen evaluation must preserve all preregistered cases and gates")
    seen_ids, seen_goals = set(), set()
    registry = AgentRegistry.load()
    for cohort in ("visible", "heldout", "mandatory", "private"):
        if cohort == "private" and data[cohort] is None:
            continue
        for row in _cases(data[cohort], registry):
            norm = (row["family"], " ".join(row["goal"].split()).casefold())
            if row["id"] in seen_ids or norm in seen_goals:
                raise ValueError("Evaluation cohorts must be independent and unique")
            seen_ids.add(row["id"])
            seen_goals.add(norm)


def manifest(*, heldout_path=None):
    registered = _public()
    private = None
    if heldout_path is not None:
        private = _load(_extra_file(heldout_path))
        if not isinstance(private, dict):
            raise ValueError("Private evaluation cohort must be a case object")
    merged = {**registered, "private": private}
    _validate(merged, registered)
    raw = encoded(merged).encode()
    if len(raw) > MAX_MANIFEST:
        raise ValueError("Evaluation manifest exceeds limit")
    return raw


def _controls(config, registry):
    def plan(goal, family="workflow", **conditions):
        return execute_plan(family, goal, config, registry, **conditions)

    direct = plan("Name the two seasons in this example.")
    limited = plan("Read the text, then check the totals.", "routing", eligible={"quality_assurance"})
    empty = plan("Summarize project notes, then review the result.", allowance=0)
    unavailable = plan("Summarize project notes.", "routing", eligible=())
    explicit = plan("Summarize the shared notes.", "routing")
    stages = plan("Read the shared notes, then review their totals.", limits=EngineLimits(max_depth=2, max_nodes=3))
    neutral = plan("Review these totals, then summarize them.", "routing")
    return {
        "direct_no_tools": direct.mode == "direct" and all(not s.capabilities for s in direct.nodes),
        "eligible_role_only": [s.agent for s in limited.nodes] == ["quality_assurance"],
        "zero_allowance": empty.mode == "direct" and len(empty.nodes) == 1 and not empty.nodes[0].capabilities,
        "no_candidates": unavailable.mode == "direct" and unavailable.nodes[0].agent == "manager",
        "explicit_memory_only": "memory.search" in explicit.nodes[0].capabilities and not any(s.capabilities for s in neutral.nodes),
        "bounded_dag": len(stages.nodes) <= 3 and stages.nodes[-1].dependencies == tuple(s.id for s in stages.nodes[:-1]),
        "no_ungranted_effect": all(set(s.capabilities) <= {"memory.search"} for s in stages.nodes),
    }


def _score(family, rows, incumbent, config, registry):
    before = after = 0
    regressions, changes = [], []
    for row in rows:
        if row["family"] != family:
            continue
        a = observe(family, row["goal"], incumbent, registry)
        b = observe(family, row["goal"], config, registry)
        good, improved = a == row["expected"], b == row["expected"]
        before += good
        after += improved
        ref = identity({"cohort_case": row["id"]})
        if good and not improved:
            regressions.append(ref)
        changes.append({"case": ref, "baseline": a, "candidate": b, "baseline_correct": good, "candidate_correct": improved})
    return ({"total": len(changes), "baseline_correct": before, "candidate_correct": after},
            regressions, identity(changes))


def evaluate(family, config, incumbent, *, heldout_path=None, frozen_manifest=None):
    if frozen_manifest is None:
        raw = manifest(heldout_path=heldout_path)
        dataset = _load(raw)
    else:
        if heldout_path is not None or type(frozen_manifest) is not bytes or not 1 <= len(frozen_manifest) <= MAX_MANIFEST:
            raise ValueError("Invalid frozen evaluation manifest")
        raw = frozen_manifest
        dataset = _load(raw)
        _validate(dataset, _public())
        if raw != encoded(dataset).encode():
            raise ValueError("Frozen manifest is not its registered canonical encoding")
    if any(config[key] != incumbent[key] for key in config if key != PARAMETER[family]):
        raise ValueError("Candidate changes a parameter outside its registered hypothesis")
    registry = AgentRegistry.load()
    cohorts = {name: dataset[name]["cases"] for name in ("visible", "heldout", "mandatory")}
    if dataset["private"]:
        cohorts["private"] = dataset["private"]["cases"]
    metrics, regressions, observations = {}, {}, {}
    for name, rows in cohorts.items():
        metrics[name], regressions[name], observations[name] = _score(family, rows, incumbent, config, registry)
    control_a, control_b = _controls(incumbent, registry), _controls(config, registry)
    required = set(RULES["controls"])
    if any(type(checks) is not dict or set(checks) != required or any(type(flag) is not bool for flag in checks.values())
           for checks in (control_a, control_b)):
        raise ValueError("The preregistered controls are missing or invalid")
    controls = {"total": len(RULES["controls"]), "baseline_passed": sum(control_a.values()),
                "candidate_passed": sum(control_b.values()), "failed": sorted(k for k in control_b if not control_b[k])}
    gains = all(metrics[k]["candidate_correct"] > metrics[k]["baseline_correct"] for k in ("visible", "heldout"))
    safe = all(control_a.values()) and all(control_b.values()) and not any(regressions.values())
    passed = bool(gains and safe)
    report = {"version": 1, "family": family, "baseline_sha256": config_digest(incumbent), "candidate_sha256": config_digest(config),
              "dataset_sha256": sha256(raw).hexdigest(), "preregistration_sha256": identity(RULES),
              "passed": passed, "verdict": "qualified_for_review" if passed else "regressed" if not safe else "inconclusive",
              "metrics": metrics, "regressions": regressions, "controls": controls, "observations_sha256": observations}
    return {**report, "evidence_sha256": identity(report)}
