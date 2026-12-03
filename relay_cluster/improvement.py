"""Seed reviewable Laboratory proposals from a published aggregate receipt."""

from collections import Counter

from lab.propose import propose_improvements

from .shared import MEASURED, content_digest


def _category(number):
    if number in {23, 26, 27}:
        return "security_scope"
    if number in {21, 22}:
        return "retrieval_recall"
    if 11 <= number <= 15:
        return "software_correctness"
    if 16 <= number <= 20:
        return "tool_reliability"
    return "accuracy"


def investigate(shared, project, run, actor):
    evidence = shared.evaluation(project, run)
    body = evidence["body"]
    if body["evidence"] != MEASURED or body["dirty"]:
        return {"run": run, "eligible": False, "proposals": []}
    counts = Counter()
    for family, metrics in body["families"].items():
        misses = metrics["scored"] - metrics["passed"]
        if misses:
            counts[_category(int(family))] += misses
    bounded = body["outcomes"].get("timeout", 0) + body["outcomes"].get("budget", 0)
    if bounded:
        counts["resource_budget"] += bounded
    bottlenecks = [{"category": category, "count": count, "case_ids": []}
                   for category, count in sorted(counts.items(), key=lambda row: (-row[1], row[0]))]
    proposals = []
    for proposal in propose_improvements({"bottlenecks": bottlenecks})[:3]:
        key = "proposal-" + content_digest({"source": run, "proposal": proposal["id"]})[:32]
        note = {
            "kind": "hypothesis", "verification": "unverified", "title": proposal["id"],
            "body": "\n".join((proposal["hypothesis"], proposal["changes"], proposal["success_metric"],
                               *proposal["risks"], proposal["rollback"])),
            "scope": f"{proposal['area']} · {proposal['observations']} aggregate observations",
            "provenance": {"source": "dynamic-evaluation", "source_id": run, "digest": evidence["digest"],
                           "observed_at": body["ended_at"], "revision": body["revision"]},
        }
        record = shared.put_knowledge(project, key, note, 0, actor)
        proposals.append({"id": record["id"], **proposal})
    return {"run": run, "eligible": True, "proposals": proposals}
