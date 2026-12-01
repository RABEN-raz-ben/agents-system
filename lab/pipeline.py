"""Trusted coordination of measured experiments and review artifacts."""

from pathlib import Path

from .evaluation import (FIXTURE, compare, evaluate_controls, evaluate_models, grade_retrieval,
                         load_dataset, retrieval_inputs)
from .maintenance import run_maintenance, source_catalog
from .propose import analyze_failures, propose_improvements, refine_proposal
from .release import rehearse_release
from .state import encoded, identity, report_directory, write_artifact
from .workspace import draft_review, verify_retrieval

_RECIPE = "hebrew-niqqud-normalization"
_MARKER = b'STOPWORDS = frozenset('
_OLD_TOKENIZER = b'    for match in WORDS.finditer(text.casefold()):'
_MARKS = b'_HEBREW_MARKS = re.compile(r"[\\u0591-\\u05BD\\u05BF-\\u05C2\\u05C4\\u05C5\\u05C7]")\n'
_NEW_TOKENIZER = (b'    normalized = _HEBREW_MARKS.sub("", text.casefold())\n'
                  b'    for match in WORDS.finditer(normalized):')


def candidate_source(baseline, proposal):
    """Apply the reviewed recipe to exactly the legacy tokenizer and refuse source drift."""
    if (proposal.get("recipe") != _RECIPE or baseline.count(_MARKER) != 1 or baseline.count(_OLD_TOKENIZER) != 1
            or b"_HEBREW_MARKS" in baseline):
        raise ValueError("This proposal has no reviewed recipe for the pinned source")
    return baseline.replace(_MARKER, _MARKS + _MARKER).replace(_OLD_TOKENIZER, _NEW_TOKENIZER)


def _dataset(ledger, path):
    dataset = load_dataset(path)
    ledger.register_dataset(dataset.digest, dataset.version, Path(path or FIXTURE).read_bytes())
    return dataset


def _report(target, value):
    return write_artifact(target / "report.json", encoded(value) + "\n")


def _failure(ledger, run_id, target, error, *, engineering=False):
    # Candidate-controlled output and traces stay out of the trusted experiment history.
    outcome = {"verdict": "failed", "error": type(error).__name__, "publication": "local"}
    if engineering and getattr(error, "code", "") in {"model_unavailable", "sandbox_unavailable"}:
        outcome.update(verdict="blocked", reason=error.code)
    write_artifact(target / "failure.json", encoded(outcome) + "\n")
    ledger.finish(run_id, outcome, failed=True)


def _record_baseline(ledger, key, run, dataset, baseline):
    previous = ledger.champion(key)
    ledger.set_initial_champion(key, run, dataset, baseline)
    if previous is None:
        return None
    recorded = previous["evidence"]
    return {"run_id": previous["run_id"],
            "against_current_baseline": compare(recorded, baseline) if "cases" in recorded else None}


