"""Coordinate measured configuration experiments in the operator's private laboratory."""

from hashlib import sha256
import json
from pathlib import Path
import re
import resource
import subprocess
import sys
from time import monotonic

from automation.lab_intents import DEFAULT_LIMITS, effective_limits, validate_limits, validated
from tools.engineering_skills import skill_pin

from .config_experiments import evaluation_manifest
from .config_worker import LIMIT_UNAVAILABLE
from .observations import analyze_observations
from .state import encoded, report_directory, write_artifact
from orchestration.improvement_policy import DEFAULT_CONFIG, config_digest


ROOT = Path(__file__).resolve().parents[1]


def _families(request, observations, limit):
    if request is None:
        return ["workflow", "routing"][:limit]
    # Operational symptoms select investigations. Synthetic replay cannot establish the cause
    # of an opaque production incident. Unrelated incidents are retained for manual review.
    signals = [s for row in observations["rows"]
                  if row["provenance"] != "simulated" for s in row["signals"]]
    eligible = []
    if "invalid_plan" in signals:
        eligible.append("workflow")
    if "invalid_plan" in signals or "tool_call_rejected" in signals:
        eligible.append("routing")
    return eligible[:limit]


def _cpu_used():
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    return used.ru_utime + used.ru_stime


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Experiment wall allowance expired")
    return remaining


