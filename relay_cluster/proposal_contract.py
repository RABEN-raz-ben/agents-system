"""Data-only proposal vocabulary shared by the isolated proposer and Coordinator."""

from lab.dynamic.cohort import digest
from lab.dynamic.contract import DIFFICULTIES

from .contracts import bounded, json_object, matching
from .db import ClusterError

VERSION = 1
TOKENS = 1024
SECONDS = 20
CONTEXT = 8192
VARIATIONS = ("partial_correction", "ignored_draft")
PROMPT = (
    "Propose a synthetic task for gap_family. Set difficulty to easy, medium or hard. "
    "Use family 2 with variation partial_correction or ignored_draft, or family \"new\" with a lowercase "
    "underscore variation name. New families may add composition with families (two distinct IDs 1-30) "
    "and operation (compare, reconcile or prioritize)."
)


def descriptor(value):
    json_object(value, 512)
    required = {"family", "variation", "difficulty"}
    allowed = required | {"composition"} if value.get("family") == "new" else required
    if not required <= value.keys() <= allowed or value["difficulty"] not in DIFFICULTIES:
        raise ClusterError("invalid_input")
    if value["family"] == "new":
        matching(value["variation"], r"[a-z][a-z_]{1,39}")
        if "composition" in value:
            composition = value["composition"]
            if (type(composition) is not dict or composition.keys() != {"families", "operation"}
                    or composition["operation"] not in ("compare", "reconcile", "prioritize")
                    or type(composition["families"]) is not list or len(composition["families"]) != 2):
                raise ClusterError("invalid_input")
            a, b = (bounded(family, 1, 30) for family in composition["families"])
            if a == b:
                raise ClusterError("invalid_input")
    elif type(value["family"]) is not int or value["family"] != 2 or value["variation"] not in VARIATIONS:
        raise ClusterError("invalid_input")
    return dict(value)


def advice_payload(experiment_id, family):
    matching(experiment_id, r"[a-f0-9]{32}")
    bounded(family, 1, 30)
    cases = [{"id": "case-proposal", "prompt": PROMPT, "inputs": {"gap_family": family},
              "language": "en", "lane": "structured"}]
    return {"purpose": "case_proposal", "protocol": 1, "experiment_id": experiment_id,
            "cohort_digest": digest(cases), "cases": cases,
            "strategy": {"version": 1, "mode": "model", "settings": None}}


def solver_envelope(payload):
    """Worker admits only the fixed single-call descriptor request with one aggregate label."""
    try:
        expected = advice_payload(payload["experiment_id"], payload["cases"][0]["inputs"]["gap_family"])
    except (IndexError, TypeError, KeyError):
        raise ClusterError("invalid_input") from None
    if json_object(payload) != json_object(expected):
        raise ClusterError("invalid_input")
    return {key: value for key, value in expected.items() if key != "purpose"}
