"""Explicit, bounded transport of reviewed SQLite and Laboratory records."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

import httpx

from lab.state import LabLedger, private_directory
from memory.conversations import PROJECT_ID
from strategy_contract import EVALUATION_MODES
from .client import coordinator_origin
from .shared import (
    ID, MEASURED, REVISION, RUN_ID, SCORED, SHA256, SharedConflict, SYNTHETIC,
    _int, _match, canonical, content_digest, validate_knowledge, validate_receipt,
)


MAX_OUTBOX = 300
MAX_EVENT_BYTES = 16_384


def project_dynamic_receipt(report, *, node=None):
    """Select counts and execution identity from a public dynamic suite, never a raw result."""
    if type(report) is not dict or report.get("state") != "finished":
        raise ValueError("Only finished dynamic evaluations can be exported")
    try:
        inputs = report["inputs"]
        evidence = inputs["evidence"]
        identity = report["model_identity_rechecked"]
        if evidence not in (SYNTHETIC, MEASURED) or (evidence == MEASURED and identity is not True):
            raise ValueError("Protected or unverified evaluation cannot be exported")
        limits = inputs["constraints"]
        if limits.get("public_network") is not False or not _int(limits.get("external_spend_usd"), 0, 0):
            raise ValueError("Only bounded local evaluations can be exported")
        config = inputs["config"]
        host, resources = inputs["host"], report["resources"]
        hardware = {
            "system": host["system"] if host["system"] in ("Darwin", "Linux", "Windows") else "Other",
            "machine": host["machine"] if host["machine"] in ("aarch64", "arm64", "x86_64", "AMD64") else "Other",
            "cpus": resources.get("logical_cpus"),
            "ram_mib": resources.get("system_ram_total_mib"),
        }
        # Existing monitors may use rounded floats. Retain only integer-granularity capacity.
        for key in ("cpus", "ram_mib"):
            value = hardware[key]
            hardware[key] = int(value) if type(value) in (float, int) and 1 <= value <= 16_777_216 else None
        rows = report["rows"]
        if type(rows) is not list or not 1 <= len(rows) <= 300:
            raise ValueError("Invalid public dynamic evaluation rows")
        outcomes = Counter()
        families = defaultdict(lambda: {"sample": 0, "scored": 0, "passed": 0})
        calls = measured_tokens = 0
        for row in rows:
            outcome = row["outcome"]
            family = families[str(row["family"])]
            outcomes[outcome] += 1
            family["sample"] += 1
            family["scored"] += outcome in SCORED
            family["passed"] += outcome == "pass"
            calls += row["calls"]
            measured_tokens += row["tokens"]
        receipt = {
            "id": report["run_id"], "revision": inputs["revision"]["sha"], "dirty": inputs["revision"]["dirty"],
            "generator": inputs["generator"], "evaluator": inputs["evaluator"], "cohort": inputs["cohort"],
            "evidence": evidence, "node": node, "ended_at": report["ended_at"],
            "mode": config["mode"], "model": config.get("model"), "model_digest": config.get("digest"),
            "budget": {key: inputs["budget"][key] for key in
                       ("seconds", "case_seconds", "tokens", "case_tokens", "parallel", "cost_usd")},
            "constraints": {key: inputs["constraints"].get(key) for key in ("artifact_image", "artifact_engine")},
            "hardware": hardware, "outcomes": dict(outcomes), "families": dict(families),
            "calls": calls, "tokens": measured_tokens, "wall_ms": round(1000 * report["wall_seconds"]),
        }
        if "strategy" in config:
            receipt["strategy"] = {"version": 1, "mode": config["mode"], "settings": config["strategy"]}
            observed = (row.get("execution", {}).get("mode") for row in rows)
            receipt["observed_modes"] = dict(Counter(mode for mode in observed if mode in EVALUATION_MODES))
    except (KeyError, TypeError, OverflowError):
        raise ValueError("Malformed local evaluation evidence") from None
    return validate_receipt(receipt)


def project_ledger_receipt(ledger, run_id, *, node=None):
    if not _match(run_id, RUN_ID):
        raise ValueError("Invalid local evaluation ID")
    item = ledger.inspect(run_id)
    if (item["kind"] != "dynamic-evaluation" or item["status"] != "completed" or not item["result"]
            or item["result"]["run_id"] != run_id):
        raise ValueError("Local run is not an eligible Dynamic Evaluation")
    return project_dynamic_receipt(item["result"], node=node)


def project_local_note(database, source_project, item_id):
    """Read only the specific record an operator selected for transfer."""
    if not _match(item_id, RUN_ID) or not _match(source_project, PROJECT_ID):
        raise ValueError("Choose a source note and project")
    with closing(sqlite3.connect(Path(database).resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema=OFF")
        row = conn.execute(
            "SELECT id,title,content,updated_at FROM notes WHERE id=? AND project=? AND scope='shared' "
            "AND kind IN ('note','document')",
            (item_id, source_project),
        ).fetchone()
    if not row:
        raise KeyError("Selected shared local note was not found")
    record = {
        "kind": "observation", "verification": "unverified", "title": row["title"], "body": row["content"],
        "scope": "Reviewed local project note", "provenance": {
            "source": "sqlite-note", "source_id": row["id"], "digest": content_digest(dict(row)),
            "observed_at": row["updated_at"], "revision": None,
        },
    }
    return validate_knowledge(record)


def project_lab_lesson(ledger, run_id, family, revision=None):
    """Revalidate the specific candidate in its private ledger before projecting a public lesson."""
    from lab.config_experiments import PARAMETER
    from lab.lessons import verified_lessons
    from orchestration.improvement_policy import BOUNDS

    if not _match(run_id, RUN_ID) or type(family) is not str or family not in PARAMETER:
        raise ValueError("Choose an exact laboratory study and family")
    item = ledger.inspect(run_id)
    if item["kind"] != "general-improvement" or item["status"] != "completed":
        raise ValueError("Lesson must come from a completed configuration study")
    pinned = item["inputs"].get("revision")
    if type(pinned) is dict:
        if pinned.get("dirty") is not False:
            raise ValueError("Cannot pin a lesson to a dirty experiment")
        pinned = pinned.get("sha")
    if pinned and revision and pinned != revision:
        raise ValueError("Supplied revision differs from the study")
    selected = pinned or revision
    if not _match(selected, REVISION):
        raise ValueError("Supply an exact study revision for legacy ledgers")
    # Existing verification checks the report, configuration digests, controls and replay evidence.
    selected_lesson = next((value for value in verified_lessons(ledger, family, limit=100)
                            if value["evidence"]["run_id"] == run_id), None)
    if not selected_lesson or selected_lesson["decision"] != "candidate_for_review":
        raise ValueError("Study did not yield a verified candidate lesson")
    metric = selected_lesson["paired_results"]["visible"]
    setting = selected_lesson["setting"]
    parameter = PARAMETER[family]
    low, high = BOUNDS[parameter]
    visible = {key: metric[key] for key in ("total", "baseline_correct", "candidate_correct")}
    if (setting["name"] != parameter
            or any(not _int(setting[key], low, high) for key in ("baseline", "candidate"))
            or any(not _int(value, 0, 10_000) for value in visible.values())
            or not 0 <= visible["baseline_correct"] <= visible["candidate_correct"] <= visible["total"]):
        raise ValueError("Unrecognized lesson evidence or configuration")
    setting = {key: setting[key] for key in ("name", "baseline", "candidate")}
    measured = {"family": family, "visible": visible, "setting": setting, "revision": selected}
    body = (f"Registered {family} experiment changed {setting['name']} from {setting['baseline']} "
            f"to {setting['candidate']}. Visible checks passed {visible['baseline_correct']}/{visible['total']} "
            f"before and {visible['candidate_correct']}/{visible['total']} after. Candidate qualified for operator review.")
    return validate_knowledge({
        "kind": "lesson", "verification": "verified",
        "title": f"Reviewed Relay {family} experiment", "body": body,
        "scope": "Registered planner probes; legacy revision supplied by reviewer" if not pinned else "Registered planner probes",
        "provenance": {"source": "lab-lesson", "source_id": run_id, "digest": content_digest(measured),
                       "observed_at": item["completed_at"], "revision": selected},
    })


def project_strategy_lesson(ledger, run_id, *, node=None):
    """Reopen and regrade a registered experiment before sharing a scoped lesson."""
    from lab.dynamic.strategy import EXPERIMENT_KIND, POLICY_VERSION, assess, complete_evaluation

    if not _match(run_id, RUN_ID):
        raise ValueError("Choose an exact strategy experiment")
    item = ledger.inspect(run_id)
    plan, saved = item["inputs"], item["result"]
    if (item["kind"] != EXPERIMENT_KIND or item["status"] != "completed"
            or type(plan) is not dict or type(saved) is not dict
            or saved.get("plan") != plan or plan.get("version") != POLICY_VERSION or saved.get("state") != "reviewable"):
        raise ValueError("Strategy experiment did not qualify for review")
    checkpoints = {step["step"]: step["evidence"] for step in item["checkpoints"]}
    stages = ("development", "fresh", "regressions")
    pairs = []
    receipts = {}
    for stage in stages:
        queue = plan["queues"][stage]
        runs = []
        receipts[stage] = []
        for arm in ("baseline", "candidate"):
            step = checkpoints.get(f"{stage}-{arm}", {})
            if step.get("state") != "finished" or not _match(step.get("run_id"), RUN_ID):
                raise ValueError("Missing completed preregistered strategy arm")
            run = complete_evaluation(ledger, step["run_id"])
            inputs = run["inputs"]
            expected = {"cohort": queue["public_cohort"], "seed": queue["seed"], "profile": queue["profile"],
                        "config": plan["variants"][arm], "constraints": plan["constraints"],
                        "budget": plan["budget_per_arm"], "revision": plan["revision"]}
            if run["run_id"] != step["run_id"] or any(inputs.get(key) != value for key, value in expected.items()):
                raise ValueError("Experiment evidence differs from the registered strategy arm")
            runs.append(run)
            receipts[stage].append(project_dynamic_receipt(run, node=node))
        pairs.append(runs)
    result = assess(*pairs)
    if result["state"] != "reviewable" or result["reason"] != saved.get("reason"):
        raise ValueError("Regraded experiment did not confirm the review result")

    base, candidate = receipts["development"]
    hardware = candidate["hardware"]
    scope = f'{candidate["model"]} on {hardware["system"]}/{hardware["machine"]}'
    if hardware["ram_mib"] is not None:
        scope += f' with {hardware["ram_mib"]} MiB RAM'
    lines = [
        f'Incumbent and candidate settings {canonical([base["strategy"], candidate["strategy"]])}',
        f'Model weights {candidate["model_digest"]}',
        f'The evaluation found {result["reason"].replace("_", " ")}. Adoption requires operator approval.',
    ]
    for stage, report in result["comparisons"].items():
        before, after = receipts[stage]
        lines.append(f'{stage.capitalize()} had {report["paired"]} pairs, {len(report["gains"])} gains and '
                     f'{len(report["regressions"])} regressions. The evaluation IDs are {before["id"]} and {after["id"]}.')
    proof = {"experiment": run_id, "version": POLICY_VERSION, "arms": receipts, "reason": result["reason"]}
    return validate_knowledge({
        "kind": "lesson", "verification": "verified", "title": "Reviewed Relay strategy experiment",
        "body": "\n".join(lines), "scope": scope,
        "provenance": {"source": "lab-lesson", "source_id": run_id, "digest": content_digest(proof),
                       "observed_at": item["completed_at"], "revision": candidate["revision"]},
    })


class TransferUnavailable(RuntimeError):
    """No durable remote acknowledgement was observed."""


class TransferRejected(ValueError):
    """The coordinator denied or rejected an operation."""


class AdminTransfer:
    """TLS-verified import into fixed coordinator admin endpoints."""

    def __init__(self, origin, token, *, transport=None):
        if not isinstance(token, str) or not 24 <= len(token) <= 256 or not token.isascii() or any(ord(char) < 33 for char in token):
            raise ValueError("A coordinator administrator credential is required")
        self.client = httpx.Client(
            base_url=coordinator_origin(origin), trust_env=False, follow_redirects=False, verify=True, timeout=5,
            headers={"Authorization": "Bearer " + token, "Accept-Encoding": "identity"},
            transport=transport,
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.client.close()

    def __call__(self, operation):
        validate_operation(operation)
        base = "/api/cluster/projects/" + operation["project"]
        if operation["kind"] == "evaluation":
            path = base + "/evaluations"
            payload = {"receipt": operation["record"]}
        else:
            path = base + "/knowledge/" + operation["item"]
            payload = {"record": operation["record"], "expected_version": operation["expected_version"]}
        try:
            with self.client.stream("POST", path, json=payload) as response:
                if response.status_code == 409:
                    raise SharedConflict("Coordinator reported a stale or conflicting edit")
                if response.status_code in (400, 401, 403, 404, 405, 413, 422):
                    raise TransferRejected("Coordinator rejected this transfer")
                if response.status_code not in (200, 201) or response.headers.get("content-encoding", "identity") != "identity":
                    raise TransferUnavailable("No durable coordinator acknowledgement")
                body = bytearray()
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > MAX_EVENT_BYTES:
                        raise TransferUnavailable("Coordinator acknowledgement exceeds its bound")
                    body.extend(chunk)
                receipt = json.loads(body)
                if (type(receipt) is not dict or receipt.get("id") != operation["item"]
                        or receipt.get("digest") != content_digest(operation["record"])):
                    raise TransferUnavailable("Coordinator acknowledgement does not match this transfer")
        except (httpx.HTTPError, json.JSONDecodeError, UnicodeError, RecursionError):
            raise TransferUnavailable("No durable coordinator acknowledgement") from None


def validate_operation(operation):
    fields = {"kind", "project", "item", "record", "expected_version"}
    if (type(operation) is not dict or set(operation) != fields or not _match(operation["project"], PROJECT_ID)
            or not _match(operation["item"], ID)):
        raise ValueError("Invalid transfer envelope")
    if operation["kind"] == "evaluation":
        if operation["expected_version"] is not None or validate_receipt(operation["record"])["id"] != operation["item"]:
            raise ValueError("Evaluation transfer does not match its evidence")
    elif operation["kind"] == "knowledge" and _int(operation["expected_version"], 0, 99):
        validate_knowledge(operation["record"])
    else:
        raise ValueError("Unknown transfer operation")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS pending(
    serial INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    operation TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'conflict', 'rejected'))
);
"""