async def run_pilot(ledger, workspace, sandbox, *, dataset_path=None, request=None, critic=None,
                    timeout=25, rehearsal_state=None, version=None, maintenance_sources=(),
                    engineering_gateway=None, engineering_max_tokens=12000, engineering_timeout=90):
    dataset = _dataset(ledger, dataset_path)
    run_id = ledger.begin("improvement", dataset=dataset.digest, request=request["id"] if request else None,
                          inputs={"base": workspace.commit, "image": sandbox.image, "sandbox_timeout_seconds": timeout,
                                  "failure_signals": request.get("failure_signals", {}) if request else {}})
    with report_directory(ledger.home, run_id) as target:
        try:
            if engineering_gateway is not None:
                from .engineering_candidates import GOALS, engineering_runtime, generate_candidate
                engineering_runtime(engineering_gateway, sandbox)
            source = workspace.baseline()
            training = verify_retrieval(sandbox, source, retrieval_inputs(dataset, split="visible"), timeout=timeout)
            visible = grade_retrieval(dataset, training["rankings"], split="visible")
            analysis = analyze_failures(visible["cases"],
                                        operational_counts=request.get("failure_signals", {}) if request else None)
            proposals = propose_improvements(analysis)
            if engineering_gateway is None:
                proposal = next((item for item in proposals if item["recipe"] == _RECIPE), None)
            else:
                proposal = next((item for item in proposals if item["area"] == "memory" and item["category"] in GOALS), None)
            ledger.checkpoint(run_id, "failure-analysis", {"visible": visible, "analysis": analysis,
                                                           "proposals": proposals})
            if proposal is None:
                raise ValueError("The benchmark did not reproduce the reviewed candidate weakness")
            if critic is not None:
                proposal = await refine_proposal(proposal, **critic)
            research = await run_maintenance(maintenance_sources)
            ledger.checkpoint(run_id, "hypothesis", {"proposal": proposal, "sources": research})
            generation = {"method": "reviewed_recipe", "recipe": _RECIPE}
            if engineering_gateway is None:
                replacement = candidate_source(source, proposal)
            else:
                generated = await generate_candidate(workspace, sandbox, engineering_gateway, category=proposal["category"],
                                                     max_tokens=engineering_max_tokens, timeout=engineering_timeout)
                replacement, generation = generated.source, generated.evidence
                ledger.checkpoint(run_id, "engineering-generation", generation)
            with workspace.prepare(replacement) as candidate:
                patch_sha = write_artifact(target / "candidate.patch", candidate.patch)
                ledger.checkpoint(run_id, "candidate", candidate.receipt())
                observations = retrieval_inputs(dataset)
                baseline = verify_retrieval(sandbox, candidate.baseline_source, observations, timeout=timeout)
                challenger = verify_retrieval(sandbox, candidate.candidate_source, observations, timeout=timeout)
                before = grade_retrieval(dataset, baseline["rankings"])
                after = grade_retrieval(dataset, challenger["rankings"])
                comparison = compare(before, after)
                controls = await evaluate_controls(dataset)
                measured = generation.get("runtime") != "simulated_fixture" and generation.get("model_source") != "deterministic_fixture"
                historical = (_record_baseline(ledger, f"retrieval/{dataset.digest}/{candidate.base_commit}",
                                               run_id, dataset.digest, before) if measured else None)
                qualified = measured and comparison["improved"] and controls["metrics"]["correct"] == controls["metrics"]["cases"]
                benchmark = {"dataset_digest": dataset.digest, "baseline": before, "challenger": after,
                             "comparison": comparison, "trusted_controls": controls,
                             "execution": {"image": sandbox.image, "baseline_ms": baseline["duration_ms"],
                                           "challenger_ms": challenger["duration_ms"],
                                           "network": "fixture" if generation.get("runtime") == "simulated_fixture" else "disabled"},
                             "generation": generation,
                             "qualified_for_review": qualified, "historical_baseline": historical}
                evidence_sha = write_artifact(target / "evaluation.json", encoded(benchmark) + "\n")
                ledger.checkpoint(run_id, "verification", {"sha256": evidence_sha, "comparison": comparison,
                                                          "controls": controls["metrics"]})
                review = {"dataset": dataset.digest, "evaluation_sha256": evidence_sha, "comparison": comparison,
                          "generation": generation,
                          "controls": controls["metrics"], "proposal": proposal, "qualified": qualified}
                review_sha = write_artifact(target / "PR.md", draft_review(candidate, review, generated=engineering_gateway is not None))
                release = None
                if rehearsal_state is not None:
                    release = rehearse_release(rehearsal_state, target / "release", version=version,
                                               candidate=candidate, evaluation_sha256=evidence_sha,
                                               qualified=qualified)
                    ledger.checkpoint(run_id, "release-rehearsal", release)
                verdict = "qualified_for_review" if qualified else "regressed" if comparison["regressions"] else "inconclusive"
                report = {"run_id": run_id, "verdict": verdict, "problem": proposal["problem"], "analysis": analysis,
                          "hypothesis": proposal["hypothesis"], "changes": proposal["changes"],
                          "expected_benefit": proposal["success_metric"], "risks": proposal["risks"],
                          "rollback": proposal["rollback"], "sources": proposal["references"],
                          "comparison": comparison, "baseline": before["metrics"], "candidate": after["metrics"],
                          "verified_controls": controls["metrics"], "historical_baseline": historical,
                          "release": release, "publication": "local_draft", "generation": generation,
                          "artifacts": {"candidate.patch": patch_sha, "evaluation.json": evidence_sha, "PR.md": review_sha}}
                report_digest = _report(target, report)
                note = {"hypothesis": proposal["id"], "comparison": comparison,
                        "evidence_sha256": evidence_sha, "report_sha256": report_digest}
                ledger.finish(run_id, dict(report, report_sha256=report_digest), learning=(verdict, note) if measured else None)
                return {"run_id": run_id, "verdict": verdict, "report": str(target / "report.json")}
        except Exception as error:
            _failure(ledger, run_id, target, error, engineering=engineering_gateway is not None)
            raise


