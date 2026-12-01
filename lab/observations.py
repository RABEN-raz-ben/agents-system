"""Evidence-driven triage of text-free operational observations from one project."""

from collections import Counter, defaultdict

from memory.task_observations import PROVENANCE, SIGNALS, collect_outcomes, validate_observations


# Each hypothesis has an observable premise, a bounded way to discriminate between possible
# explanations, and a counterexample. Triage alone cannot select a patch or authorize any action.
_TRIAGE = {
    "invalid_plan": (
        "The host rejected the saved or proposed plan.",
        "The plan shape or ordering may violate the current planner contract.",
        "Use a public request with the same ordering constraint. Compare the emitted plan with the host validator.",
        "A valid new plan directs investigation to persisted-plan compatibility."),
    "frozen_tests_failed": (
        "A returned repository verification receipt reported failing frozen tests.",
        "The candidate or its unchanged checking environment may violate a tested contract.",
        "Re-run the frozen checks twice against the exact approved source, dependencies and image; compare with the base.",
        "A failure on both revisions weakens a candidate-specific explanation."),
    "check_inventory_mismatch": (
        "The broker refused the reported test inventory.",
        "Discovery or the runner may have omitted or duplicated a previously registered case.",
        "Compare the immutable expected manifest with discovery in an isolated, approved replica.",
        "Equal inventories redirect the investigation to receipt parsing."),
    "tool_call_rejected": (
        "A typed tool receipt rejected the call or its arguments.",
        "The selected operation or generated arguments may not match the registered schema.",
        "Run a minimal public request and check its argument types against the pinned schema. Keep deny-path controls.",
        "A well-typed call that still fails points to dispatch or provider handling."),
    "tool_unavailable": (
        "The tool registry reported an unavailable operation.",
        "The expected tool may be missing from the reviewed runtime.",
        "Compare the reviewed registration and a harmless readiness probe against the same profile.",
        "An available registered tool shifts investigation to the requesting scope."),
    "index_timeout": (
        "The project index exceeded its recorded deadline.",
        "Repository size, a busy broker or storage latency may have exceeded the scan budget.",
        "Measure two index passes on a fixed synthetic repository; compare cold and unchanged-file timings.",
        "Fast repeat scans on the same bounded input suggest a transient runtime condition."),
    "lexical_fallback": (
        "A retrieval event used lexical fallback.",
        "A configured embedding provider may have been busy, unavailable or slow.",
        "With an already authorized installed model, compare cold and warm retrieval and provider readiness.",
        "A fallback with correct ranks is an availability signal and supplies no evidence of poorer recall."),
    "model_unavailable": (
        "The requested model route was unavailable.",
        "The named runtime or its installed inventory may not satisfy route requirements.",
        "Check the approved local inventory and readiness without sending task content or downloading weights.",
        "An available matching artifact shifts investigation to route constraints or transient transport."),
    "model_error": (
        "The selected model operation ended with a runtime error.",
        "Provider behavior or response decoding may not match the route contract.",
        "Validate a public synthetic response against the same provider adapter before an authorized live rerun.",
        "A valid synthetic response cannot establish live provider availability or output quality."),
    "interrupted": (
        "The durable run was interrupted.",
        "The worker may have stopped after accepting a step and before recording completion.",
        "Use disposable state to stop a worker at the checkpoint boundary. Inspect resumability and duplicate receipts.",
        "An intentional operator interruption is not evidence of a platform defect."),
    "uncertain": (
        "The scheduler recorded an uncertain outcome.",
        "A dispatch may have outlived the worker that was waiting for its acknowledgement.",
        "Inspect durable receipts and exercise the interruption boundary on a local transport fixture.",
        "A later acknowledgement can settle the outcome; automatic replay of an uncertain write is unsafe."),
    "attempt_limit": (
        "The run used its configured attempt allowance.",
        "The same unresolved step may be consuming attempts without introducing new evidence.",
        "Inspect bounded attempt counters and test a synthetic failure against the existing retry ceiling.",
        "Independent failures at separate steps weaken the repeated-step explanation."),
    "deadline": (
        "The run reached its execution deadline.",
        "One or more stages may exceed the approved wall-clock allowance.",
        "Measure isolated stage durations with the same deadline and a public representative input.",
        "A healthy rerun leaves transient scheduling delay plausible."),
    "budget_exhausted": (
        "The run exhausted its configured resource budget.",
        "The selected workflow may reserve more tokens, attempts or time than the approved allowance.",
        "Compare measured reservations and completed steps on the same representative workload and limits.",
        "A deliberately low operator budget is an expected refusal."),
    "sandbox_unavailable": (
        "The required execution sandbox was unavailable.",
        "The host may lack the immutable image or required isolation controls.",
        "Inspect image identity and the existing non-mutating runtime capability preflight.",
        "A ready sandbox redirects the investigation to transient startup or service availability."),
    "checks_failed": (
        "The run ended with a failed verification gate.",
        "A candidate or execution prerequisite may have failed a required check.",
        "Compare the gate's structured receipts with a known-good base under the same isolation and limits.",
        "A missing or unavailable check cannot establish that the candidate contains a software error."),
}


def analyze_observations(packet):
    """Return bounded, project-anonymous evidence and triage. This function performs no replay."""
    rows = validate_observations(packet)["rows"]
    categories = tuple(dict.fromkeys(SIGNALS.values()))
    counts = dict.fromkeys(categories, 0)
    simulated = dict.fromkeys(categories, 0)
    incidents = defaultdict(list)
    bound_checks = defaultdict(list)
    unclassified = 0
    for row in rows:
        selected = simulated if row["provenance"] == "simulated" else counts
        classes = {SIGNALS[code] for code in row["signals"]}
        for category in classes:
            selected[category] += 1
        if not classes and row["status"] in {"failed", "interrupted", "uncertain", "expired"}:
            unclassified += 1
        if row["provenance"] == "simulated":
            continue
        for code in row["signals"]:
            incidents[code].append(row["ref"])
        if row["check"]:
            bound_checks[row["check"]].append(row["ref"])
    findings = []
    for code in sorted(incidents, key=lambda c: (-len(incidents[c]), c)):
        refs = incidents[code]
        observed, hypothesis, probe, counterexample = _TRIAGE[code]
        findings.append({"signal": code, "category": SIGNALS[code], "count": len(refs), "refs": refs[:8],
                         "observed": observed, "root_cause_status": "hypothesis", "hypothesis": hypothesis,
                         "next_check": probe, "counterevidence": counterexample})
    provenance = Counter(row["provenance"] for row in rows)
    return {
        "sampled": len(rows), "outcomes": dict(sorted(Counter(row["status"] for row in rows).items())),
        "sources": dict(sorted(Counter(row["source"] for row in rows).items())),
        "provenance": {name: provenance[name] for name in sorted(PROVENANCE)},
        "categories": counts, "simulated_categories": simulated, "unclassified_terminal_failures": unclassified,
        "findings": findings,
        "reproducibility": {
            "replayed": 0,
            "repeated_check_bindings": [{"check": key, "observations": len(refs), "refs": refs[:8]}
                                        for key, refs in sorted(bound_checks.items()) if len(refs) > 1],
            "interpretation": "Repeated source and frozen-check bindings are recorded observations. "
                              "Independent replay still requires approved source and environment.",
        },
    }