class Outbox:
    """Keep bounded offline exports until an idempotent coordinator acknowledges them."""

    def __init__(self, home):
        self.home = private_directory(home)

    def _connect(self):
        path = self.home / "cluster-outbox.sqlite3"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise PermissionError("Outbox requires an owner-only database")
            conn = sqlite3.connect(path, timeout=3)
            try:
                conn.execute("PRAGMA trusted_schema=OFF")
                conn.executescript(_SCHEMA)
            except BaseException:
                conn.close()
                raise
            return conn
        finally:
            os.close(fd)

    def stage(self, operation):
        validate_operation(operation)
        payload = canonical(operation)
        if len(payload.encode()) > MAX_EVENT_BYTES:
            raise ValueError("Outbox event exceeds byte limit")
        key = content_digest(operation)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM pending WHERE key=?", (key,)).fetchone():
                return key
            if conn.execute("SELECT count(*) FROM pending").fetchone()[0] >= MAX_OUTBOX:
                raise ValueError("Transfer outbox full")
            conn.execute("INSERT INTO pending(key,operation,state) VALUES (?,?,'pending')", (key, payload))
        return key

    def status(self):
        with closing(self._connect()) as conn:
            return [dict(key=key, state=state) for key, state in conn.execute("SELECT key,state FROM pending ORDER BY serial")]

    def drop(self, key):
        if not _match(key, SHA256):
            raise ValueError("Choose an exact outbox receipt ID")
        with closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM pending WHERE key=?", (key,)).rowcount == 1

    def flush(self, publish, limit=30):
        if not _int(limit, 1, 100):
            raise ValueError("Invalid flush limit")
        counts = {"acknowledged": 0, "conflict": 0, "rejected": 0, "unavailable": 0}
        with closing(self._connect()) as conn:
            operations = conn.execute(
                "SELECT key,operation FROM pending WHERE state='pending' ORDER BY serial LIMIT ?", (limit,),
            ).fetchall()
            for key, payload in operations:
                try:
                    publish(json.loads(payload))
                except TransferUnavailable:
                    counts["unavailable"] += 1
                    break
                except (SharedConflict, TransferRejected) as exc:
                    state = "conflict" if isinstance(exc, SharedConflict) else "rejected"
                    with conn:
                        counts[state] += conn.execute("UPDATE pending SET state=? WHERE key=? AND state='pending'", (state, key)).rowcount
                else:
                    with conn:
                        counts["acknowledged"] += conn.execute("DELETE FROM pending WHERE key=?", (key,)).rowcount
        return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path, help="Private transfer spool directory")
    sub = parser.add_subparsers(dest="command", required=True)
    evaluation = sub.add_parser("stage-evaluation")
    evaluation.add_argument("project")
    evaluation.add_argument("run")
    evaluation.add_argument("--lab-home", required=True, type=Path)
    evaluation.add_argument("--node")
    note = sub.add_parser("stage-note")
    note.add_argument("project")
    note.add_argument("note")
    note.add_argument("--from-project", required=True)
    note.add_argument("--sqlite", required=True, type=Path)
    note.add_argument("--expected-version", type=int, default=0)
    lesson = sub.add_parser("stage-lesson")
    lesson.add_argument("project")
    lesson.add_argument("run")
    lesson.add_argument("family", choices=("routing", "workflow"))
    lesson.add_argument("--lab-home", required=True, type=Path)
    lesson.add_argument("--revision")
    strategy_lesson = sub.add_parser("stage-strategy-lesson")
    strategy_lesson.add_argument("project")
    strategy_lesson.add_argument("run")
    strategy_lesson.add_argument("--lab-home", required=True, type=Path)
    strategy_lesson.add_argument("--node")
    sub.add_parser("status")
    discard = sub.add_parser("drop")
    discard.add_argument("id")
    flush = sub.add_parser("flush")
    flush.add_argument("--limit", type=int, default=30)
    args = parser.parse_args(argv)
    try:
        outbox = Outbox(args.home)
        if args.command == "status":
            result = outbox.status()
        elif args.command == "drop":
            result = {"removed": outbox.drop(args.id)}
        elif args.command == "flush":
            with AdminTransfer(os.environ.get("RELAY_CLUSTER_URL", ""), os.environ.get("RELAY_CLUSTER_ADMIN_TOKEN", "")) as publish:
                result = outbox.flush(publish, args.limit)
        else:
            if args.command == "stage-evaluation":
                with LabLedger(args.lab_home) as ledger:
                    record = project_ledger_receipt(ledger, args.run, node=args.node)
                kind, item, version = "evaluation", record["id"], None
            elif args.command == "stage-note":
                record = project_local_note(args.sqlite, args.from_project, args.note)
                kind, item, version = "knowledge", args.note, args.expected_version
            elif args.command == "stage-strategy-lesson":
                with LabLedger(args.lab_home) as ledger:
                    record = project_strategy_lesson(ledger, args.run, node=args.node)
                kind, item, version = "knowledge", args.run + "-strategy", 0
            else:
                with LabLedger(args.lab_home) as ledger:
                    record = project_lab_lesson(ledger, args.run, args.family, args.revision)
                kind, item, version = "knowledge", args.run + "-" + args.family, 0
            result = {"queued": outbox.stage({"kind": kind, "project": args.project, "item": item,
                                             "record": record, "expected_version": version})}
        print(canonical(result))
        return 0
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, sqlite3.Error):
        print("Transfer refused or unavailable. Verify the selected record, outbox, coordinator and authorization.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
