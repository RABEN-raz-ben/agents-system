"""Preregistered decisions and finite hypotheses for the adaptive research lane."""

from collections import Counter

from strategy_contract import DynamicStrategy

from .contracts import identity

VERSION = "relay-adaptive-learning-1"
REFERENCE_SEED = "relay-learning-reference-v1"
MAX_STUDIES = 24
POLICY_LIMIT = .01
RULE = {
    "version": VERSION,
    "alpha": POLICY_LIMIT / MAX_STUDIES,
    "repeated_comparisons": MAX_STUDIES,
    "confirmatory": ["development", "fresh"],
    "reference_seed": REFERENCE_SEED,
}
HOST_FIELDS = ("os", "arch", "cpu_cores", "ram_mib", "vram_mib")
COOLDOWN_SECONDS = 300
EXECUTION_REASONS = {"budget", "timeout", "model_error", "tool_error", "environment_blocked",
                     "capability_denied", "security_violation", "evaluator_unavailable", "evaluator_timeout"}


def scope(worker, model, *, repair_image=None):
    from .learning_protocol import CONTEXT_TOKENS, SECONDS, TOKENS
    from .learning_receipts import VERSIONS

    host = worker["hardware"]
    hardware = {key: host[key] for key in (*HOST_FIELDS, "device_digest") if key in host}
    return {
        "revision": worker["revision"],
        "model": model["name"],
        "model_digest": model["digest"],
        "profile": worker["hardware"]["learning"]["profile"],
        "hardware": hardware,
        "limits": {"tokens": TOKENS, "seconds": SECONDS, "context_tokens": CONTEXT_TOKENS, "attempts": 2},
        "repair_image": repair_image,
        "research_version": VERSION,
        "versions": dict(VERSIONS),
    }


def preregistration(plan, baseline, candidate):
    return identity({"plan": {key: value for key, value in plan.items() if key not in ("workers", "preregistration")},
                     "baseline": baseline, "candidate": candidate})


def choose_hypothesis(baseline, history, observations, *, has_repair):
    """Rank bounded interventions using observed baseline outcomes from this scope."""
    from .learning_protocol import variant

    by_reason = Counter(item["reason"] for item in observations if not item["passed"])
    unavailable = sum(count for reason, count in by_reason.items() if reason in EXECUTION_REASONS)
    quality = sum(count for reason, count in by_reason.items()
                  if reason not in EXECUTION_REASONS and reason != "unknown")
    if unavailable >= 3 and unavailable * 2 >= len(observations):
        return None, "resolve_execution_conditions"
    efficiency = (
        ("model_routing", "Test one direct model call to measure routing overhead.", variant("model")),
        ("dynamic_agents", "Test one agent to measure the effect of bounded orchestration.",
         variant("single_agent")),
    )
    review = ()
    if baseline["mode"] == "dynamic":
        settings = baseline["settings"]
        if not settings["independent_review"]:
            knob, value = "independent_review", True
            rationale = "Test an independent review to check for missed requirements."
        else:
            knob, value = "max_parallel", 1 if settings["max_parallel"] > 1 else 2
            rationale = "Vary the execution parallelism ceiling and measure deadline and quality effects."
        review = (("reasoning_planning", rationale,
                   variant("dynamic", DynamicStrategy.from_data({**settings, knob: value}))),)
    fixed = (
        ("strategy", "Test the fixed specialist route to check for missed requirements.", variant("specialist")),
        ("strategy", "Test the fixed direct route to measure routing overhead.", variant("direct")),
    )
    # The artifact diagnostic first exercises the same approved repair under a
    # routing variation. It remains outside the confirmatory cohort.
    ranked = (*fixed, *efficiency, *review) if has_repair else (
        (*review, *fixed, *efficiency) if quality >= 2 else (*efficiency, *review, *fixed))
    for area, rationale, candidate in ranked:
        if candidate == baseline or any(old["baseline"] == baseline and old["candidate"] == candidate
                                        for old in history):
            continue
        return (area, rationale, candidate), None
    return None, "strategy_catalog_exhausted"
