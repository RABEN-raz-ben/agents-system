"""Read paired task results from completed private configuration studies."""

from hashlib import sha256
import json

from orchestration.improvement_policy import config_digest
from .config_experiments import PARAMETER, hypothesize
from .general import _summary
from .state import encoded, identity


def _bound(condition):
    if not condition:
        raise ValueError("Inconsistent laboratory learning receipt")


def _lesson(family, run, steps, note, candidate):
    setting = PARAMETER[family]
    binding = steps["candidate"][family]
    baseline, proposed = binding["baseline"], binding["candidate"]
    grade = steps["evaluate"][family]
    grade_id = identity({k: v for k, v in grade.items() if k != "evidence_sha256"})
    _bound(grade_id == grade["evidence_sha256"] == note["evaluations"][family]
           and grade["family"] == family and grade["dataset_sha256"] == run["dataset"]
           and grade["baseline_sha256"] == config_digest(baseline)
           and grade["candidate_sha256"] == candidate["id"] == config_digest(proposed)
           and _summary({"family": family, "evaluation": grade}) == candidate)
    reproduction = steps["reproduce"][family]
    hypothesis = hypothesize(family, reproduction)
    _bound(hypothesis == steps["hypothesis"][family] and reproduction["baseline_sha256"] == grade["baseline_sha256"])
    scores = {}
    for cohort in ("visible", "heldout", "mandatory", "private"):
        if cohort not in grade["metrics"]:
            continue
        metric = grade["metrics"][cohort]
        total, before, after = (metric[key] for key in ("total", "baseline_correct", "candidate_correct"))
        lost = len(grade["regressions"][cohort])
        _bound(all(type(count) is int for count in (total, before, after)) and 0 <= lost <= before <= total
               and before - lost <= after <= total)
        scores[cohort] = {"total": total, "baseline_correct": before, "candidate_correct": after,
                          "net_gain": after - before, "retained_correct": before - lost, "regressions": lost}
    controls = {key: grade["controls"][key] for key in ("baseline_passed", "candidate_passed", "total")}
    _bound(all(type(count) is int and 0 <= count <= controls["total"] for count in controls.values()))
    return {"family": family, "scope": "registered planner tasks", "verdict": candidate["verdict"],
            "decision": "candidate_for_review" if grade["passed"] else "retain_baseline",
            "setting": {"name": setting, "baseline": baseline[setting], "candidate": proposed[setting]},
            "probe_cause_hypothesis": hypothesis["cause"], "prediction": hypothesis["prediction"],
            "reproduced_probe_failures": len(hypothesis["observed_failures"]), "paired_results": scores,
            "controls": controls,
            "evidence": {"run_id": run["id"], "dataset_sha256": run["dataset"], "baseline_sha256": grade["baseline_sha256"],
                         "candidate_sha256": candidate["id"], "evaluation_sha256": grade_id,
                         "report_sha256": note["report_sha256"], "public_reproduction_sha256": identity(reproduction),
                         "observation_window_sha256": note["observation_window_sha256"], "sampled_outcomes": note["sampled"]}}


def verified_lessons(ledger, family=None, limit=20):
    """Return newest measured decisions. Aggregate scores never include cohort cases or project content."""
    if family is not None and (type(family) is not str or family not in PARAMETER):
        raise ValueError("Unknown experiment family")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Lesson limit must be between 1 and 100")
    records = ledger.db.execute(
        "SELECT l.run_id,l.verdict,l.note,d.source,q.envelope FROM learnings l JOIN runs r ON r.id=l.run_id "
        "JOIN datasets d ON d.digest=r.dataset LEFT JOIN requests q ON q.id=r.request_id AND q.run_id=r.id "
        "WHERE r.kind='general-improvement' AND r.status='completed' AND json_type(l.note, '$.evaluations')='object' "
        "AND (? IS NULL OR json_type(l.note, ?)='text') ORDER BY l.recorded_at DESC,l.id LIMIT ?",
        (family, f"$.evaluations.{family}", limit))
    lessons = []
    for row in records:
        run = ledger.inspect(row["run_id"])
        steps = {s["step"]: s["evidence"] for s in run["checkpoints"]}
        note = json.loads(row["note"])
        report = dict(run["result"])
        digest = report.pop("report_sha256")
        _bound(sha256((encoded(report) + "\n").encode()).hexdigest() == digest == note["report_sha256"]
               and steps["report"]["report_sha256"] == digest and row["verdict"] == report["verdict"]
               and sha256(row["source"]).hexdigest() == run["dataset"] == report["dataset_sha256"]
               and steps["compare"]["candidates"] == report["candidates"] and report["run_id"] == run["id"])
        window = {"version": 1, "rows": []}
        if run["request_id"]:
            _bound(row["envelope"] is not None)
            window = json.loads(row["envelope"])["observations"]
        _bound(identity(window) == note["observation_window_sha256"] and len(window["rows"]) == note["sampled"])
        for candidate in report["candidates"]:
            kind = candidate["kind"]
            if kind in PARAMETER and family in (None, kind):
                lessons.append(_lesson(kind, run, steps, note, candidate))
                if len(lessons) == limit:
                    return lessons
    return lessons
