"""Exercise the private lab CLI, reproduce two candidates and rehearse each exact release."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from agents import AgentRegistry
from lab.config_experiments import execute_plan, visible_cases
from scripts.validation_evidence import revision, write_receipt


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def exercise(home):
    def cli(*args, approval=None, deny=False):
        status = subprocess.run([sys.executable, "-m", "lab", "--home", str(home), *args],
                                input=approval, capture_output=True, text=True, timeout=125)
        require((status.returncode != 0) == deny, "unexpected_cli_outcome_" + args[0])
        return None if deny else json.loads(status.stdout)

    def observed(family, config):
        registry = AgentRegistry.load()
        correct = 0
        for row in visible_cases(family):
            plan = execute_plan(family, row["goal"], config, registry)
            result = plan.mode if family == "workflow" else plan.nodes[0].agent
            correct += result == row["expected"]
        return correct

    run = cli("investigate")
    start = cli("config-status")
    require(start["generation"] == 0 and start["version"] == "incumbent", "stage_not_fresh")
    detail = cli("status", "--run", run["run_id"])
    steps = {entry["step"]: entry["evidence"] for entry in detail["checkpoints"]}
    require(set(steps) == {"observe","reproduce","hypothesis","candidate","evaluate","compare","report","request-review"},
            "cycle_incomplete")
    require({item["kind"] for item in run["candidates"]} == {"workflow", "routing"}, "missing_distinct_candidate")
    results = {}
    for index, candidate in enumerate(run["candidates"], 1):
        family, key = candidate["kind"], candidate["id"]
        measurements = steps["evaluate"][family]
        require(steps["reproduce"][family]["metrics"]["reproduced_failures"] > 0, "no_reproducible_failure")
        opts = ["--run", run["run_id"], "--candidate", key, "--version", f"13.0.{index}"]
        results[family] = {**candidate, "reproduction": steps["reproduce"][family]["metrics"],
                           "metrics": measurements["metrics"], "controls": measurements["controls"],
                           "evidence_sha256": measurements["evidence_sha256"]}
        if family == "workflow":
            require(candidate["verdict"] == "regressed" and candidate["regressions"] >= 1,
                    "mandatory_regression_not_rejected")
            cli("review-config", *opts, deny=True)
            require(cli("config-status") == start, "rejected_candidate_changed_stage")
            results[family]["staging_denied"] = True
            continue
        require(candidate["verdict"] == "qualified_for_review" and
                0 <= candidate["baseline"] < candidate["candidate"] <= candidate["cohort"]
                and candidate["regressions"] == 0, "independent_gain_required")
        review = cli("review-config", *opts)
        cli("stage-config", *opts, "--approval-stdin", approval="unreviewed", deny=True)
        cli("stage-config", *opts, "--approval-stdin", approval=review["approval"])
        staged = cli("config-status")
        require(staged["config_sha256"] == key and staged["generation"] == 1, "wrong_staged_revision")
        staged_score = observed(family, staged["config"])
        cli("stage-config", *opts, "--approval-stdin", approval=review["approval"], deny=True)
        cli("stage-config", *opts, "--rollback", "--approval-stdin", approval=review["approval"], deny=True)
        rollback = cli("review-config", *opts, "--rollback")
        cli("stage-config", *opts, "--rollback", "--approval-stdin", approval=rollback["approval"])
        restored = cli("config-status")
        restored_score = observed(family, restored["config"])
        require(restored["config"] == start["config"] and restored["config_sha256"] == start["config_sha256"]
                and restored["generation"] == 2 and restored_score < staged_score, "rollback_not_demonstrated")
        results[family].update(stage_visible_correct=staged_score, rollback_visible_correct=restored_score,
                               rollback_exact=True, approval_replay_denied=True)
    require(len(cli("status","--champions")) == 2 and len(cli("status","--learnings")) == 1, "missing_history")
    return {"dataset_sha256": run["dataset_sha256"], "candidates": results, "stage_transitions": 2,
            "public_probes": True, "production_changes": 0, "external_requests": 0, "inference_calls": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    sha, dirty = revision()
    receipt = {"suite": "general-improvement", "commit_sha": sha, "dirty_before": dirty,
               "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "environment": {"system": platform.system(), "architecture": platform.machine(), "python":platform.python_version()},
               "command": ["python","-m","scripts.accept_general_lab","--output","output/validation/general-improvement.json"],
               "provider": "deterministic Relay planner and specialist registry, no model or provider transport",
               "approval_scope": "Codex exercised review on a temporary lab stage only"}
    try:
        with tempfile.TemporaryDirectory() as home:
            receipt.update(exercise(Path(home)), status="VERIFIED")
    except (ValueError, OSError, subprocess.SubprocessError, KeyError) as error:
        receipt.update(status="FAILED", error=type(error).__name__)
        print(str(error), file=sys.stderr)
    receipt["dirty_after"] = revision()[1]
    write_receipt(args.output, receipt)
    return 0 if receipt["status"] == "VERIFIED" else 1


if __name__ == "__main__":
    sys.exit(main())
