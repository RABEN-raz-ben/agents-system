"""Bounded, resumable evaluation on the private Laboratory ledger."""

import asyncio
from collections import Counter
from dataclasses import asdict, dataclass
import platform
import json
import re
import subprocess
from time import monotonic

from execution.sandbox import SandboxError
from lab.state import stamp
from models import BudgetExceeded, ModelError, RunBudget
from monitoring.report import measure_host, resources

from .cohort import GENERATOR_VERSION, coverage, digest
from .contract import AdapterUnavailable, CandidateSubmissionError, ContestantReply, PublicTask
from .grading import checks_grade, harness_controls, structured_grade
from .results import diagnostics, summarize

EVALUATOR_VERSION = "relay-evaluator-v1"
KIND = "dynamic-evaluation"
OFFLINE = "evaluator_controls"


@dataclass(frozen=True)
class Limits:
    seconds: int = 120
    case_seconds: int = 25
    tokens: int = 72_000
    case_tokens: int = 12_000
    parallel: int = 1
    cost_usd: int = 0

    def __post_init__(self):
        caps = {"seconds": 28_800, "case_seconds": 300, "tokens": 10_000_000,
                "case_tokens": 96_000, "parallel": 4}
        if (any(type(getattr(self, key)) is not int or not 1 <= getattr(self, key) <= cap for key, cap in caps.items())
                or type(self.cost_usd) is not int or self.cost_usd != 0):
            raise ValueError("Dynamic evaluation limits exceeded (external spend is disabled)")


