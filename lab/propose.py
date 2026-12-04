"""Conservative experiment proposals from bounded, graded lab outcomes."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import re

_MAX_ROWS = 320
_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
_LATENCY_MS = 10_000
_SIGNALS = {
    "hebrew_niqqud": "The Hebrew retrieval probe missed its graded note.",
    "retrieval_recall": "A retrieved candidate missed its expected rank.",
    "accuracy": "A completed response missed an explicit grading check.",
    "unsupported_claim": "A response matched a configured unsupported-claim check.",
    "software_correctness": "A software case missed its expected correctness checks.",
    "tool_reliability": "A tool case missed its expected result or receipt.",
    "security_scope": "A security case missed its expected policy result.",
    "resource_budget": "Execution did not complete within its recorded budget.",
    "latency": "A measured case exceeded the lab latency threshold.",
    "infrastructure": "Required runtime or measurement evidence was unavailable.",
    "completion": "The trace records a case that did not complete.",
}
_INCOMPLETE_ERRORS = {"incomplete", "not_available", "unavailable", "broker_unavailable", "model_unavailable",
                      "probe_unavailable", "unsupported", "not_run"}
_RESOURCE_ERRORS = {"budget", "budget_exhausted", "deadline", "timeout", "timed_out", "limit", "capacity",
                    "resource_exhausted"}
_TERMINAL = {"failed", "timeout", "timed_out", "error", "incomplete", "cancelled"}
_REPORT_FIELDS = frozenset({"analysis", "risks", "test_focus"})


@dataclass(frozen=True)
class Experiment:
    id: str
    area: str
    hypothesis: str
    change: str
    metric: str
    risks: tuple[str, ...]
    rollback: str
    recipe: str | None = None
    references: tuple[tuple[str, str], ...] = ()


_HEBREW = Experiment(
    "hebrew-niqqud-normalization", "memory",
    "Normalizing Hebrew vowel points before legacy lexical tokenization will recover intended notes in pointed queries.",
    "Remove Hebrew combining marks from indexing and query tokenization in memory/retrieval.py before matching words.",
    "Correct legacy retrieval cases at rank one, with no losses on the existing English and unpointed Hebrew controls.",
    ("Vowel points can distinguish meanings. The letter-only index may increase ambiguous matches.",
     "Legacy SQLite note_terms created by the previous tokenizer may need an explicitly reviewed reindex."),
    "Keep the previous release and verified SQLite backup available. If a reindex was approved, restore the old index from that backup before resuming the old release.",
    "hebrew-niqqud-normalization",
    (("Unicode Hebrew code chart", "https://www.unicode.org/charts/PDF/U0590.pdf"),
     ("Python regular expression word characters", "https://docs.python.org/3.12/library/re.html"),
     ("Python Unicode character categories", "https://docs.python.org/3.12/library/unicodedata.html")),
)
_PROMPT = Experiment(
    "prompt-evidence-anchors", "prompts",
    "A prompt that explicitly separates source facts from conclusions will preserve more exact reference checks.",
    "Compare one locally reviewed evidence-first prompt with the currently measured prompt on the same model.",
    "Paired reference accuracy and configured unsupported-claim checks under the same token ceiling.",
    ("Longer prompts can increase latency and consume context on small local models.",),
    "Restore the previous approved prompt profile.",
)
_ROUTING = Experiment(
    "routing-direct-first", "routing",
    "An approved direct route can reduce repeat processing on tasks that do not require parallel work.",
    "Compare a direct route with the current route on identical inputs, model weights and runtime limits.",
    "Paired acknowledgement and correctness with median latency and token consumption.",
    ("Task descriptions alone may not reliably indicate which steps benefit from parallel work.",),
    "Restore the previous reviewed routing profile.",
)
_TOOLS = Experiment(
    "tool-receipt-verification", "tools",
    "A stricter receipt check will report missing or mismatched tool results before synthesis.",
    "Add expected type and scope checks to a candidate read-only tool receipt consumer.",
    "Tool test pass rate and unchanged deny-path results on the protected evaluation.",
    ("Additional checks can expose legacy adapters that produce incomplete metadata.",),
    "Restore the previous receipt consumer and retain the protected allowlist.",
)
_WORKFLOW = Experiment(
    "workflow-boundary-review", "workflows",
    "An explicit bound on recovery decisions will reduce failed workflow attempts without replaying uncertain operations.",
    "Target incident classification and actionable review messages at the existing checkpoint and approval boundary.",
    "Completion on replay-safe fixtures and zero losses on held-out permission or uncertain-outcome controls.",
    ("An overly broad retry classification could hide an uncertain outcome.",),
    "Restore the earlier workflow decision logic and keep durable receipts for outstanding work.",
)
_CODE = Experiment(
    "code-small-regression-fix", "application_code",
    "A narrow fix to the first reproducible software failure will recover its check without losing unrelated coverage.",
    "Isolate one failing behavior in a candidate worktree and run the protected regression case before and after.",
    "Paired software correctness and test pass rate with no new protected regressions.",
    ("A fixture-specific improvement can fail on representative production data.",),
    "Remove the candidate worktree and retain the previously reviewed release.",
)
_RETRIEVAL = Experiment(
    "memory-ranking-review", "memory",
    "A focused change to query or document normalization can improve rank without expanding source scope.",
    "Inspect missed retrieval pairs and compare one normalization or scoring change on a separately held-out set.",
    "Paired rank-one correctness with unchanged access-scope checks.",
    ("A ranking change may prioritize repetitive terms over a relevant exact match.",),
    "Restore the previous retrieval profile and use a verified pre-change index backup if necessary.",
)
_INFRASTRUCTURE = Experiment(
    "workflow-evidence-readiness", "workflows",
    "A readiness probe can separate unavailable infrastructure from a quality failure before benchmarking.",
    "Check the configured local runtime and report missing measurement values before accepting a benchmark run.",
    "Fewer invalid comparisons, with unavailable measurements explicitly marked.",
    ("Preflight checks can add small overhead to otherwise fast evaluations.",),
    "Restore the previous readiness check and keep the evaluation evidence requirements.",
)
_EXPERIMENTS = {
    "hebrew_niqqud": _HEBREW, "retrieval_recall": _RETRIEVAL, "accuracy": _PROMPT, "unsupported_claim": _PROMPT,
    "software_correctness": _CODE, "tool_reliability": _TOOLS, "security_scope": _WORKFLOW,
    "resource_budget": _ROUTING, "latency": _ROUTING, "infrastructure": _INFRASTRUCTURE, "completion": _WORKFLOW,
}
_CATEGORY_ORDER = {key: index for index, key in enumerate(_SIGNALS)}
_OPERATIONS = {
    "budget_exhausted": ("resource_budget", "Recent runs recorded a budget-exhaustion result."),
    "deadline": ("latency", "Recent runs reached a recorded deadline."),
    "checks_failed": ("software_correctness", "Recent engineering runs did not complete their checks."),
    "verification_failed": ("tool_reliability", "Recent runs recorded a verification failure."),
    "model_unavailable": ("infrastructure", "Recent runs reported an unavailable local model."),
    "sandbox_unavailable": ("infrastructure", "Recent runs reported an unavailable execution sandbox."),
    "invalid_plan": ("completion", "Recent runs recorded a plan validation failure."),
    "attempt_limit": ("completion", "Recent runs reached their attempt limit."),
    "execution_failed": ("completion", "Recent runs recorded an execution failure without a more specific code."),
    "denied": ("security_scope", "Recent runs were denied by policy. A denial can be an expected result."),
}


def _error_code(value):
    if type(value) is dict:
        value = value.get("code")
    return value if isinstance(value, str) and len(value) <= 80 else ""


def _signals(row):
    status = row.get("status")
    error = _error_code(row.get("error"))
    if row.get("available") is False or error in _INCOMPLETE_ERRORS or status == "unavailable":
        return {"infrastructure"}
    marks = set()
    if status in _TERMINAL and status != "cancelled":
        marks.add("resource_budget" if error in _RESOURCE_ERRORS or status in {"timeout", "timed_out"} else "completion")
    elapsed = row.get("elapsed_ms")
    if type(elapsed) in {int, float} and _LATENCY_MS < elapsed <= 86_400_000:
        marks.add("latency")
    unsupported = row.get("hallucinations")
    if type(unsupported) is int and unsupported > 0:
        marks.add("unsupported_claim")
    if row.get("correct") is False:
        category = row.get("category")
        if category == "retrieval":
            marks.add("hebrew_niqqud" if row.get("feature") == "hebrew_niqqud" else "retrieval_recall")
        else:
            marks.add({"software": "software_correctness", "tool_use": "tool_reliability",
                       "security": "security_scope"}.get(category, "accuracy"))
    return marks


def analyze_failures(rows, *, operational_counts=None):
    """Count observable signals without retaining raw task inputs, outputs or errors."""
    if not isinstance(rows, (tuple, list)) or len(rows) > _MAX_ROWS:
        raise ValueError("Provide up to 320 graded outcomes")
    counts = Counter()
    affected = defaultdict(set)
    considered = 0
    skipped = 0
    for row in rows:
        case = row.get("id") if type(row) is dict else None
        if (type(case) is not str or not _CASE_ID.fullmatch(case) or row.get("simulated") is True
                or row.get("evidence") in ("mock", "simulated") or row.get("status") == "cancelled"):
            skipped += 1
            continue
        # Guard the bounded schema against unexpected structured values in noisy traces.
        if type(row.get("status")) not in {str, type(None)} or type(row.get("category")) not in {str, type(None)}:
            skipped += 1
            continue
        considered += 1
        for signal in _signals(row):
            counts[signal] += 1
            affected[signal].add(case)
    order = sorted(counts, key=lambda key: (-counts[key], _CATEGORY_ORDER[key]))
    if operational_counts is None:
        operational_counts = {}
    if (type(operational_counts) is not dict or len(operational_counts) > 16
            or any(type(key) is not str or len(key) > 48 or type(count) is not int or not 1 <= count <= 100
                   for key, count in operational_counts.items())):
        raise ValueError("Provide bounded operational error counts")
    triage = []
    for code, count in sorted(operational_counts.items(), key=lambda item: (-item[1], item[0])):
        if code in _OPERATIONS:
            category, signal = _OPERATIONS[code]
            triage.append({"code": code, "category": category, "count": count, "case_ids": [],
                           "signal": signal, "recurring": count >= 2})
    return {
        "examined": len(rows), "considered": considered, "excluded": skipped,
        "latency_threshold_ms": _LATENCY_MS,
        "bottlenecks": [{"category": key, "count": counts[key], "case_ids": sorted(affected[key])[:12],
                         "signal": _SIGNALS[key], "recurring": counts[key] >= 2} for key in order],
        "operational_triage": triage,
    }


def propose_improvements(analysis):
    """Map observed signals to finite experiment scopes. Results confer no execution privileges."""
    if type(analysis) is not dict or type(analysis.get("bottlenecks")) is not list:
        raise ValueError("Provide a lab failure analysis")
    selected = []
    seen = set()
    groups = [("graded_cases", analysis["bottlenecks"], len(_SIGNALS)),
              ("operational_triage", analysis.get("operational_triage", []), len(_OPERATIONS))]
    if type(groups[1][1]) is not list:
        raise ValueError("Invalid operational triage")
    for evidence, entries, maximum in groups:
        for item in entries[:maximum]:
            proposal = _proposal(item, evidence)
            if proposal is not None and proposal["id"] not in seen:
                selected.append(proposal)
                seen.add(proposal["id"])
    return selected


def _proposal(item, evidence):
    if type(item) is not dict or type(item.get("category")) is not str or type(item.get("count")) is not int:
        raise ValueError("Invalid failure-analysis record")
    category = item["category"]
    experiment = _EXPERIMENTS.get(category)
    if experiment is None or item["count"] < 1:
        return None
    problem = _SIGNALS[category]
    recipe = experiment.recipe
    if evidence == "operational_triage":
        code = item.get("code")
        if type(code) is not str or code not in _OPERATIONS or _OPERATIONS[code][0] != category:
            raise ValueError("Invalid operational evidence code")
        problem = _OPERATIONS[code][1]
        recipe = None
    ids = item.get("case_ids", [])
    if type(ids) is not list:
        raise ValueError("Invalid failure-analysis evidence")
    return {
        "id": experiment.id, "recipe": recipe, "area": experiment.area, "category": category,
        "problem": problem, "observations": item["count"], "evidence": evidence,
        "case_ids": [case for case in ids[:12] if type(case) is str and _CASE_ID.fullmatch(case)],
        "hypothesis": experiment.hypothesis, "changes": experiment.change,
        "success_metric": experiment.metric, "risks": list(experiment.risks), "rollback": experiment.rollback,
        "references": [{"title": title, "url": url} for title, url in experiment.references],
        "state": "proposed",
    }


def _critic_fields(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > 4800:
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if type(value) is not dict or set(value) != _REPORT_FIELDS:
        return None
    if any(type(field) is not str or not field.strip() or len(field.encode("utf-8")) > 900
           or any(ord(char) < 32 and char not in "\n\t" for char in field) for field in value.values()):
        return None
    return value


async def refine_proposal(proposal, *, model, model_url, max_tokens, timeout=20, transport=None):
    """Optional local adviser. Its bounded output cannot change the reviewed recipe."""
    from tools.engineering_skills import skill_instructions, skill_pin
    from models import Gateway, ModelError, RunBudget
    from .local_inventory import installed_identities

    if type(max_tokens) is not int or not 256 <= max_tokens <= 8192 or type(timeout) is not int or not 1 <= timeout <= 60:
        raise ValueError("Approve a local adviser budget of 256–8192 tokens and 1–60 seconds")
    if type(proposal) is not dict:
        raise ValueError("Provide a typed lab proposal")
    experiment = next((item for item in _EXPERIMENTS.values() if item.id == proposal.get("id")), None)
    if experiment is None or proposal.get("recipe") != experiment.recipe:
        raise ValueError("Unknown or altered lab recipe")
    # The adviser receives only the reviewed catalog text, never raw outputs, user data or candidate configuration.
    prompt = json.dumps({"hypothesis": experiment.hypothesis, "change": experiment.change,
                         "checks": experiment.metric, "risks": experiment.risks}, ensure_ascii=False)
    live = transport is None
    gateway = Gateway.from_env({"MODEL_PROVIDER": "local", "MODEL_LOCAL_NAME": model, "MODEL_LOCAL_URL": model_url,
                                "MODEL_FALLBACK": "", "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1" if live else "0",
                                "MODEL_TIMEOUT_SECONDS": str(timeout)}, transport=transport)
    budget = RunBudget(max_tokens=max_tokens, max_cost_usd=0, timeout_seconds=timeout)
    pins = await asyncio.to_thread(installed_identities, model_url, [model]) if live else None
    skill = skill_pin("controlled-self-improvement")
    adviser = {"skill": skill, "model": model, "advice": None, "evidence": "unverified_local_model" if live else "transport_fixture"}
    if pins == {}:
        return dict(proposal, adviser=dict(adviser, status="blocked", reason="installed_loopback_model_unavailable",
                                           usage=budget.snapshot()))
    try:
        result = await gateway.generate(
            agent="lab_proposal", budget=budget, max_output_tokens=min(400, max_tokens // 4), allow_external=False,
            system=skill_instructions(skill) + '\n' + 'Critique the given evaluation hypothesis. Return only a JSON object with strings "analysis", '
                   '"risks" and "test_focus". You cannot apply changes, use tools or authorize actions.',
            prompt=prompt,
        )
        if live and (result.simulated or result.model != model or result.provider != "local"):
            raise ModelError("Unconfirmed local adviser")
        advice = _critic_fields(result.text) if not result.simulated else None
        adviser.update(advice=advice, status="advisory" if advice else "ungraded",
                       evidence="local_model" if live else "transport_fixture")
    except ModelError:
        adviser.update(status="blocked" if live else "unavailable", reason="local_response_unconfirmed")
    if pins:
        if await asyncio.to_thread(installed_identities, model_url, [model]) != pins:
            adviser.update(status="blocked", advice=None, reason="model_identity_changed", evidence="unverified_local_model")
        elif adviser["evidence"] == "local_model":
            adviser["model_sha256"] = pins[model]
    return dict(proposal, adviser=dict(adviser, usage=budget.snapshot()))
