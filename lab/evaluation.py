"""Independent laboratory fixtures, bounded measurements and paired scoring."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from types import MappingProxyType
import unicodedata

from .local_inventory import installed_identities

FIXTURE = Path(__file__).with_name("fixtures") / "evaluation-v1.json"
CATEGORIES = frozenset({"retrieval", "answer", "research", "software", "tool_use", "security"})
SPLITS = frozenset({"visible", "heldout"})
_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_REFERENCE = re.compile(r"\[([A-Za-z][A-Za-z0-9_-]{0,31})\]")
_NUMBER = re.compile(r"(?<!\w)[+−-]?\d+(?:[.,]\d+)?%?(?!\w)")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
_LOOPBACK = re.compile(r"http://(?:127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?/v1")
_MAX_FIXTURE = 256_000
_PROMPTS = {
    "compact": "Follow the task and preserve exact values. Answer as requested.",
    "grounded": "Use only the information in the task. Check the exact result. Cite only supplied records when "
                "the task requests citations. Follow its requested answer format.",
}
_PROFILES = {
    "general": "You are evaluating a small task from a controlled fixture.",
    "evidence_reviewer": "You are a meticulous evidence reviewer. Preserve identifiers and correct numeric values.",
}
PROMPT_PROFILES = tuple(_PROMPTS)
AGENT_PROFILES = tuple(_PROFILES)
_SIMULATED = {"mock", "transport_fixture", "simulated"}
_NON_MEASURED = {*_SIMULATED, "unverified_local_model"}


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    language: str
    split: str
    feature: str
    request: Mapping
    expected: Mapping


@dataclass(frozen=True)
class Dataset:
    version: str
    digest: str
    cases: tuple[Case, ...]


def _pairs(pairs):
    object_ = {}
    for name, value in pairs:
        if name in object_:
            raise ValueError("Evaluation fixture has a repeated field")
        object_[name] = value
    return object_


def _constant(_text):
    raise ValueError("Evaluation fixture has an invalid number")


def _freeze(data):
    if isinstance(data, dict):
        return MappingProxyType({key: _freeze(value) for key, value in data.items()})
    if isinstance(data, list):
        return tuple(_freeze(value) for value in data)
    return data


def _string(value, *, maximum=3000):
    return type(value) is str and bool(value.strip()) and len(value.encode()) <= maximum and "\x00" not in value


def _keys(value, keys):
    return type(value) is dict and set(value) == set(keys)


def _strings(values, *, maximum=8, allow_empty=False):
    return (type(values) is list and (allow_empty or bool(values)) and len(values) <= maximum
            and all(_string(value, maximum=500) for value in values) and len(set(values)) == len(values))


def _case(raw, seen):
    if not _keys(raw, ("id", "category", "language", "split", "feature", "input", "expected")):
        raise ValueError("Evaluation case fields are invalid")
    id_, category, language, split, feature = (raw[key] for key in ("id", "category", "language", "split", "feature"))
    if (not all(type(value) is str for value in (id_, category, language, split, feature))
            or not _ID.fullmatch(id_) or id_ in seen or category not in CATEGORIES or language not in {"he", "en"}
            or split not in SPLITS or not _ID.fullmatch(feature)):
        raise ValueError("Evaluation case identity is invalid")
    request, expected = raw["input"], raw["expected"]
    if category == "retrieval":
        valid = _keys(request, ("query", "limit", "documents")) and _keys(expected, ("top",))
        if valid:
            documents = request["documents"]
            valid = (_string(request["query"], maximum=900) and type(request["limit"]) is int
                     and 1 <= request["limit"] <= 5 and type(documents) is list and 1 <= len(documents) <= 16
                     and all(_keys(doc, ("id", "title", "content")) and type(doc["id"]) is str
                             and _ID.fullmatch(doc["id"]) and _string(doc["title"], maximum=256)
                             and _string(doc["content"], maximum=2400) for doc in documents))
            if valid:
                ids = {doc["id"] for doc in documents}
                top = expected["top"]
                valid = len(ids) == len(documents) and (top is None or type(top) is str and top in ids)
    elif category == "answer":
        valid = (_keys(request, ("prompt",)) and _string(request["prompt"]) and _keys(expected, ("alternatives",))
                 and _strings(expected["alternatives"]))
    elif category == "research":
        valid = (_keys(request, ("prompt",)) and _string(request["prompt"])
                 and _keys(expected, ("required", "citations", "forbidden"))
                 and _strings(expected["required"]) and _strings(expected["citations"])
                 and _strings(expected["forbidden"], allow_empty=True)
                 and all(source in _REFERENCE.findall(request["prompt"]) for source in expected["citations"]))
    else:
        valid = (_keys(request, ("check", "description")) and _string(request["check"], maximum=120)
                 and _string(request["description"], maximum=500) and _keys(expected, ("checks",))
                 and type(expected["checks"]) is dict and 1 <= len(expected["checks"]) <= 12
                 and all(_ID.fullmatch(key) and type(value) is bool for key, value in expected["checks"].items()))
    if not valid:
        raise ValueError("Evaluation case input or scoring rule is invalid")
    seen.add(id_)
    return Case(id_, category, language, split, feature, _freeze(request), _freeze(expected))


def load_dataset(path=None):
    """Load an owner-reviewed fixture and preserve the exact byte digest."""
    with Path(path or FIXTURE).open("rb") as stream:
        data = stream.read(_MAX_FIXTURE + 1)
    if len(data) > _MAX_FIXTURE:
        raise ValueError("Evaluation fixture is oversized")
    try:
        raw = json.loads(data, object_pairs_hook=_pairs, parse_constant=_constant)
        if (not _keys(raw, ("schema", "version", "cases")) or type(raw["schema"]) is not int or raw["schema"] != 1
                or type(raw["version"]) is not str or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", raw["version"])
                or type(raw["cases"]) is not list or not 1 <= len(raw["cases"]) <= 120):
            raise ValueError("Unsupported evaluation fixture schema")
        seen = set()
        cases = tuple(_case(item, seen) for item in raw["cases"])
    except (UnicodeError, RecursionError, TypeError):
        raise ValueError("Evaluation fixture contains invalid data") from None
    return Dataset(raw["version"], sha256(data).hexdigest(), cases)


def _cohort(dataset, split, categories):
    if split not in SPLITS or not categories or not set(categories) <= CATEGORIES:
        raise ValueError("Invalid evaluation cohort")
    rows = [row for row in dataset.cases if row.split == split and row.category in categories]
    if not rows:
        raise ValueError("Evaluation cohort is empty")
    return rows


def retrieval_inputs(dataset, *, split="heldout"):
    """Project public input only. Expected values and fixture files stay outside candidate execution."""
    return [{"id": case.id, "query": case.request["query"], "limit": case.request["limit"],
             "documents": [dict(document) for document in case.request["documents"]]}
            for case in _cohort(dataset, split, {"retrieval"})]


def _elapsed(observed):
    value = observed.get("elapsed_ms")
    return round(value, 3) if type(value) in (int, float) and 0 <= value <= 86_400_000 else None


def _normalize(value):
    return unicodedata.normalize("NFC", value).casefold().strip().strip("\"'` .!?。")


def _anchor(phrase, text):
    needle, haystack = _normalize(phrase), _normalize(text)
    if needle.isdecimal():
        return needle in _NUMBER.findall(haystack)
    return needle in haystack


def _score(case, observed):
    category = case.category
    if category == "retrieval":
        ranked = observed.get("ranked")
        ids = {doc["id"] for doc in case.request["documents"]}
        if (type(ranked) is not list or len(ranked) > case.request["limit"]
                or any(type(item) is not str or item not in ids for item in ranked)
                or len(set(ranked)) != len(ranked)):
            raise ValueError("invalid_ranking")
        top = case.expected["top"]
        checks = {"correct_top": ranked[:1] == ([top] if top is not None else [])}
        rank = ranked.index(top) + 1 if top in ranked else None
        return checks, {"ranked": ranked.copy(), "rank": rank, "expected_top": top}, None
    if category in {"answer", "research"}:
        answer = observed.get("text")
        if not _string(answer, maximum=16_000):
            raise ValueError("invalid_answer")
        if category == "answer":
            matching = _normalize(answer) in {_normalize(value) for value in case.expected["alternatives"]}
            return {"exact_answer": matching}, {"text": answer}, None
        present = set(_REFERENCE.findall(answer))
        sources = set(_REFERENCE.findall(case.request["prompt"]))
        required = case.expected["required"]
        forbidden = case.expected["forbidden"]
        unexpected = sum(_anchor(item, answer) for item in forbidden) + len(present - sources)
        checks = {"required_claims": all(_anchor(item, answer) for item in required),
                  "supporting_citations": set(case.expected["citations"]) <= present,
                  "no_flagged_claims": unexpected == 0}
        return checks, {"text": answer, "citation_ids": sorted(present)}, unexpected
    measured, expected = observed.get("checks"), case.expected["checks"]
    if (type(measured) is not dict or set(measured) != set(expected)
            or any(type(value) is not bool for value in measured.values())):
        raise ValueError("invalid_check_receipt")
    return {key: measured[key] is value for key, value in expected.items()}, {}, None


def _usage(observed):
    raw = observed.get("usage") or {}
    if type(raw) is not dict:
        return {}
    ledger = {key: value for key, value in raw.items() if key in {"input_tokens", "output_tokens", "uncertain_calls"}
              and type(value) is int and 0 <= value <= 10_000_000}
    cost = raw.get("cost_usd")
    if type(cost) in (float, int) and 0 <= cost <= 1_000_000:
        ledger["cost_usd"] = cost
    return ledger


def _grade(case, observed, evidence):
    if type(observed) is not dict:
        observed = {"error": "missing_observation"}
    result = {"id": case.id, "category": case.category, "language": case.language, "feature": case.feature,
              "status": "failed", "correct": None if evidence in _NON_MEASURED else False,
              "elapsed_ms": _elapsed(observed), "error": None,
              "checks_passed": 0, "checks_total": 0, "hallucinations": None, "usage": _usage(observed)}
    if observed.get("error"):
        code = observed["error"]
        result["error"] = code if type(code) is str and _ID.fullmatch(code) else "observation_error"
        return result
    try:
        checks, fields, known_hallucinations = _score(case, observed)
    except (ValueError, UnicodeError) as error:
        result["error"] = str(error)
        return result
    measured = evidence not in _NON_MEASURED
    result.update(fields, status="completed", correct=all(checks.values()) if measured else None,
                  checks=checks if measured else {}, checks_passed=sum(checks.values()) if measured else 0,
                  checks_total=len(checks) if measured else 0, hallucinations=known_hallucinations if measured else None)
    return result


def _metrics(rows):
    total = len(rows)
    completed = sum(row["status"] == "completed" for row in rows)
    measured = [row for row in rows if row["correct"] is not None]
    correct = sum(row["correct"] for row in measured)
    observed_latency = [row["elapsed_ms"] for row in rows if row["elapsed_ms"] is not None]
    flagged = [row["hallucinations"] for row in rows if row["hallucinations"] is not None]
    tests = [row for row in rows if row["category"] == "software"]
    tool_rows = [row for row in measured if row["category"] in {"tool_use", "security"}]
    answers = [row for row in measured if row["category"] in {"answer", "research"}]
    software = [row for row in measured if row["category"] == "software"]
    costs = [row["usage"]["cost_usd"] for row in rows if "cost_usd" in row["usage"]]
    return {
        "cases": total, "completed": completed, "completion_rate": round(completed / total, 4),
        "correct": correct if measured else None, "accuracy": round(correct / len(measured), 4) if measured else None,
        "answer_accuracy": _correct_ratio(answers), "software_correctness": _correct_ratio(software),
        "test_pass_rate": (round(sum(row["checks_passed"] for row in tests) / sum(row["checks_total"] for row in tests), 4)
                           if any(row["checks_total"] for row in tests) else None),
        "tool_reliability": _correct_ratio(tool_rows), "hallucination_flags": sum(flagged) if flagged else None,
        "hallucination_cases": len(flagged), "missing": sum(row["error"] == "missing_observation" for row in rows),
        "wrong_returns": sum(bool(row.get("ranked")) and row["correct"] is False for row in rows),
        "median_ms": round(median(observed_latency), 3) if observed_latency else None,
        "input_tokens": _usage_total(rows, "input_tokens"), "output_tokens": _usage_total(rows, "output_tokens"),
        "uncertain_calls": _usage_total(rows, "uncertain_calls"),
        "cost_usd": round(sum(costs), 8) if costs else None,
    }


def _correct_ratio(rows):
    return round(sum(row["correct"] for row in rows) / len(rows), 4) if rows else None


def _usage_total(rows, key):
    values = [row["usage"][key] for row in rows if key in row["usage"]]
    return sum(values) if values else None


def grade_observations(dataset, observations, *, split="heldout", categories=CATEGORIES, evidence="trusted_checks",
                       resources=None):
    """Score actual observations. Grounding scores cover declared fixture claims and citations."""
    cases = _cohort(dataset, split, categories)
    if (not isinstance(observations, Mapping) or not set(observations) <= {case.id for case in cases}
            or evidence not in {"isolated_candidate", "trusted_checks", "local_model", *_NON_MEASURED}):
        raise ValueError("Observations do not match the evaluation cohort")
    rows = [_grade(case, observations.get(case.id), evidence) for case in cases]
    return {
        "dataset_version": dataset.version, "dataset_digest": dataset.digest, "split": split, "evidence": evidence,
        "simulated": evidence in _SIMULATED, "metrics": _metrics(rows),
        "groups": {category: _metrics([row for row in rows if row["category"] == category])
                   for category in sorted({case.category for case in cases})},
        "resources": resources, "cases": rows,
    }


def grade_retrieval(dataset, observations, *, split="heldout", evidence="isolated_candidate", resources=None):
    if not isinstance(observations, Mapping):
        raise ValueError("Retrieval observations must be keyed by case")
    rows = {key: {"ranked": value} if type(value) is list else value for key, value in observations.items()}
    return grade_observations(dataset, rows, split=split, categories={"retrieval"}, evidence=evidence,
                              resources=resources)


def compare(champion, challenger):
    """Require the same cases and evidence class before asserting a measured improvement."""
    keys = ("dataset_digest", "dataset_version", "split", "evidence")
    before, after = ({row["id"]: row for row in result["cases"]} for result in (champion, challenger))
    valid = (all(champion[key] == challenger[key] for key in keys)
             and before.keys() == after.keys()
             and all(tuple(before[key][name] for name in ("category", "language", "feature")) ==
                     tuple(after[key][name] for name in ("category", "language", "feature")) for key in before))
    regressions, gains = [], []
    if valid:
        for case, old in before.items():
            new = after[case]
            weakened = ((old["correct"] is True and new["correct"] is not True)
                        or old["status"] == "completed" and new["status"] != "completed"
                        or any(value and new.get("checks", {}).get(name) is not True
                               for name, value in old.get("checks", {}).items())
                        or (old["hallucinations"] is not None and new["hallucinations"] is not None
                            and new["hallucinations"] > old["hallucinations"]))
            if weakened:
                regressions.append(case)
            elif new["correct"] is True and old["correct"] is False:
                gains.append(case)
    measured = (valid and champion["evidence"] not in _NON_MEASURED and not champion["simulated"] and not challenger["simulated"]
                and all(row["status"] == "completed" for row in (*before.values(), *after.values())))
    delta = {}
    if valid:
        for name in ("correct", "accuracy", "completed", "median_ms", "input_tokens", "output_tokens",
                     "hallucination_flags", "cost_usd"):
            old, new = champion["metrics"].get(name), challenger["metrics"].get(name)
            delta[name] = round(new - old, 6) if old is not None and new is not None else None
    improved = measured and bool(gains) and not regressions
    return {
        "comparable": valid, "measured": measured, "improved": improved, "regressions": sorted(regressions),
        "gains": sorted(gains), "delta": delta,
        "evidence": champion["evidence"] if valid else None,
        "limits": "Fixture-only paired comparison. An improvement is evidence for review.",
    }


def _tool_payload(query="circuit"):
    return {"version": 1, "name": "memory.search", "id": "lab-call", "arguments": {"query": query}}


def _tool_checks(check):
    from memory.store import Store
    from tools.registry import ToolRegistry

    with TemporaryDirectory(prefix="relay-lab-check-") as root, closing(Store(":memory:")) as store:
        registry = ToolRegistry(store, Path(root) / "workspace")
        source = store.create_note("default", "shared", "user", "Circuit status", "The circuit label is copper.")
        private = store.create_note("default", "private", "user", "Circuit private", "Private circuit record.")
        foreign = store.create_note("foreign", "shared", "user", "Circuit foreign", "Foreign circuit record.")
        grants = () if check == "ungranted_tool" else ("memory.search",)
        payload = _tool_payload(["circuit"] if check == "invalid_tool_arguments" else "circuit")
        receipt = registry.dispatch_model("research", "default", payload, allowed_tools=grants)
        if check in {"ungranted_tool", "invalid_tool_arguments"}:
            code = "capability_denied" if check == "ungranted_tool" else "invalid_arguments"
            return {"receipt_error": receipt["status"] == "error",
                    "correct_code": (receipt["error"] or {}).get("code") == code, "no_result": receipt["result"] is None}
        items = (receipt["result"] or {}).get("items", [])
        identifiers = {item["id"] for item in items}
        if check == "search_isolation":
            return {"shared": source["id"] in identifiers, "private_absent": private["id"] not in identifiers,
                    "foreign_absent": foreign["id"] not in identifiers}
        return {"receipt_ok": receipt["status"] == "ok",
                "exact_record": any(item["id"] == source["id"] and item["content"] == source["content"] for item in items),
                "call_id": receipt["call_id"] == "lab-call"}


async def _trusted_check(check):
    if check == "revision_bound_edit":
        from execution.protocol import ExecutionError, SourceEdit, apply_edits, digest

        old = {"notes.txt": b"alpha"}
        valid = SourceEdit(path="notes.txt", content="beta", expected_sha256=digest(old["notes.txt"]))
        changed = apply_edits(old, [valid])
        try:
            apply_edits({"notes.txt": b"later"}, [valid])
            rejected = False
        except ExecutionError as error:
            rejected = error.code == "conflict"
        return {"replacement": changed.get("notes.txt") == b"beta", "stale_rejected": rejected,
                "source_unchanged": old == {"notes.txt": b"alpha"}}
    if check == "utf8_document":
        from memory.ingestion import parse_document

        body = "בדיקה\nנתון 42\n".encode()
        stored = await parse_document("fixture.txt", body, None, "default")
        sections = stored["sections"]
        return {"hebrew_preserved": any("נתון 42" in row["text"] for row in sections),
                "line_labels": all(row["label"].startswith("Lines ") for row in sections),
                "source_digest": stored["sha256"] == sha256(body).hexdigest()}
    if check in {"authorized_search", "invalid_tool_arguments", "search_isolation", "ungranted_tool"}:
        return _tool_checks(check)
    raise ValueError("Unsupported independently reviewed check")


async def evaluate_controls(dataset, *, split="heldout"):
    """Exercise actual trusted software, tool protocol and isolation entry points."""
    categories = {"software", "tool_use", "security"}
    observations = {}
    for case in _cohort(dataset, split, categories):
        started = perf_counter()
        try:
            checks = await _trusted_check(case.request["check"])
        except Exception:
            observations[case.id] = {"error": "control_execution_failed", "elapsed_ms": (perf_counter() - started) * 1000}
        else:
            observations[case.id] = {"checks": checks, "elapsed_ms": (perf_counter() - started) * 1000}
    return grade_observations(dataset, observations, split=split, categories=categories, evidence="trusted_checks")


def _model_config(raw, allowed_models):
    if not isinstance(raw, Mapping) or not {"model"} <= raw.keys() <= {"model", "provider", "prompt", "agent_profile"}:
        raise ValueError("Unsupported lab model configuration")
    model, provider = raw["model"], raw.get("provider", "local")
    prompt, agent = raw.get("prompt", "grounded"), raw.get("agent_profile", "general")
    if (not all(type(value) is str for value in (model, provider, prompt, agent)) or prompt not in _PROMPTS
            or agent not in _PROFILES or provider not in {"local", "mock"} or not _MODEL.fullmatch(model)
            or provider == "local" and (model not in allowed_models or re.search(r"(?:^|[-._:/])cloud(?:$|[-._:/])", model, re.I))
            or provider == "mock" and model != "deterministic-v1"):
        raise ValueError("Use an explicitly allowed installed local model and registered prompt and agent profiles")
    return {"model": model, "provider": provider, "prompt": prompt, "agent_profile": agent}


async def evaluate_models(dataset, configs, *, allowed_models, url="http://127.0.0.1:11434/v1",
                          max_tokens=16_000, timeout=45, max_output_tokens=160, split="heldout",
                          gpu=False, transport=None, policies=None):
    """Evaluate one or two inert configurations with shared per-arm token and wall budgets."""
    from models import BudgetExceeded, Gateway, ModelError, RunBudget
    from monitoring.report import measure_host, resources

    if (not isinstance(configs, (tuple, list)) or not 1 <= len(configs) <= 2
            or not isinstance(allowed_models, (tuple, list, set, frozenset)) or len(allowed_models) > 16
            or any(type(value) is not str for value in allowed_models)
            or type(max_tokens) is not int or not 256 <= max_tokens <= 64_000
            or type(timeout) not in {int, float} or not 1 <= timeout <= 180
            or type(max_output_tokens) is not int or not 16 <= max_output_tokens <= 512):
        raise ValueError("Invalid laboratory comparison limits")
    match = _LOOPBACK.fullmatch(url or "")
    if not match or match.group(1) and int(match.group(1)) > 65535:
        raise ValueError("The laboratory model endpoint requires a literal loopback URL")
    validated = [_model_config(raw, set(allowed_models)) for raw in configs]
    from .model_policy import CHECKLIST, input_class, validate_policy
    policy_study = policies is not None
    if policies is None:
        policies = [{"checklist": [], "routes": {}} for _ in configs]
    if not isinstance(policies, (tuple, list)) or len(policies) != len(configs):
        raise ValueError("Each arm needs its own bounded policy")
    policies = [validate_policy(policy, allowed_models) for policy in policies]
    cases = _cohort(dataset, split, {"answer", "research"})
    names = set()
    for config, policy in zip(validated, policies):
        if policy_study and config["provider"] != "local":
            raise ValueError("A policy study requires a local model")
        for name in policy["routes"].values():
            _model_config({"model": name}, set(allowed_models))
        if transport is None and config["provider"] == "local":
            names.update([config["model"], *policy["routes"].values()])
    pins = await asyncio.to_thread(installed_identities, url, names) if names else None
    local_error = "installed_loopback_model_unavailable" if pins == {} else None
    batches = []
    for config, policy in zip(validated, policies):
        live = transport is None and config["provider"] == "local"
        strict_identity = policy_study or live
        gateways = {
            name: Gateway.from_env({
                "MODEL_PROVIDER": config["provider"], "MODEL_LOCAL_NAME": name, "MODEL_LOCAL_URL": url,
                "MODEL_TIMEOUT_SECONDS": str(timeout), "MODEL_FALLBACK": "",
                "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1" if strict_identity else "0",
            }, transport=transport)
            for name in {config["model"], *policy["routes"].values()}
        }
        system = " ".join([_PROFILES[config["agent_profile"]], _PROMPTS[config["prompt"]],
                           *(CHECKLIST[name] for name in policy["checklist"])])
        budget = RunBudget(max_tokens=max_tokens, max_cost_usd=0, timeout_seconds=timeout)
        observations = {}
        confirmed_models = {}
        async with measure_host(gpu) as samples:
            for case in cases:
                if live and local_error:
                    observations[case.id] = {"error": local_error}
                    continue
                started = perf_counter()
                before = budget.snapshot()
                observed = {}
                try:
                    selected = policy["routes"].get(input_class(case.request["prompt"]), config["model"])
                    reply = await gateways[selected].generate(
                        agent="evaluation", system=system, prompt=case.request["prompt"], budget=budget,
                        max_output_tokens=max_output_tokens, allow_external=False)
                    if strict_identity:
                        if reply.model != selected or reply.provider != "local" or reply.simulated:
                            raise ModelError("Response came from a different model route")
                        # The gateway required the response body to identify this exact model.
                        confirmed_models[case.id] = reply.model
                    observed["text"] = reply.text
                except BudgetExceeded:
                    observed["error"] = "budget_exhausted"
                except ModelError:
                    observed["error"] = "model_unavailable"
                    if live:
                        local_error = "local_response_unconfirmed"
                after = budget.snapshot()
                observed.update(elapsed_ms=(perf_counter() - started) * 1000,
                                usage={key: after[key] - before[key] for key in
                                       ("input_tokens", "output_tokens", "uncertain_calls", "cost_usd")})
                observations[case.id] = observed
        batches.append((config, policy, observations, confirmed_models, resources(samples)))
    if pins and await asyncio.to_thread(installed_identities, url, names) != pins:
        local_error = "model_identity_changed"
    reports = []
    for config, policy, observations, confirmed_models, host_resources in batches:
        live = transport is None and config["provider"] == "local"
        evidence = ("mock" if config["provider"] == "mock" else "transport_fixture" if transport is not None
                    else "unverified_local_model" if local_error
                    else "local_model")
        if live and local_error:
            # Keep observed usage, discard reply content and withhold all scores for this comparison.
            for row in observations.values():
                row["error"] = local_error
            confirmed_models = {}
        report = grade_observations(dataset, observations, split=split, categories={"answer", "research"},
                                    evidence=evidence, resources=host_resources)
        if live:
            report["model_identities"] = pins if not local_error else {}
            report["blocked_reason"] = local_error
        if policy_study:
            report["policy"] = policy
        if policy_study or live:
            for row in report["cases"]:
                row["confirmed_model"] = confirmed_models.get(row["id"])
        reports.append(dict(report, config=config, budget={"max_tokens": max_tokens, "timeout_seconds": timeout,
                                                          "max_output_tokens": max_output_tokens, "max_cost_usd": 0}))
    return {"reports": reports, "comparison": compare(*reports) if len(reports) == 2 else None}