def revision():
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True, timeout=4).stdout.strip()

    return {"sha": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain"))}


def _row(case, outcome, reason=None, seconds=0, budget=None, dimensions=None, execution=None):
    usage = budget.snapshot() if budget else {}
    return {
        "id": case.public.id, "family": case.family.number, "slug": case.family.slug, "category": case.family.category,
        "difficulty": case.difficulty, "language": case.public.language, "lane": case.public.lane,
        "outcome": outcome, "reason": reason, "seconds": round(seconds, 5), "dimensions": dimensions or {},
        **({"execution": execution} if execution is not None else {}),
        "calls": usage.get("calls", 0), "tokens": usage.get("total_tokens", 0),
        "uncertain_calls": usage.get("uncertain_calls", 0), "cost_usd": usage.get("cost_usd", 0),
    }


def _reason(exc):
    value = str(exc)
    return value if re.fullmatch(r"[a-z][a-z0-9_]{0,59}", value) else "adapter_unavailable"


async def _evaluate(case, solve, artifact, budget, timeout, unavailable, artifact_unavailable):
    started = monotonic()
    if solve is None:
        if case.public.lane != "structured":
            return _row(case, "blocked", "artifact_sandbox_required")
        passed = harness_controls(case)
        return _row(case, "pass" if passed else "fail", None if passed else "control_failed", monotonic() - started)
    if unavailable:
        return _row(case, "blocked", unavailable)
    if case.public.lane == "artifact" and artifact is None:
        return _row(case, "blocked", artifact_unavailable or "artifact_sandbox_required")
    if case.public.lane not in {"structured", "artifact"}:
        return _row(case, "blocked", "lane_adapter_required")
    execution = None
    try:
        async with asyncio.timeout(timeout):
            # Take a fresh JSON-compatible copy. This adapter receives no private Case or Draft.
            public = case.public
            reply = await solve(PublicTask(public.id, public.prompt, json.loads(json.dumps(public.inputs)),
                                           public.language, public.lane), budget)
            if isinstance(reply, ContestantReply):
                execution, reply = reply.execution, reply.text
            if case.public.lane == "artifact":
                checks = await artifact(case, reply, max(.01, timeout - (monotonic() - started)))
                grade = checks_grade(case, checks)
            else:
                grade = structured_grade(case, reply)
        if budget.input_tokens + budget.output_tokens > budget.max_tokens or budget.cost > budget.max_cost_usd:
            return _row(case, "budget", "budget_exhausted", monotonic() - started, budget)
        criteria = case.rubric if case.public.lane == "artifact" else case.expected
        dimensions = dict.fromkeys((case.rubric.get(key, "correctness") for key in criteria), 0.0)
        dimensions.update(grade.dimensions)
        return _row(case, "pass" if grade.passed else "fail", grade.reason,
                    monotonic() - started, budget, dimensions, execution)
    except CandidateSubmissionError:
        return _row(case, "fail", "invalid_artifact_submission", monotonic() - started, budget)
    except AdapterUnavailable as exc:
        return _row(case, "blocked", _reason(exc), monotonic() - started, budget)
    except TimeoutError:
        return _row(case, "timeout", "deadline", monotonic() - started, budget)
    except BudgetExceeded:
        return _row(case, "budget", "budget_exhausted", monotonic() - started, budget)
    except ModelError:
        return _row(case, "error", "model_error", monotonic() - started, budget)
    except SandboxError:
        return _row(case, "error", "artifact_runtime_error", monotonic() - started, budget)
    except (ValueError, RecursionError):
        return _row(case, "error", "validation_error", monotonic() - started, budget)


def history_failures(ledger):
    counts = Counter()
    recent = ledger.db.execute("SELECT result FROM runs WHERE kind=? AND status='completed' ORDER BY created_at DESC LIMIT 8",
                               (KIND,)).fetchall()
    for record in recent:
        result = json.loads(record["result"])
        if result["inputs"]["evidence"] == "local_model":
            counts.update(row["family"] for row in result["rows"] if row["outcome"] in {"fail", "timeout", "budget", "error"})
    return counts


async def evaluate(ledger, cases, *, profile, seed, limits, config, solve=None, artifact=None,
                   evidence=OFFLINE, request=None, resume=None, pause_after=None, unavailable=None,
                   git_revision=None, gpu=False, constraints=None, scheduled_slot=None, identity_check=None,
                   artifact_unavailable=None):
    if not cases or len(cases) > 300 or len({case.public.id for case in cases}) != len(cases):
        raise ValueError("Invalid case queue")
    if pause_after is not None and (type(pause_after) is not int or not 1 <= pause_after <= 300):
        raise ValueError("Pause limit must be in 1–300")
    if request and (solve is not None or artifact is not None or evidence != OFFLINE or gpu or resume):
        raise PermissionError("Scheduled dynamic evaluation permits offline controls only")
    git_revision = git_revision or revision()
    inputs = {
        "profile": profile, "seed": seed, "generator": GENERATOR_VERSION, "evaluator": EVALUATOR_VERSION,
        "cohort": digest([asdict(case.public) for case in cases]), "family_order": [case.family.number for case in cases],
        "revision": git_revision, "config": config, "evidence": evidence,
        "case_hashes": [digest(case.public.inputs) for case in cases],
        "oracle_commitment": digest([[case.expected, case.rubric] for case in cases]),
        "budget": asdict(limits), "constraints": constraints or {"external_spend_usd": 0, "public_network": False},
        "host": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "scheduled_slot": scheduled_slot,
    }
    rows = []
    prior_seconds = 0
    if resume:
        former = ledger.inspect(resume)
        old_inputs = former["inputs"]
        if (former["kind"] != KIND or former["status"] not in {"completed", "interrupted"}
                or old_inputs != inputs):
            raise ValueError("Resume requires the original revision, queue, adapter and budget")
        if any(c["step"] == "resumed" for c in former["checkpoints"]):
            raise ValueError("This run was already resumed")
        if former["result"] and former["result"]["state"] != "paused":
            raise ValueError("Only paused or interrupted evaluations can resume")
        checkpoints = {step["step"]: step["evidence"] for step in former["checkpoints"]}
        for case in cases:
            key = case.public.id
            if "done-" + key in checkpoints:
                rows.append(checkpoints["done-" + key])
            elif "start-" + key in checkpoints:
                # Charge the reservation after interruption. The server may have processed the request.
                start = checkpoints["start-" + key]
                row = _row(case, "interrupted", "uncertain_execution", start["seconds"])
                row["tokens"] = start["tokens"]
                row["uncertain_calls"] = int(start["tokens"] > 0)
                rows.append(row)
        prior_seconds = max(sum(row["seconds"] for row in rows) / limits.parallel,
                            (former["result"] or {}).get("wall_seconds", 0))
    receipts = [("done-" + row["id"], row) for row in rows]
    run_id = (ledger.continue_run(KIND, resume, inputs, receipts) if resume
              else ledger.begin(KIND, inputs=inputs, request=request))
    started = monotonic()
    completed = {row["id"] for row in rows}
    pending = [case for case in cases if case.public.id not in completed]
    queue = pending[:pause_after]
    async with measure_host(gpu, str(ledger.home)) as samples:
        for offset in range(0, len(queue), limits.parallel):
            batch = queue[offset:offset + limits.parallel]
            remaining = limits.tokens - sum(row["tokens"] for row in rows)
            timeout = min(limits.case_seconds, limits.seconds - prior_seconds - (monotonic() - started))
            futures = []
            for index, case in enumerate(batch):
                eligible = solve is not None and not unavailable and (case.public.lane == "structured" or artifact is not None)
                tokens = min(limits.case_tokens, remaining // (len(batch) - index)) if eligible else 0
                remaining -= tokens
                if (timeout <= 0 or eligible and tokens < 1) and not unavailable:
                    row = _row(case, "budget", "budget_exhausted")
                    rows.append(row)
                    ledger.checkpoint(run_id, "done-" + case.public.id, row)
                    continue
                budget = RunBudget(max_tokens=tokens, timeout_seconds=timeout) if tokens else None
                ledger.checkpoint(run_id, "start-" + case.public.id, {"tokens": tokens, "seconds": max(0, timeout)})
                futures.append(_evaluate(case, solve, artifact, budget, timeout, unavailable, artifact_unavailable))
            for row in await asyncio.gather(*futures):
                rows.append(row)
                ledger.checkpoint(run_id, "done-" + row["id"], row)
    order = {case.public.id: index for index, case in enumerate(cases)}
    rows.sort(key=lambda row: order[row["id"]])
    identity_verified = await identity_check() if identity_check is not None else None
    if identity_verified is False:
        for row in rows:
            if row["outcome"] != "blocked":
                row.update(outcome="undecidable", reason="model_identity_changed", dimensions={})
    report = {
        "run_id": run_id, "inputs": inputs, "resumed_from": resume, "ended_at": stamp(),
        "state": ("identity_changed" if identity_verified is False else
                  "finished" if len(rows) == len(cases) else "paused"),
        "wall_seconds": round(prior_seconds + monotonic() - started, 4), "resources": resources(samples),
        "coverage": coverage(cases), "rows": rows, "metrics": summarize(rows),
        "diagnostics": diagnostics(rows, evidence=evidence), "model_identity_rechecked": identity_verified,
    }
    ledger.finish(run_id, report, failed=report["state"] == "identity_changed")
    return report