async def run_model_comparison(ledger, configs, *, dataset_path=None, request=None, **options):
    dataset = _dataset(ledger, dataset_path)
    run_id = ledger.begin("model-evaluation", dataset=dataset.digest, request=request["id"] if request else None,
                          inputs={"configs": configs, "max_tokens_per_arm": options["max_tokens"],
                                  "timeout_per_arm": options["timeout"]})
    with report_directory(ledger.home, run_id) as target:
        try:
            outcome = await evaluate_models(dataset, configs, **options)
            outcome["analysis"] = []
            for report in outcome["reports"]:
                if report.get("blocked_reason"):
                    continue
                analysis = analyze_failures([dict(row, simulated=report["simulated"]) for row in report["cases"]])
                outcome["analysis"].append({"configuration": report["config"], "findings": analysis,
                                            "proposals": propose_improvements(analysis)})
            baseline = outcome["reports"][0]
            blocked = next((r.get("blocked_reason") or "incomplete_local_arm" for r in outcome["reports"]
                            if r.get("blocked_reason") or r["evidence"] == "local_model"
                            and r["metrics"]["completed"] != r["metrics"]["cases"]), None)
            if not blocked and baseline["evidence"] == "local_model":
                key = identity([dataset.digest, baseline["config"], baseline["budget"],
                                baseline["model_identities"], options.get("url")])
                outcome["historical_baseline"] = _record_baseline(ledger, f"model/{key}", run_id, dataset.digest, baseline)
            digest = _report(target, outcome)
            ledger.checkpoint(run_id, "verification", {"sha256": digest, "comparison": outcome["comparison"]})
            comparison = outcome["comparison"] or {}
            verdict = ("blocked" if blocked else "measured_gain" if comparison.get("improved") else
                       "regressed" if comparison.get("regressions") else "inconclusive")
            learning = None if blocked else (verdict, {"comparison": comparison, "evidence_sha256": digest})
            ledger.finish(run_id, {"verdict": verdict, "reason": blocked, "report_sha256": digest,
                                   "comparison": comparison}, learning=learning)
            return {"run_id": run_id, "verdict": verdict, "reason": blocked, "report": str(target / "report.json")}
        except Exception as error:
            _failure(ledger, run_id, target, error)
            raise


async def run_controls(ledger, *, dataset_path=None, request=None):
    dataset = _dataset(ledger, dataset_path)
    run_id = ledger.begin("code-quality", dataset=dataset.digest, request=request["id"] if request else None)
    with report_directory(ledger.home, run_id) as target:
        try:
            checks = await evaluate_controls(dataset)
            analysis = analyze_failures(checks["cases"], operational_counts=request.get("failure_signals", {}) if request else None)
            digest = _report(target, {"controls": checks, "analysis": analysis, "proposals": propose_improvements(analysis)})
            verdict = "verified" if checks["metrics"]["correct"] == checks["metrics"]["cases"] else "unverified"
            ledger.learn(run_id, verdict, {"evidence_sha256": digest, "metrics": checks["metrics"]})
            ledger.finish(run_id, {"verdict": verdict, "report_sha256": digest, "metrics": checks["metrics"]})
            return {"run_id": run_id, "verdict": verdict, "report": str(target / "report.json")}
        except Exception as error:
            _failure(ledger, run_id, target, error)
            raise


async def monitor(ledger, profile, sources, *, request=None, assessment=None):
    kind = {"model-discovery": "model", "tool-discovery": "tool", "dependency-advisories": "advisory"}[profile]
    permitted = {entry["id"] for entry in source_catalog() if entry["kind"] == kind}
    if request is None and any(source not in permitted for source in sources):
        raise ValueError("Each approved source must match the selected maintenance profile")
    selected = [source for source in sources if source in permitted]
    previous = next((ledger.inspect(row["id"])["result"]["snapshot"] for row in ledger.history()
                     if row["kind"] == profile and row["status"] == "completed"), None)
    run_id = ledger.begin(profile, request=request["id"] if request else None, inputs={"sources": selected})
    with report_directory(ledger.home, run_id) as target:
        try:
            outcome = await run_maintenance(selected, previous=previous)
            if assessment is not None:
                from .research_assessment import assess_research
                outcome["assessment"] = assess_research(outcome, **assessment)
            digest = _report(target, outcome)
            ledger.finish(run_id, {"report_sha256": digest, "snapshot": outcome})
            return {"run_id": run_id, "mode": outcome["mode"], "report": str(target / "report.json")}
        except Exception as error:
            _failure(ledger, run_id, target, error)
            raise
