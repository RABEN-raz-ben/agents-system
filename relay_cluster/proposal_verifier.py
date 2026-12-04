"""Trusted case construction and independent controls for document-history proposals."""

import random

from lab.dynamic.cohort import canonical, digest, normalize_seed
from lab.dynamic.contract import Case, LANGUAGES, PublicTask
from lab.dynamic.grading import structured_grade
from lab.dynamic.reasoning import FAMILIES

from .contracts import bounded
from .db import ClusterError
from .proposal_contract import VERSION, descriptor

_HISTORY = next(family for family in FAMILIES if family.number == 2)


def _build(spec, seed, slot, language):
    template_key = digest(["proposal", VERSION, spec["difficulty"], normalize_seed(seed), slot, language])
    key = digest([template_key, spec["variation"]])
    rng = random.Random(template_key)
    draft = _HISTORY.build(rng, spec["difficulty"], language)
    records = list(draft.inputs["records"])
    day = draft.inputs["cutoff_day"] + 1
    field = rng.choice(sorted(draft.expected["values"]))
    delta = {"id": "revision-" + template_key[:8], "day": day, "region": "target",
             "status": "approved" if spec["variation"] == "partial_correction" else "draft",
             "fields": {field: rng.randint(501, 900)}}
    # Move existing future records forward to preserve the original cutoff.
    records = [dict(r, day=r["day"] + 1) if r["day"] >= day else r for r in records]
    records.append(delta)
    rng.shuffle(records)
    inputs = {"records": records, "cutoff_day": day}
    public = PublicTask("p02-" + key[:20], draft.prompt, inputs, language, "structured")
    expected = {key: dict(value) for key, value in draft.expected.items()}
    if delta["status"] == "approved":
        expected["values"].update(delta["fields"])
        expected["evidence"][field] = delta["id"]
    return Case(public, _HISTORY, spec["difficulty"], expected, draft.rubric), delta


def build_case(spec, seed, slot, language):
    spec = descriptor(spec)
    bounded(slot, 0, 300)
    if spec["family"] != 2 or language not in LANGUAGES:
        raise ClusterError("invalid_input")
    case, _ = _build(spec, seed, slot, language)
    return case


def _resolve(inputs):
    """Select the latest admissible record for each field using public data alone."""
    eligible = [r for r in inputs["records"] if r["region"] == "target" and r["status"] == "approved"
                and r["day"] <= inputs["cutoff_day"]]
    fields = {field for record in eligible for field in record["fields"]}
    winners = {f: max((r for r in eligible if f in r["fields"]), key=lambda r: r["day"]) for f in fields}
    return {"values": {f: row["fields"][f] for f, row in winners.items()},
            "evidence": {f: row["id"] for f, row in winners.items()}}


def validate_descriptor(spec):
    spec = descriptor(spec)
    if spec["family"] != 2:
        return {"version": VERSION, "verifier": None, "checks": {}}
    checks = dict.fromkeys(("known_good", "broken", "semantic", "cosmetic"), True)
    for slot, language in enumerate(LANGUAGES):
        case, added = _build(spec, "proposal-validation", slot, language)
        inputs = case.public.inputs
        answer = _resolve(inputs)
        checks["known_good"] &= structured_grade(case, canonical(answer)).passed
        broken = {**answer, "evidence": {}}
        checks["broken"] &= not structured_grade(case, canonical(broken)).passed
        cosmetic = {**inputs, "records": inputs["records"][::-1]}
        checks["cosmetic"] &= structured_grade(case, canonical(_resolve(cosmetic))).passed
        # Flip admission of just the injected record. The old solution must fail
        # on the changed task, and the alternate template must declare the new oracle.
        other = {**spec, "variation": "ignored_draft" if added["status"] == "approved" else "partial_correction"}
        status = "draft" if added["status"] == "approved" else "approved"
        semantic = {**inputs, "records": [dict(r, status=status) if r["id"] == added["id"] else r for r in inputs["records"]]}
        mutated = _resolve(semantic)
        checks["semantic"] &= not structured_grade(case, canonical(mutated)).passed
        alternate, _ = _build(other, "proposal-validation", slot, language)
        checks["semantic"] &= alternate.public.inputs == semantic and structured_grade(alternate, canonical(mutated)).passed
    return {"version": VERSION, "verifier": "document_history_v1", "checks": checks}
