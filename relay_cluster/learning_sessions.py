"""Durable, project-scoped learning time accounting at the queue lease boundary."""

from uuid import uuid4

from .contracts import KEY, bounded, matching
from .db import ClusterError

PROFILES = ("light", "balanced", "dedicated")
HISTORY_LIMIT = 250


def current(conn, project, *, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute("""SELECT *,expires_at<=clock_timestamp() AS expired
        FROM learning_sessions WHERE project=%s AND state IN ('active','paused')""" + suffix,
                        (project,)).fetchone()


def inflight(conn, session_id):
    return conn.execute("""SELECT a.*, t.status, t.checkpoint, e.model, e.hypothesis
        FROM learning_session_attempts a
        JOIN tasks t ON t.id=a.task AND t.attempt=a.attempt
        JOIN learning_experiments e ON e.id=a.experiment
        WHERE a.session=%s AND a.settled_ms IS NULL AND t.status='leased' AND t.lease_until>clock_timestamp()
        LIMIT 1""", (session_id,)).fetchone()


def close(conn, session, state, reason):
    conn.execute("""UPDATE learning_sessions SET state=%s,reason=%s,ended_at=clock_timestamp()
        WHERE id=%s AND state IN ('active','paused')""", (state, reason, session["id"]))


def start(conn, project, *, duration_seconds, profile, idle_only, auto_resume, worker):
    bounded(duration_seconds, 60, 28800)
    if profile not in PROFILES or type(idle_only) is not bool or type(auto_resume) is not bool:
        raise ClusterError("invalid_input")
    old = current(conn, project, lock=True)
    if old and not old["expired"]:
        raise ClusterError("conflict")
    if old:
        close(conn, old, "expired", "session_expired")
    if worker is not None:
        matching(worker, KEY)
        allowed = conn.execute("""SELECT 1 FROM memberships m JOIN workers w ON w.id=m.worker_id
            WHERE m.project=%s AND w.id=%s AND w.active AND 'learning'=ANY(w.kinds)""", (project, worker)).fetchone()
        if not allowed:
            raise ClusterError("invalid_input")
    # Retain recent session receipts. Experiments and their scientific results have separate retention.
    conn.execute("""DELETE FROM learning_sessions WHERE id IN (
        SELECT s.id FROM learning_sessions s WHERE s.project=%s AND s.ended_at IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM learning_session_attempts a WHERE a.session=s.id
                AND a.settled_ms IS NULL AND a.deadline>clock_timestamp())
        ORDER BY s.created_at DESC OFFSET %s)""", (project, HISTORY_LIMIT - 1))
    session_id = uuid4().hex
    conn.execute("""INSERT INTO learning_sessions(id,project,worker,profile,idle_only,auto_resume,duration_seconds)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""", (session_id, project, worker, profile, idle_only, auto_resume, duration_seconds))
    return session_id


def transition(conn, project, session_id, action):
    session = current(conn, project, lock=True)
    if not session or session["id"] != session_id or session["expired"]:
        raise ClusterError("conflict")
    if action == "stop":
        close(conn, session, "stopped", "operator_stopped")
        return
    before, after, reason = {
        "pause": ("active", "paused", "operator_paused"),
        "resume": ("paused", "active", None),
    }[action]
    if session["state"] == after:
        return
    if session["state"] != before:
        raise ClusterError("conflict")
    conn.execute("UPDATE learning_sessions SET state=%s,reason=%s WHERE id=%s", (after, reason, session_id))


def blocker(session, worker):
    report = worker["hardware"].get("learning", {})
    if report.get("session_protocol") != 2:
        return "worker_upgrade_required"
    if session["worker"] and worker["id"] != session["worker"]:
        return "waiting_for_selected_worker"
    if PROFILES.index(session["profile"]) > PROFILES.index(report["profile"]):
        return "worker_profile_limit"
    if (session["idle_only"] or report.get("requires_idle")) and report.get("idle_ready") is not True:
        return report.get("idle_reason") or "idle_unavailable"
    if report.get("ready") is not True:
        return report.get("reason") or "worker_unavailable"
    return None


def affinity(conn, project):
    """An unfinished comparison is pinned to its current queued/leased worker."""
    row = conn.execute("""SELECT t.requirements->>'worker_id' AS worker FROM learning_experiments e
        JOIN learning_batches b ON b.experiment=e.id JOIN tasks t ON t.id=b.task
        WHERE e.project=%s AND e.state='running' AND t.status IN ('queued','leased')
        ORDER BY b.step DESC LIMIT 1""", (project,)).fetchone()
    return row["worker"] if row else None


def eligible_session(conn, project, worker, *, lock=False):
    session = current(conn, project, lock=lock)
    if not session:
        return None
    if session["expired"]:
        if lock:
            close(conn, session, "expired", "session_expired")
        return None
    if session["state"] != "active":
        return None
    reason = blocker(session, worker)
    if reason:
        if lock and not session["auto_resume"]:
            relevant = session["worker"] or affinity(conn, project)
            if relevant is None:
                last = conn.execute("""SELECT worker FROM learning_session_attempts
                    WHERE session=%s ORDER BY started_at DESC LIMIT 1""", (session["id"],)).fetchone()
                relevant = last["worker"] if last else None
            if relevant == worker["id"]:
                conn.execute("""UPDATE learning_sessions SET state='paused',reason=%s
                    WHERE id=%s AND state='active'""", (reason, session["id"]))
        return None
    return session


def available_time(conn, session, seconds):
    if session["duration_seconds"] * 1000 - session["charged_ms"] >= seconds * 1000:
        return True
    if not inflight(conn, session["id"]):
        close(conn, session, "complete", "active_budget_limit")
    return False


def charge_coordinator(conn, session, started):
    conn.execute("""WITH elapsed AS (
        SELECT least(duration_seconds*1000-charged_ms,
                     greatest(0,ceil(extract(epoch FROM clock_timestamp()-%s::timestamptz)*1000)))::bigint AS ms
        FROM learning_sessions WHERE id=%s
    ) UPDATE learning_sessions SET charged_ms=charged_ms+elapsed.ms,overhead_ms=overhead_ms+elapsed.ms,reason=NULL
        FROM elapsed WHERE id=%s""", (started, session["id"], session["id"]))


def lease_session(conn, task, worker, policy):
    """Called with a task lock before acquiring the global token reservation lock."""
    if not policy["session_managed"]:
        return None, not task["payload"].get("governor") and policy["enabled"]
    session = eligible_session(conn, task["project"], worker, lock=True)
    if not session:
        return None, False
    governor = task["payload"].get("governor")
    if governor:
        if (governor["profile"], governor["idle_only"]) != (session["profile"], session["idle_only"]):
            return None, False
    elif session["profile"] == "light" or session["idle_only"] and not worker["hardware"]["learning"].get("requires_idle"):
        return None, False
    from .learning import fit_session_task

    if not fit_session_task(conn, task, session, worker):
        return None, False
    # A lost lease cannot overlap its successor even when its Worker is still draining.
    retry = conn.execute("""SELECT 1 FROM learning_session_attempts WHERE task=%s AND attempt=%s
        AND settled_ms IS NULL AND deadline>clock_timestamp()""", (task["id"], task["attempt"])).fetchone()
    return session, not retry and available_time(conn, session, task["timeout_seconds"])


def charge(conn, session, task, worker, lease):
    conn.execute("UPDATE learning_sessions SET charged_ms=charged_ms+%s*1000 WHERE id=%s",
                 (task["timeout_seconds"], session["id"]))
    conn.execute("""INSERT INTO learning_session_attempts(project,session,task,attempt,worker,experiment,
        reserved_seconds,reserved_tokens,started_at,deadline)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s-make_interval(secs=>%s),%s)""",
        (task["project"], session["id"], task["id"], lease["attempt"], worker["id"], task["payload"]["experiment_id"],
         task["timeout_seconds"], task["max_tokens"], lease["attempt_deadline"], task["timeout_seconds"], lease["attempt_deadline"]))


def settle(conn, task, result, status, error):
    """Refund bounded time only on a current, accepted receipt; tokens stay reserved."""
    tokens = sum(row["tokens"] for row in result["scores"]) if "scores" in result else None
    attempt = conn.execute("""UPDATE learning_session_attempts
        SET settled_ms=CASE WHEN %s THEN
              least(reserved_seconds*1000,greatest(1,ceil(extract(epoch FROM clock_timestamp()-started_at)*1000)::int))
              ELSE reserved_seconds*1000 END,
            reported_tokens=%s,outcome=%s
        WHERE task=%s AND attempt=%s AND settled_ms IS NULL RETURNING *""",
        (all(row["outcome"] != "timeout" for row in result.get("scores", [])) and
         (status == "succeeded" or error == "learning_not_ready"), tokens, error or status, task["id"], task["attempt"])).fetchone()
    if attempt:
        conn.execute("""UPDATE learning_sessions SET charged_ms=charged_ms-%s WHERE id=%s""",
                     (attempt["reserved_seconds"] * 1000 - attempt["settled_ms"], attempt["session"]))


def drain_reason(conn, task):
    session = conn.execute("""SELECT s.state,s.expires_at<=clock_timestamp() AS expired
        FROM learning_session_attempts a JOIN learning_sessions s ON s.id=a.session
        WHERE a.task=%s AND a.attempt=%s""", (task["id"], task["attempt"])).fetchone()
    if session and (session["state"] != "active" or session["expired"]):
        return "session_paused" if session["state"] == "paused" else "session_stopped"
    foreground = conn.execute("""SELECT 1 FROM tasks WHERE project=%s AND kind IN ('prompt','workflow')
        AND status='queued' AND available_at<=clock_timestamp() LIMIT 1""", (task["project"],)).fetchone()
    return "foreground_work" if foreground else None


def public_sessions(conn, project, workers):
    rows = conn.execute("""SELECT s.*, clock_timestamp() AS now, coalesce(a.attempts,0) AS attempts,
          coalesce(a.completed,0) AS completed, coalesce(a.reserved_tokens,0) AS reserved_tokens,
          coalesce(a.reported_tokens,0) AS reported_tokens,coalesce(a.unknown_tokens,0) AS unknown_tokens,
          coalesce(a.inflight_ms,0)::int AS inflight_ms,
          coalesce(a.passed,0) AS passed, coalesce(a.failed,0) AS failed,
          coalesce(a.experiments,ARRAY[]::text[]) AS experiments
        FROM learning_sessions s LEFT JOIN LATERAL (
            SELECT count(*) AS attempts,count(*) FILTER (WHERE a.outcome='succeeded') AS completed,
                sum(a.reserved_tokens) AS reserved_tokens,sum(a.reported_tokens) AS reported_tokens,
                count(*) FILTER (WHERE a.reported_tokens IS NULL) AS unknown_tokens,
                sum(greatest(0,a.reserved_seconds*1000-ceil(extract(epoch FROM clock_timestamp()-a.started_at)*1000)))
                    FILTER (WHERE a.settled_ms IS NULL AND t.status='leased'
                            AND t.attempt=a.attempt AND t.lease_until>clock_timestamp()) AS inflight_ms,
                count(*) FILTER (WHERE a.outcome='succeeded' AND t.result->'scores'->0->>'passed'='true') AS passed,
                count(*) FILTER (WHERE a.outcome='succeeded' AND t.result->'scores'->0->>'passed'='false') AS failed,
                array_agg(DISTINCT a.experiment) AS experiments
            FROM learning_session_attempts a LEFT JOIN tasks t ON t.id=a.task WHERE a.session=s.id
        ) a ON true WHERE s.project=%s ORDER BY s.created_at DESC LIMIT 12""", (project,)).fetchall()
    result = []
    for index, item in enumerate(rows):
        now = item.pop("now")
        state, reason = item["state"], item["reason"]
        job = inflight(conn, item["id"]) if index == 0 else None
        if state in ("active", "paused") and item["expires_at"] <= now:
            state, reason = "expired", "session_expired"
        if state == "active":
            state = "running" if job else "waiting"
            if not job:
                requested = item["worker"] or affinity(conn, project)
                online = [w for w in workers if w["online"] and (not requested or w["id"] == requested)]
                blockers = [blocker(item, w) for w in online]
                reason = (((reason or "waiting_for_work") if None in blockers else blockers[0]) if blockers
                          else ("waiting_for_selected_worker" if requested else "no_online_worker"))
        checkpoint = (job["checkpoint"] or {}) if job else {}
        draining = bool(job and (state != "running" or checkpoint.get("phase") == "draining"))
        if draining and state == "running":
            reason = checkpoint.get("reason")
        if draining:
            reason = reason or "draining"
        elapsed = max(0, int(((item["ended_at"] or min(now, item["expires_at"])) - item["created_at"]).total_seconds()))
        charged_ms = item.pop("charged_ms")
        active_ms = max(0, charged_ms - item.pop("inflight_ms"))
        overhead_ms = item.pop("overhead_ms")
        spent = active_ms // 1000
        result.append({**item, "state": state, "reason": reason, "draining": draining, "drain_seconds": max(0, int((job["deadline"] - now).total_seconds())) if draining else 0,
                       "active_seconds": spent, "active_ms": active_ms, "compute_seconds": max(0, active_ms - overhead_ms) // 1000,
                       "remaining_seconds": (item["duration_seconds"] * 1000 - charged_ms) // 1000,
                       "waiting_seconds": max(0, elapsed - spent),
                       "active_worker": job["worker"] if job else None, "active_model": job["model"] if job else None,
                       "active_hypothesis": job["hypothesis"] if job else None})
    return result