def _worker(mode, job, deadline, cpu_deadline):
    remaining = _remaining(deadline)
    cpu_seconds = cpu_deadline - _cpu_used()
    if cpu_seconds <= 0:
        raise TimeoutError("Experiment allowance expired")
    try:
        result = subprocess.run([sys.executable, "-B", "-m", "lab.config_worker", mode, str(min(60, cpu_seconds))],
                                cwd=ROOT, env={"PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
                                input=encoded(job), capture_output=True, text=True, timeout=remaining, check=False)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("Experiment wall allowance expired") from error
    if result.returncode < 0:
        raise RuntimeError("Isolated evaluator exceeded its resource limit")
    if result.returncode == LIMIT_UNAVAILABLE:
        raise RuntimeError("Isolated evaluator requires a kernel-enforced 512 MiB address-space limit. "
                           "Run the laboratory on a Linux worker that supports RLIMIT_AS.")
    if result.returncode or len(result.stdout.encode()) > 1_500_000:
        raise RuntimeError("Isolated evaluator did not complete")
    return json.loads(result.stdout)


def _summary(trial):
    grade = trial["evaluation"]
    observed = grade["metrics"]["heldout"]
    regressions = sum(len(group) for group in grade["regressions"].values())
    verdict = "qualified_for_review" if grade["passed"] else "regressed" if regressions else "inconclusive"
    return {"id": grade["candidate_sha256"], "kind": trial["family"], "verdict": verdict,
            "baseline": observed["baseline_correct"], "candidate": observed["candidate_correct"],
            "cohort": observed["total"], "regressions": regressions}


def run_general(ledger, *, request=None, limits=None, heldout_path=None, research=None, started=None):
    started = monotonic() if started is None else started
    if request is not None:
        request = validated(request)
        if request["profile"] != "controlled-improvement":
            raise ValueError("A reviewed controlled improvement request is required")
    limits = validate_limits(DEFAULT_LIMITS if limits is None else limits)
    if request:
        limits = effective_limits(request["limits"], limits)
    skill = skill_pin("controlled-self-improvement")
    observations = request["observations"] if request else {"version": 1, "rows": []}
    analysis = analyze_observations(observations)
    families = _families(request, observations, limits["max_candidates"])
    manifest = evaluation_manifest(heldout_path=heldout_path)
    digest = sha256(manifest).hexdigest()
    ledger.register_dataset(digest, "config-evaluation-v1", manifest)
    run = ledger.begin("general-improvement", dataset=digest, request=request["id"] if request else None,
                       inputs={"skill": skill, "limits": limits, "families": families, "scope": "project" if request else "public-probes"})
    with report_directory(ledger.home, run) as directory:
        try:
            research = research or {"mode": "offline", "feeds": []}
            ledger.checkpoint(run, "observe", {"triage": analysis, "families": families, "research": research})
            deadline = started + limits["wall_seconds"]
            _remaining(deadline)
            cpu_deadline = _cpu_used() + limits["cpu_seconds"]
            trials = _worker("generate", {"families": families}, deadline, cpu_deadline) if families else []
            ledger.checkpoint(run, "reproduce", {t["family"]: t["reproduction"] for t in trials})
            ledger.checkpoint(run, "hypothesis", {t["family"]: t["hypothesis"] for t in trials if "hypothesis" in t})
            proposed = {t["family"]: t["config"] for t in trials if "config" in t}
            ledger.checkpoint(run, "candidate", {family: {"baseline": dict(DEFAULT_CONFIG), "candidate": config}
                                                  for family, config in proposed.items()})
            # The generator exits before the parent sends the held-out cohort to a fresh grader.
            grades = _worker("grade", {"candidates": proposed, "manifest": manifest.decode()},
                             deadline, cpu_deadline) if proposed else {}
            if set(grades) != set(proposed):
                raise ValueError("Incomplete candidate comparison")
            evaluated = []
            for trial in trials:
                family = trial["family"]
                if family not in grades:
                    continue
                grade = grades[family]
                if (grade["dataset_sha256"] != digest or grade["baseline_sha256"] != config_digest(DEFAULT_CONFIG)
                        or grade["candidate_sha256"] != config_digest(trial["config"])):
                    raise ValueError("Experiment evidence differs from the frozen trial")
                evaluated.append(dict(trial, evaluation=grade))
            ledger.checkpoint(run, "evaluate", grades)
            _remaining(deadline)
            candidates = [_summary(t) for t in evaluated]
            champions = [
                (f"config/{c['kind']}/{digest}/{config_digest(DEFAULT_CONFIG)}", digest,
                 {"baseline_sha256": config_digest(DEFAULT_CONFIG), "correct": c["baseline"], "cohort": c["cohort"]})
                for c in candidates
            ]
            ledger.checkpoint(run, "compare", {"candidates": candidates})
            qualified = [c["id"] for c in candidates if c["verdict"] == "qualified_for_review"]
            verdict = "qualified_for_review" if qualified else "regressed" if any(
                c["verdict"] == "regressed" for c in candidates) else "inconclusive"
            report = {"skill": skill, "run_id": run, "dataset_sha256": digest, "verdict": verdict, "candidates": candidates,
                      "publication": "private_lab", "scope": "registered planning and specialist routing probes",
                      "unmapped_incidents": bool(observations["rows"] and not families),
                      "research": {"sources": {f["id"]: f["status"] for f in research["feeds"]},
                                   "withheld": research.get("withheld_sources", []),
                                   "assessments": len(research.get("assessment", {}).get("rows", []))}}
            report_digest = write_artifact(directory / "report.json", encoded(report) + "\n")
            ledger.checkpoint(run, "report", {"report_sha256": report_digest})
            if qualified:
                ledger.checkpoint(run, "request-review", {"pending": qualified, "deployment": False})
            reproduced = sum(t["reproduction"]["metrics"]["reproduced_failures"] for t in trials)
            outcome = dict(report, report_sha256=report_digest)
            # A complete learning and its terminal evidence must survive a restart together.
            note = {"evaluations": {family: g["evidence_sha256"] for family, g in grades.items()},
                    "observation_window_sha256": sha256(encoded(observations).encode()).hexdigest(),
                    "sampled": len(observations["rows"]), "qualified": len(qualified), "rejected": len(candidates) - len(qualified),
                    "reproduced": reproduced, "report_sha256": report_digest}
            _remaining(deadline)
            ledger.finish(run, outcome, learning=(verdict, note) if evaluated else None, champions=champions)
            return outcome
        except Exception as error:
            ledger.finish(run, {"verdict": "failed", "error": type(error).__name__}, failed=True)
            raise


def verified_config_candidate(ledger, run_id, candidate_id):
    """Load an exact qualifying record and its frozen evaluator inputs for independent regrading."""
    if (not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id)
            or not isinstance(candidate_id, str) or not re.fullmatch(r"[a-f0-9]{64}", candidate_id)):
        raise ValueError("Invalid configuration evidence reference")
    run = ledger.inspect(run_id)
    if run["kind"] != "general-improvement" or run["status"] != "completed":
        raise ValueError("A completed configuration comparison is required")
    pin = run["inputs"].get("skill")
    if pin is not None and (pin != run["result"].get("skill") or pin != skill_pin("controlled-self-improvement")):
        raise ValueError("The improvement skill changed. Repeat the comparison before staging.")
    steps = {s["step"]: s["evidence"] for s in run["checkpoints"]}
    candidates = [c for c in run["result"]["candidates"] if c["id"] == candidate_id and c["verdict"] == "qualified_for_review"]
    if len(candidates) != 1 or candidate_id not in steps.get("request-review", {}).get("pending", []):
        raise ValueError("Candidate did not qualify for review")
    family = candidates[0]["kind"]
    binding = steps["candidate"][family]
    grade = steps["evaluate"][family]
    manifest = ledger.db.execute("SELECT source FROM datasets WHERE digest=?", (run["dataset"],)).fetchone()[0]
    if (not grade["passed"] or grade["family"] != family or sha256(manifest).hexdigest() != run["dataset"]
            or grade["dataset_sha256"] != run["dataset"] or grade["candidate_sha256"] != candidate_id
            or config_digest(binding["candidate"]) != candidate_id or config_digest(binding["baseline"]) != grade["baseline_sha256"]
            or _summary({"family": family, "evaluation": grade}) != candidates[0]):
        raise ValueError("Configuration does not match its frozen comparison")
    return {**binding, "family": family, "evaluation": grade, "manifest": manifest}
