"""Typed project-scoped evidence and knowledge on the coordinator's PostgreSQL."""

from datetime import datetime
from hashlib import sha256
import json
import re

from memory.retrieval import tokens
from memory.scope import PROJECT_ID
from strategy_contract import EVALUATION_MODES

from .contracts import strategy_variant
from .db import ClusterError


SHARED_SCHEMA = """
CREATE TABLE IF NOT EXISTS relay_cluster.evaluations (
    project text NOT NULL REFERENCES relay_cluster.projects(id),
    id text NOT NULL,
    digest text NOT NULL,
    body jsonb NOT NULL,
    actor text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project, id)
);
CREATE INDEX IF NOT EXISTS cluster_evaluations_recent
    ON relay_cluster.evaluations(project, received_at DESC, id);
CREATE TABLE IF NOT EXISTS relay_cluster.knowledge (
    project text NOT NULL REFERENCES relay_cluster.projects(id),
    id text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    digest text NOT NULL,
    body jsonb,
    actor text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project, id)
);
CREATE INDEX IF NOT EXISTS cluster_knowledge_recent
    ON relay_cluster.knowledge(project, updated_at DESC, id);
CREATE TABLE IF NOT EXISTS relay_cluster.knowledge_events (
    project text NOT NULL,
    item text NOT NULL,
    version integer NOT NULL,
    digest text NOT NULL,
    action text NOT NULL CHECK (action IN ('write', 'retract')),
    actor text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project, item, version),
    FOREIGN KEY (project, item) REFERENCES relay_cluster.knowledge(project, id)
);
"""

