"""Coordinator-only adaptive selection and replay of exploratory synthetic cases."""

from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import PurePosixPath

from lab.dynamic.cohort import digest, families, family_priority, generate_case, normalize_seed
from lab.dynamic.contract import DIFFICULTIES, LANGUAGES

DIAGNOSTIC_VERSION = "relay-diagnostic-v1"
MAX_SLOTS = 30
MIN_EVIDENCE = 3
WINDOW = 6


def _history(observations, pool):
    """The scheduler supplies compatible, answered baseline scores, oldest first."""
    strata = defaultdict(list)
    by_family = defaultdict(list)
    evidence_ids = set()
    case_ids = set()
    for row in observations:
        if row["family"] not in pool:
            continue
        evidence_id = row["id"]
        case_id = row.get("case_id", evidence_id)
        if (not isinstance(evidence_id, str) or not evidence_id or len(evidence_id) > 192
                or not isinstance(case_id, str) or not case_id or len(case_id) > 192
                or type(row["passed"]) is not bool or row["language"] not in LANGUAGES
                or row["difficulty"] not in DIFFICULTIES):
            raise ValueError("Invalid diagnostic observation")
        if evidence_id in evidence_ids or case_id in case_ids:
            continue
        evidence_ids.add(evidence_id)
        case_ids.add(case_id)
        strata[row["family"], row["language"]].append(row)
        by_family[row["family"]].append(row)
    return strata, by_family


def _calibration(rows):
    if not rows:
        return "medium", "cold_start", []
    level = rows[-1]["difficulty"]
    recent = []
    for row in reversed(rows[-WINDOW:]):
        if row["difficulty"] != level:
            break
        recent.append(row)
    ids = [row["id"] for row in reversed(recent)]
    if len(recent) < MIN_EVIDENCE:
        return level, "insufficient_evidence", ids
    passed = sum(row["passed"] for row in recent)
    index = DIFFICULTIES.index(level)
    if 5 * passed >= 4 * len(recent):
        if index == len(DIFFICULTIES) - 1:
            return level, "at_ceiling", ids
        return DIFFICULTIES[index + 1], "increase", ids
    if 4 * passed <= len(recent):
        if index == 0:
            return level, "at_floor", ids
        return DIFFICULTIES[index - 1], "decrease", ids
    return level, "hold", ids


def _materialize(slot, index):
    if "proposal" in slot:
        from .proposal_verifier import build_case

        return build_case(slot["proposal"]["descriptor"], slot["seed"], index, slot["language"])
    return generate_case(slot["family"], slot["seed"], index, slot["difficulty"], slot["language"])


def _occupy(case, ids, inputs):
    fingerprint = digest(case.public.inputs)
    if case.public.id in ids or fingerprint in inputs:
        return False
    ids.add(case.public.id)
    inputs.add(fingerprint)
    return True


