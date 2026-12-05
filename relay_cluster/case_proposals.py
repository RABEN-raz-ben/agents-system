"""Bounded proposal ledger. Only reviewed descriptors with trusted verifiers reach selection."""

from uuid import uuid4

from lab.dynamic.cohort import families
from lab.dynamic.grading import object_reply

from .contracts import as_json, bounded, identity, matching
from .db import ClusterError
from .proposal_contract import CONTEXT, SECONDS, TOKENS, VERSION, advice_payload, descriptor
from .proposal_verifier import validate_descriptor
from .routing import ONLINE_SECONDS, model_options

MAX_PROPOSALS = 64
_PUBLIC = ("id", "version", "descriptor", "novelty", "source", "experiment_id", "gap_family", "model_digest",
           "assistance_task", "state", "validation", "reason", "created_at", "updated_at")


def _public(row):
    return {k: row[k] for k in _PUBLIC}


def _lock(conn, project):
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,712558420224))", (project,))


def _audit(conn, project, action, ref):
    conn.execute("INSERT INTO audit(project,action,task_id) VALUES (%s,%s,%s)", (project, "proposal_" + action, ref))


def _store(conn, project, value, source, *, experiment_id=None, gap_family=None, model_digest=None):
    spec = descriptor(value)
    # Deduplicate equivalent creations in their provenance scope. Concurrent
    # callers cannot exceed the project cap or replace an operator's decision.
    fingerprint = identity({"version": VERSION, "descriptor": spec, "source": source, "experiment": experiment_id})
    _lock(conn, project)
    existing = conn.execute("SELECT * FROM learning_case_proposals WHERE project=%s AND fingerprint=%s",
                            (project, fingerprint)).fetchone()
    if existing:
        return _public(existing)
    if conn.execute("SELECT count(*) AS n FROM learning_case_proposals WHERE project=%s",
                    (project,)).fetchone()["n"] >= MAX_PROPOSALS:
        return None
    result = conn.execute("""INSERT INTO learning_case_proposals
        (id,project,version,fingerprint,descriptor,source,experiment_id,gap_family,model_digest,novelty)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (uuid4().hex, project, VERSION, fingerprint, as_json(spec), source, experiment_id, gap_family, model_digest,
         "proposed_structure" if spec["family"] == "new" else "new_input")).fetchone()
    _audit(conn, project, "proposed", result["id"])
    return _public(result)


def suggest(conn, project, *, family_signal=None, experiment_id=None):
    """An observed family gap is sufficient for a deterministic, ungraded proposal."""
    if family_signal is None:
        return None
    bounded(family_signal, 1, 30)
    if family_signal == 2:
        spec = {"family": 2, "variation": "partial_correction", "difficulty": "hard"}
    else:
        family = next(f for f in families() if f.number == family_signal)
        spec = {"family": "new", "variation": ("cross_record_" + family.slug.replace("-", "_"))[:40],
                "difficulty": "medium", "composition": {"families": [family_signal, 2], "operation": "reconcile"}}
    return _store(conn, project, spec, "relay", gap_family=family_signal, experiment_id=experiment_id)


def approved_descriptors(conn, project):
    rows = conn.execute("""SELECT DISTINCT ON (descriptor) id,descriptor FROM learning_case_proposals
        WHERE project=%s AND version=%s AND state='approved' AND novelty='new_input'
        ORDER BY descriptor,created_at,id""", (project, VERSION)).fetchall()
    return [{"id": row["id"], "descriptor": descriptor(row["descriptor"])} for row in rows]


def _row(conn, project, proposal_id, *, lock=False):
    matching(proposal_id, r"[a-f0-9]{32}")
    suffix = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM learning_case_proposals WHERE project=%s AND id=%s" + suffix,
                       (project, proposal_id)).fetchone()
    if not row:
        raise ClusterError("not_found")
    return row


def _supported(validation):
    return (bool(validation) and validation["version"] == VERSION and validation["verifier"] == "document_history_v1"
            and validation["checks"].keys() == {"known_good", "broken", "semantic", "cosmetic"}
            and all(value is True for value in validation["checks"].values()))


class CaseProposals:
    def __init__(self, db):
        if db is None:
            raise ClusterError("disabled")
        self.db = db

    def list(self, project):
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT * FROM learning_case_proposals WHERE project=%s ORDER BY created_at DESC,id",
                                (project,)).fetchall()
        return {"proposals": [_public(row) for row in rows]}

    def create(self, project, spec):
        with self.db.transaction() as conn:
            row = _store(conn, project, spec, "operator")
            if not row:
                raise ClusterError("capacity")
            return row

    def transition(self, project, proposal_id, action):
        with self.db.transaction() as conn:
            row = _row(conn, project, proposal_id, lock=True)
            state, reason, validation = row["state"], None, row["validation"]
            if action == "validate" and state == "proposed" and row["version"] == VERSION:
                validation = validate_descriptor(row["descriptor"])
                if validation["verifier"] is None:
                    reason = "verifier_unavailable"
                elif _supported(validation):
                    state = "validated"
                else:
                    state, reason = "rejected", "controls_failed"
            elif action == "approve" and state == "validated" and row["version"] == VERSION and _supported(validation):
                state = "approved"
            elif action == "reject" and state in ("proposed", "validated", "approved"):
                state, reason = "rejected", "operator_rejected"
            else:
                raise ClusterError("conflict")
            result = conn.execute("""UPDATE learning_case_proposals SET state=%s,reason=%s,validation=%s,
                updated_at=clock_timestamp() WHERE id=%s RETURNING *""",
                (state, reason, as_json(validation) if validation else None, row["id"])).fetchone()
            if state != "proposed" and row["assistance_task"]:
                # A concurrent claim owns its task lock and will recheck the
                # proposal under a share lock. An already leased result is fenced.
                conn.execute("""UPDATE tasks SET status='cancelled',error='proposal_review_closed',
                    updated_at=clock_timestamp() WHERE id IN (SELECT id FROM tasks
                    WHERE id=%s AND status='queued' FOR UPDATE SKIP LOCKED)""", (row["assistance_task"],))
            _audit(conn, project, action, row["id"])
            return _public(result)

    def assist(self, project, proposal_id):
        from .learning import _schedule_allowed

        with self.db.transaction() as conn:
            policy = conn.execute("SELECT * FROM learning_policies WHERE project=%s FOR SHARE", (project,)).fetchone()
            row = _row(conn, project, proposal_id, lock=True)
            if row["assistance_task"]:
                return _advice_job(row["assistance_task"])
            if (not policy or not policy["enabled"] or not policy["adaptive_enabled"] or row["source"] != "relay"
                    or not row["experiment_id"] or row["state"] != "proposed"):
                raise ClusterError("conflict")
            if not _schedule_allowed(conn, project, self.db, tokens=TOKENS):
                raise ClusterError("capacity")
            experiment = conn.execute("SELECT model,model_digest,revision FROM learning_experiments WHERE project=%s AND id=%s",
                                      (project, row["experiment_id"])).fetchone()
            req = {"model_name": experiment["model"], "model_digest": experiment["model_digest"],
                   "revision": experiment["revision"], "context_tokens": CONTEXT}
            payload = advice_payload(row["experiment_id"], row["gap_family"])
            workers = conn.execute("""SELECT w.* FROM workers w JOIN memberships m ON m.worker_id=w.id
                WHERE m.project=%s AND w.active AND w.last_seen>clock_timestamp()-make_interval(secs=>%s)
                ORDER BY w.id""", (project, ONLINE_SECONDS)).fetchall()
            task = {"kind": "learning", "max_tokens": TOKENS, "timeout_seconds": SECONDS, "requirements": req}
            for worker in workers:
                if _can_propose(worker) and model_options(task, worker):
                    req["worker_id"] = worker["id"]
                    break
            else:
                raise ClusterError("conflict")
            task_id = uuid4().hex
            conn.execute("""INSERT INTO tasks(id,project,request_key,request_hash,kind,payload,requirements,
                max_tokens,timeout_seconds,max_attempts) VALUES (%s,%s,%s,%s,'learning',%s,%s,%s,%s,1)""",
                (task_id, project, "proposal:" + row["id"], identity(payload), as_json(payload), as_json(req), TOKENS, SECONDS))
            conn.execute("UPDATE learning_case_proposals SET assistance_task=%s,updated_at=clock_timestamp() WHERE id=%s",
                         (task_id, row["id"]))
            _audit(conn, project, "assistance_requested", task_id)
            return _advice_job(task_id)


def _advice_job(task_id):
    return {"task_id": task_id, "max_tokens": TOKENS, "timeout_seconds": SECONDS}


def _can_propose(worker):
    return worker["hardware"].get("learning", {}).get("receipt_protocol", 1) >= 2


def fit_advice(conn, task, worker, policy):
    if not policy["adaptive_enabled"] or not _can_propose(worker):
        return False
    row = conn.execute("""SELECT state,version FROM learning_case_proposals
        WHERE project=%s AND assistance_task=%s FOR SHARE""", (task["project"], task["id"])).fetchone()
    if row and row["state"] == "proposed" and row["version"] == VERSION:
        return True
    conn.execute("""UPDATE tasks SET status='cancelled',error='proposal_review_closed',
        updated_at=clock_timestamp() WHERE id=%s AND status='queued'""", (task["id"],))
    return False


def finish_advice(conn, task, result):
    row = conn.execute("""SELECT * FROM learning_case_proposals WHERE project=%s AND assistance_task=%s FOR UPDATE""",
                       (task["project"], task["id"])).fetchone()
    if not row:
        raise ClusterError("stale_lease")
    payload = advice_payload(row["experiment_id"], row["gap_family"])
    if (task["payload"] != payload or result.keys() != {"protocol", "experiment_id", "cohort_digest", "model_digest", "cases"}
            or type(result["protocol"]) is not int or result["protocol"] != 1
            or result["experiment_id"] != row["experiment_id"] or result["cohort_digest"] != payload["cohort_digest"]
            or result["model_digest"] != (task["selected_model"] or {}).get("digest")
            or type(result["cases"]) is not list or len(result["cases"]) != 1):
        raise ClusterError("invalid_input")
    reply = result["cases"][0]
    if (type(reply) is not dict or reply.keys() != {"id", "answer", "status", "tokens", "calls", "elapsed_ms", "mode"}
            or reply["id"] != "case-proposal" or reply["status"] not in ("answered", "model_error", "timeout", "budget")):
        raise ClusterError("invalid_input")
    tokens = bounded(reply["tokens"], 0, TOKENS)
    calls = bounded(reply["calls"], 0, 1)
    elapsed = bounded(reply["elapsed_ms"], 0, (SECONDS + 1) * 1000)
    created = None
    outcome = reply["status"]
    if outcome == "answered":
        if (reply["mode"] != "model" or not tokens or calls != 1 or type(reply["answer"]) is not str
                or len(reply["answer"].encode()) > 4000):
            raise ClusterError("invalid_input")
        try:
            spec = descriptor(object_reply(reply["answer"]))
        except (ValueError, RecursionError, ClusterError):
            outcome = "invalid_descriptor"
        else:
            if row["state"] == "proposed":
                created = _store(conn, task["project"], spec, "model", experiment_id=row["experiment_id"],
                                 gap_family=row["gap_family"], model_digest=result["model_digest"])
                outcome = "proposed" if created else "catalog_full"
            else:
                outcome = "review_closed"
    elif reply["answer"] is not None or reply["mode"] is not None:
        raise ClusterError("invalid_input")
    return {"purpose": "case_proposal", "outcome": outcome, "proposal_id": created["id"] if created else None,
            "tokens": tokens, "calls": calls, "elapsed_ms": elapsed, "reserved_tokens": task["max_tokens"]}