MAX_EVALUATIONS = 400
MAX_KNOWLEDGE = 500
MAX_VERSIONS = 100
RUN_ID = re.compile(r"[a-f0-9]{32}")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LABEL = re.compile(r"[a-z][a-z0-9_-]{0,63}")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
SHA256 = re.compile(r"[a-f0-9]{64}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
REVISION = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
SCORED = frozenset({"pass", "fail", "timeout", "budget", "error", "interrupted"})
OUTCOMES = SCORED | {"blocked", "undecidable"}
SYNTHETIC = "evaluator_controls"
MEASURED = "local_model"
KINDS = frozenset({"fact", "hypothesis", "observation", "solution", "lesson"})
VERIFICATIONS = frozenset({"unverified", "verified", "stale"})
SOURCES = frozenset({"operator", "sqlite-note", "dynamic-evaluation", "lab-lesson"})


class SharedConflict(ValueError):
    """The stored version or an idempotent operation no longer matches."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def content_digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def _match(value, expression):
    return type(value) is str and expression.fullmatch(value) is not None


def _fields(value, fields):
    if type(value) is not dict or set(value) != fields:
        raise ValueError("Unexpected shared data fields")


def _int(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _text(value, maximum):
    if type(value) is not str or not value.strip() or "\0" in value:
        return False
    try:
        return len(value.encode()) <= maximum
    except UnicodeError:
        return False


def _timestamp(value):
    if not _text(value, 40):
        return False
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.utcoffset() is not None and 2000 <= parsed.year <= 9990
    except (ValueError, OverflowError):
        return False


def _identity(project, actor=None, item=None):
    if not _match(project, PROJECT_ID) or (actor is not None and not _match(actor, ID)) or (item is not None and not _match(item, ID)):
        raise ValueError("Invalid shared identity")


def validate_receipt(receipt):
    fields = {"id", "revision", "dirty", "generator", "evaluator", "cohort", "evidence", "ended_at",
              "mode", "model", "model_digest", "budget", "constraints", "hardware", "node",
              "outcomes", "families", "calls", "tokens", "wall_ms"}
    if type(receipt) is dict and "strategy" in receipt:
        fields.update({"strategy", "observed_modes"})
    _fields(receipt, fields)
    if (not _match(receipt["id"], RUN_ID) or not _match(receipt["revision"], REVISION)
            or type(receipt["dirty"]) is not bool or not _match(receipt["generator"], LABEL)
            or not _match(receipt["evaluator"], LABEL) or not _match(receipt["cohort"], SHA256)
            or not _timestamp(receipt["ended_at"])
            or receipt["node"] is not None and not _match(receipt["node"], ID)):
        raise ValueError("Invalid evaluation identity")
    evidence, mode = receipt["evidence"], receipt["mode"]
    if evidence == SYNTHETIC:
        if mode != "controls" or receipt["model"] is not None or receipt["model_digest"] is not None or receipt["calls"] != 0 or receipt["tokens"] != 0:
            raise ValueError("Synthetic checks may not claim measured inference")
    elif evidence == MEASURED:
        if (not _match(mode, LABEL) or not _match(receipt["model"], MODEL)
                or not _match(receipt["model_digest"], DIGEST)):
            raise ValueError("Measured evidence requires an identified model")
    else:
        raise ValueError("Only reviewed dynamic evaluation evidence can be shared")
    if "strategy" in receipt:
        try:
            variant = strategy_variant(receipt["strategy"])
        except ClusterError:
            raise ValueError("Invalid strategy evidence") from None
        if evidence != MEASURED or variant != receipt["strategy"] or mode != variant["mode"]:
            raise ValueError("Strategy evidence requires a matching measured variant")
    budget = receipt["budget"]
    limits = {"seconds": 28_800, "case_seconds": 300, "tokens": 10_000_000, "case_tokens": 96_000, "parallel": 4}
    _fields(budget, {*limits, "cost_usd"})
    if any(not _int(budget[key], 1, maximum) for key, maximum in limits.items()) or not _int(budget["cost_usd"], 0, 0):
        raise ValueError("Invalid evaluation budget")
    constraints = receipt["constraints"]
    _fields(constraints, {"artifact_image", "artifact_engine"})
    if (constraints["artifact_image"] is not None and not _match(constraints["artifact_image"], DIGEST)
            or constraints["artifact_engine"] not in (None, "docker", "podman")):
        raise ValueError("Invalid artifact constraints")
    hardware = receipt["hardware"]
    _fields(hardware, {"system", "machine", "cpus", "ram_mib"})
    # No machine names, CPU serials, sensors or device identifiers travel with an evaluation.
    if (hardware["system"] not in ("Darwin", "Linux", "Windows", "Other")
            or hardware["machine"] not in ("aarch64", "arm64", "x86_64", "AMD64", "Other")
            or hardware["cpus"] is not None and not _int(hardware["cpus"], 1, 4096)
            or hardware["ram_mib"] is not None and not _int(hardware["ram_mib"], 1, 16_777_216)):
        raise ValueError("Invalid hardware summary")
    outcomes, families = receipt["outcomes"], receipt["families"]
    if (type(outcomes) is not dict or not outcomes or not set(outcomes) <= OUTCOMES
            or not all(_int(n, 1, 300) for n in outcomes.values()) or not 1 <= sum(outcomes.values()) <= 300
            or type(families) is not dict or not 1 <= len(families) <= 30
            or not set(families) <= {str(i) for i in range(1, 31)}):
        raise ValueError("Invalid evaluation outcomes")
    for group in families.values():
        _fields(group, {"sample", "scored", "passed"})
        if not all(_int(count, 0, 300) for count in group.values()) or not 0 <= group["passed"] <= group["scored"] <= group["sample"]:
            raise ValueError("Invalid evaluation family")
    totals = {"sample": sum(outcomes.values()), "scored": sum(outcomes.get(key, 0) for key in SCORED), "passed": outcomes.get("pass", 0)}
    if (any(sum(f[key] for f in families.values()) != count for key, count in totals.items())
            or not _int(receipt["calls"], 0, 10_000) or not _int(receipt["tokens"], 0, 50_000_000)
            or not _int(receipt["wall_ms"], 0, 172_800_000)):
        raise ValueError("Inconsistent evaluation summary")
    if "strategy" in receipt:
        observed = receipt["observed_modes"]
        if (type(observed) is not dict or not set(observed) <= set(EVALUATION_MODES)
                or not all(_int(count, 1, 300) for count in observed.values()) or sum(observed.values()) > totals["sample"]):
            raise ValueError("Invalid observed execution modes")
    return receipt


def validate_knowledge(record):
    _fields(record, {"kind", "verification", "title", "body", "scope", "provenance"})
    if (type(record["kind"]) is not str or record["kind"] not in KINDS
            or type(record["verification"]) is not str or record["verification"] not in VERIFICATIONS
            or not _text(record["title"], 256) or not _text(record["body"], 4096)
            or not _text(record["scope"], 256)):
        raise ValueError("Invalid shared knowledge")
    proof = record["provenance"]
    _fields(proof, {"source", "source_id", "digest", "observed_at", "revision"})
    if (type(proof["source"]) is not str or proof["source"] not in SOURCES or not _match(proof["source_id"], ID) or not _match(proof["digest"], SHA256)
            or not _timestamp(proof["observed_at"])
            or proof["revision"] is not None and not _match(proof["revision"], REVISION)):
        raise ValueError("Invalid knowledge provenance")
    if record["verification"] == "verified":
        if (record["kind"] not in {"fact", "lesson"} or proof["source"] not in {"lab-lesson", "dynamic-evaluation"}
                or proof["revision"] is None or not _match(proof["source_id"], RUN_ID)):
            raise ValueError("Verified knowledge requires a pinned evaluation")
    return record


def _summary(receipt):
    outcomes = receipt["outcomes"]
    scored = sum(outcomes.get(key, 0) for key in SCORED)
    passed = outcomes.get("pass", 0)
    return {"sample": sum(outcomes.values()), "scored": scored, "passed": passed, "success_rate": passed / scored if scored else None}


def _coverage(receipt):
    return {family: (row["sample"], row["scored"]) for family, row in receipt["families"].items()}


class SharedStore:
    """Mutation is exposed only through the authenticated coordinator's admin routes."""

    def __init__(self, db):
        self.db = db

    @staticmethod
    def _project(conn, project, *, lock=False):
        sql = "SELECT id FROM relay_cluster.projects WHERE id=%s" + (" FOR UPDATE" if lock else "")
        if conn.execute(sql, (project,)).fetchone() is None:
            raise KeyError("Unregistered cluster project")

    @staticmethod
    def _evaluation(conn, project, item):
        return conn.execute(
            "SELECT id,digest,body,received_at FROM relay_cluster.evaluations WHERE project=%s AND id=%s",
            (project, item),
        ).fetchone()

    @staticmethod
    def _knowledge(conn, project, item):
        return conn.execute(
            "SELECT id,version,digest,body,updated_at FROM relay_cluster.knowledge WHERE project=%s AND id=%s",
            (project, item),
        ).fetchone()

    @staticmethod
    def _verify(conn, project, record):
        proof = record["provenance"]
        if record["verification"] == "verified" and proof["source"] == "dynamic-evaluation":
            linked = SharedStore._evaluation(conn, project, proof["source_id"])
            if (not linked or linked["digest"] != proof["digest"] or linked["body"]["revision"] != proof["revision"]
                    or linked["body"]["dirty"] or linked["body"]["evidence"] != MEASURED
                    or "strategy" in linked["body"]
                    or not linked["body"]["outcomes"].get("pass")):
                raise ValueError("Verified claim lacks matching measured evidence in this project")

    def put_feedback(self, project, receipt, actor):
        _identity(project, actor)
        if actor is None:
            raise ValueError("Authenticated reviewer required")
        receipt = validate_receipt(receipt)
        digest = content_digest(receipt)
        with self.db.transaction() as conn:
            self._project(conn, project, lock=True)
            existing = self._evaluation(conn, project, receipt["id"])
            if existing:
                if digest != existing["digest"]:
                    raise SharedConflict("Evaluation ID already has different evidence")
                return dict(existing)
            count = conn.execute("SELECT count(*) AS n FROM relay_cluster.evaluations WHERE project=%s", (project,)).fetchone()
            if count["n"] >= MAX_EVALUATIONS:
                raise SharedConflict("Project evaluation quota reached")
            return dict(conn.execute(
                "INSERT INTO relay_cluster.evaluations(project,id,digest,body,actor) VALUES (%s,%s,%s,%s::jsonb,%s) "
                "RETURNING id,digest,body,received_at",
                (project, receipt["id"], digest, canonical(receipt), actor),
            ).fetchone())

    def put_knowledge(self, project, item_id, record, expected_version, actor):
        _identity(project, actor, item_id)
        if actor is None or not _int(expected_version, 0, MAX_VERSIONS - 1):
            raise ValueError("Invalid knowledge version or reviewer")
        record = validate_knowledge(record)
        digest = content_digest(record)
        with self.db.transaction() as conn:
            self._project(conn, project, lock=True)
            existing = self._knowledge(conn, project, item_id)
            current = existing["version"] if existing else 0
            if current == expected_version + 1 and existing["digest"] == digest and existing["body"] is not None:
                return dict(existing)
            if expected_version != current or existing and existing["body"] is None:
                raise SharedConflict("Knowledge changed or was retracted")
            self._verify(conn, project, record)
            if not existing:
                count = conn.execute("SELECT count(*) AS n FROM relay_cluster.knowledge WHERE project=%s", (project,)).fetchone()
                if count["n"] >= MAX_KNOWLEDGE:
                    raise SharedConflict("Project knowledge quota reached")
            version = current + 1
            row = conn.execute(
                "INSERT INTO relay_cluster.knowledge(project,id,version,digest,body,actor) "
                "VALUES (%s,%s,%s,%s,%s::jsonb,%s) ON CONFLICT(project,id) DO UPDATE SET "
                "version=EXCLUDED.version,digest=EXCLUDED.digest,body=EXCLUDED.body,actor=EXCLUDED.actor,updated_at=now() "
                "RETURNING id,version,digest,body,updated_at",
                (project, item_id, version, digest, canonical(record), actor),
            ).fetchone()
            conn.execute(
                "INSERT INTO relay_cluster.knowledge_events(project,item,version,digest,action,actor) VALUES (%s,%s,%s,%s,'write',%s)",
                (project, item_id, version, digest, actor),
            )
            return dict(row)

    def retract_knowledge(self, project, item_id, expected_version, actor):
        _identity(project, actor, item_id)
        if actor is None or not _int(expected_version, 1, MAX_VERSIONS):
            raise ValueError("Invalid knowledge version or reviewer")
        with self.db.transaction() as conn:
            self._project(conn, project, lock=True)
            existing = self._knowledge(conn, project, item_id)
            if not existing:
                raise KeyError("Unknown knowledge item")
            current = existing["version"]
            if current == expected_version + 1 and existing["body"] is None:
                return dict(existing)
            if current != expected_version or existing["body"] is None:
                raise SharedConflict("Knowledge changed or was retracted")
            version = current + 1
            row = conn.execute(
                "UPDATE relay_cluster.knowledge SET body=NULL,version=%s,actor=%s,updated_at=now() "
                "WHERE project=%s AND id=%s RETURNING id,version,digest,body,updated_at",
                (version, actor, project, item_id),
            ).fetchone()
            conn.execute(
                "INSERT INTO relay_cluster.knowledge_events(project,item,version,digest,action,actor) VALUES (%s,%s,%s,%s,'retract',%s)",
                (project, item_id, version, existing["digest"], actor),
            )
            return dict(row)

    def knowledge(self, project, limit=30):
        _identity(project)
        if not _int(limit, 1, 100):
            raise ValueError("Invalid knowledge limit")
        with self.db.transaction() as conn:
            self._project(conn, project)
            return conn.execute(
                "SELECT id,version,digest,body,updated_at FROM relay_cluster.knowledge "
                "WHERE project=%s AND body IS NOT NULL ORDER BY updated_at DESC,id LIMIT %s",
                (project, limit),
            ).fetchall()

    def evaluations(self, project, limit=30):
        _identity(project)
        if not _int(limit, 1, 100):
            raise ValueError("Invalid evaluation limit")
        with self.db.transaction() as conn:
            self._project(conn, project)
            rows = conn.execute(
                "SELECT id,digest,body,received_at FROM relay_cluster.evaluations WHERE project=%s "
                "ORDER BY received_at DESC,id LIMIT %s", (project, limit),
            ).fetchall()
            return [dict(row, summary=_summary(row["body"])) for row in rows]

    def evaluation(self, project, item):
        _identity(project, item=item)
        with self.db.transaction() as conn:
            row = self._evaluation(conn, project, item)
        if not row:
            raise KeyError("Evaluation missing in this project")
        return row

    def compare_evaluations(self, project, before, after):
        _identity(project)
        if not _match(before, RUN_ID) or not _match(after, RUN_ID) or before == after:
            raise ValueError("Choose two distinct evaluations")
        with self.db.transaction() as conn:
            first, second = (self._evaluation(conn, project, item) for item in (before, after))
        if not first or not second:
            raise KeyError("Evaluation missing in this project")
        base, candidate = first["body"], second["body"]
        if any(base[key] != candidate[key] for key in ("cohort", "generator", "evaluator", "evidence", "budget", "constraints")):
            raise SharedConflict("Incomparable evaluation cohorts or conditions")
        conditions = ("node", "hardware", "model", "model_digest", "revision", "dirty")
        variant_comparison = "strategy" in base or "strategy" in candidate
        if variant_comparison:
            if "strategy" not in base or "strategy" not in candidate:
                raise SharedConflict("Comparing strategies requires both versioned strategy receipts")
            summary_fields = conditions + ("mode", "strategy", "observed_modes", "calls", "tokens", "wall_ms")
        else:
            conditions += ("mode",)
            summary_fields = conditions
        comparison = {
            "before": dict(_summary(base), id=before, **{key: base[key] for key in summary_fields}),
            "after": dict(_summary(candidate), id=after, **{key: candidate[key] for key in summary_fields}),
            "different_conditions": [key for key in conditions if base[key] != candidate[key]],
            "comparison": "strategy_aggregate" if variant_comparison else "aggregate", "cohort": base["cohort"],
        }
        if variant_comparison:
            # Published aggregates permit inspection, while paired evidence and review live in the Laboratory.
            comparison["same_conditions"] = bool(base["node"] and not base["dirty"] and not candidate["dirty"]
                                                  and not comparison["different_conditions"])
            comparison["same_coverage"] = _coverage(base) == _coverage(candidate)
        return comparison

    def lookup(self, project, query, limit=4, *, conn=None):
        """Retrieve current verified knowledge scoped to a trusted task's project."""
        _identity(project)
        if not _text(query, 16_384) or not _int(limit, 1, 10):
            raise ValueError("Invalid lookup")
        terms = list(dict.fromkeys(tokens(query)))[:16]
        if not terms:
            return []
        if conn is None:
            with self.db.transaction() as owned:
                return self._lookup(owned, project, terms, limit)
        return self._lookup(conn, project, terms, limit)

    @staticmethod
    def _lookup(conn, project, terms, limit):
        patterns = [f"%{part}%" for part in terms]
        rows = conn.execute(
            "SELECT id,body FROM relay_cluster.knowledge WHERE project=%s "
            "AND body->>'verification'='verified' "
            "AND (lower(body->>'title') LIKE ANY(%s) OR lower(body->>'body') LIKE ANY(%s)) "
            "ORDER BY updated_at DESC,id LIMIT %s",
            (project, patterns, patterns, limit),
        ).fetchall()
        return [dict(id=row["id"], title=row["body"]["title"], body=row["body"]["body"],
                     provenance=row["body"]["provenance"], scope=row["body"]["scope"]) for row in rows]