def diagnostic_manifest(seed, count, *, family_ids, observations=(), changed_paths=(),
                        approved=(), reserved_cases=(), required_family=None):
    """Freeze an exploratory cohort. Reserve cases from all other stages when already available.

    One slot can exercise an approved proposal and one can require a registered practical
    family. Other slots alternate exploration and targeting. Only the Coordinator stores
    this manifest. The worker receives the resulting case's public fields.
    """
    if seed is None:
        raise ValueError("A diagnostic seed is required")
    normalize_seed(seed)
    catalog = {family.number: family for family in families()}
    pool = tuple(sorted(family_ids))
    if (type(count) is not int or not 1 <= count <= MAX_SLOTS or not pool
            or any(type(f) is not int or f not in catalog for f in pool) or len(set(pool)) != len(pool)
            or required_family is not None and required_family not in pool):
        raise ValueError("Invalid diagnostic cohort selection")
    paths = tuple(sorted({str(PurePosixPath(path)) for path in changed_paths}))
    strata, history = _history(observations, pool)
    misses = {f: [row["id"] for row in history[f][-WINDOW:] if not row["passed"]][-3:] for f in pool}
    failures = {f: len(ids) for f, ids in misses.items()}
    priorities = {f: family_priority(catalog[f], paths, failures) for f in pool}

    ids, inputs = set(), set()
    for case in reserved_cases:
        if not _occupy(case, ids, inputs):
            raise ValueError("Duplicate reserved case ID or public inputs")
    proposals = [p for p in approved if p["descriptor"]["family"] in pool]
    proposal = min(proposals, key=lambda p: digest([seed, p["id"]]), default=None)
    family_use, language_use, category_use, stratum_use = Counter(), Counter(), Counter(), Counter()
    slots = []
    adaptive_index = 0
    for index in range(count):
        def tie(*key):
            return digest([DIAGNOSTIC_VERSION, seed, index, *key])

        use_proposal = proposal is not None and index == int(required_family is not None)
        if index == 0 and required_family is not None:
            family, reason = required_family, "required_family"
        elif use_proposal:
            family, reason = proposal["descriptor"]["family"], "approved_proposal"
        else:
            # Spread each cohort over families. A dedicated exploration slot always
            # prefers an unmeasured family, even when a changed path has many misses.
            reason = "explore" if adaptive_index % 2 == 0 else "targeted"
            adaptive_index += 1

            def rank(f):
                focus = len(history[f]) if reason == "explore" else -priorities[f]
                return family_use[f], focus, category_use[catalog[f].category], len(history[f]), tie(f)

            family = min(pool, key=rank)

        def language_rank(language):
            rows = strata[family, language]
            failures_here = sum(not row["passed"] for row in rows[-WINDOW:])
            focus = -failures_here if reason == "targeted" else len(rows)
            return stratum_use[family, language], focus, language_use[language], len(rows), tie(family, language)

        language = min(LANGUAGES, key=language_rank)
        difficulty, adjustment, evidence = _calibration(strata[family, language])
        slot = {"family": family, "language": language, "difficulty": difficulty,
                "selection_reason": reason, "adjustment_reason": adjustment, "evidence_ids": evidence,
                "family_observations": len(history[family]), "priority": priorities[family],
                "priority_evidence_ids": misses[family], "category": catalog[family].category}
        if use_proposal:
            frozen = {"id": proposal["id"], "descriptor": deepcopy(proposal["descriptor"])}
            slot.update(proposal=frozen, difficulty=proposal["descriptor"]["difficulty"],
                        adjustment_reason="approved_difficulty")
        for attempt in range(16):
            slot["seed"] = digest([DIAGNOSTIC_VERSION, seed, index, attempt])
            case = _materialize(slot, index)
            if _occupy(case, ids, inputs):
                slot.update(case_id=case.public.id, input_digest=digest(case.public.inputs))
                break
        else:
            raise ValueError("Diagnostic slot exhausted unique valid cases")
        slots.append(slot)
        family_use[family] += 1
        language_use[language] += 1
        category_use[catalog[family].category] += 1
        stratum_use[family, language] += 1

    manifest = {"version": DIAGNOSTIC_VERSION, "seed": seed, "slots": slots,
                "changed_paths_digest": digest(paths)}
    return {**manifest, "digest": digest(manifest)}


def diagnostic_cases(manifest):
    """Replay frozen slots without consulting observations, current approvals or policy."""
    if (manifest.get("version") != DIAGNOSTIC_VERSION or not 1 <= len(manifest["slots"]) <= MAX_SLOTS
            or manifest.get("digest") != digest({k: v for k, v in manifest.items() if k != "digest"})):
        raise ValueError("Invalid diagnostic manifest")
    cases = []
    ids, inputs = set(), set()
    for index, slot in enumerate(manifest["slots"]):
        case = _materialize(slot, index)
        if (case.public.id != slot["case_id"] or digest(case.public.inputs) != slot["input_digest"]
                or case.family.number != slot["family"] or case.difficulty != slot["difficulty"]
                or not _occupy(case, ids, inputs)):
            raise ValueError("Diagnostic case replay mismatch")
        cases.append(case)
    return tuple(cases)
