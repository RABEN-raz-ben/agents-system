"""Operator-scoped control of the personal Mac Worker and its learning allowance."""

from dataclasses import dataclass
import re

from .db import ClusterError


_UTC_DAY = "(transaction_timestamp() AT TIME ZONE 'UTC')::date"
_CONTROLLER_GRACE_SECONDS = 150
_MODEL_NAME = "qwen2.5:7b"
_MODEL_DIGEST = "sha256:845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e"


@dataclass(frozen=True)
class PersonalLearningScope:
    project: str
    worker_id: str
    model_digest: str

    @classmethod
    def from_env(cls, env):
        from .contracts import DIGEST, KEY

        project = env.get("RELAY_PERSONAL_LEARNING_PROJECT")
        worker = env.get("RELAY_PERSONAL_LEARNING_WORKER_ID")
        if project is None and worker is None:
            return None
        digest = env.get("RELAY_PERSONAL_LEARNING_MODEL_DIGEST", _MODEL_DIGEST)
        if (not isinstance(project, str) or not re.fullmatch(KEY, project)
                or not isinstance(worker, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", worker)
                or not isinstance(digest, str) or not re.fullmatch(DIGEST, digest)):
            raise ClusterError("invalid_configuration")
        return cls(project, worker, digest)

    def pin_models(self, models):
        return [model for model in models if (model["name"], model["digest"]) == (_MODEL_NAME, self.model_digest)
                and model["provider"] == "local"]

    def enrolled(self, conn, worker):
        if worker["id"] != self.worker_id or worker["kinds"] != ["learning"] or worker["max_parallel"] != 1:
            return False
        membership = conn.execute("SELECT project FROM memberships WHERE worker_id=%s", (self.worker_id,)).fetchall()
        return membership == [{"project": self.project}]


def scope_for(db, project):
    scope = db.personal_learning
    if scope and scope.project == project:
        return scope
    return None


def checked_scope(db, project):
    scope = scope_for(db, project)
    if scope is None:
        raise ClusterError("not_found")
    return scope


def _enabled(policy):
    return bool(policy and policy["enabled"] and policy["adaptive_enabled"])


def controller_poll(db, worker_id, running):
    scope = db.personal_learning
    if scope is None or worker_id != scope.worker_id:
        raise ClusterError("unauthorized")
    with db.transaction() as conn:
        worker = conn.execute("SELECT id,active,kinds,max_parallel FROM workers WHERE id=%s FOR SHARE",
                              (worker_id,)).fetchone()
        if not worker or not scope.enrolled(conn, worker):
            raise ClusterError("unauthorized")
        conn.execute("""INSERT INTO personal_learning_controllers(project,worker_id,running,last_check_at)
            VALUES (%s,%s,%s,clock_timestamp()) ON CONFLICT(project) DO UPDATE
            SET worker_id=EXCLUDED.worker_id,running=EXCLUDED.running,last_check_at=EXCLUDED.last_check_at""",
                     (scope.project, worker_id, running))
        policy = conn.execute("SELECT enabled,adaptive_enabled FROM learning_policies WHERE project=%s",
                              (scope.project,)).fetchone()
        return {"enabled": worker["active"] and _enabled(policy)}


def _ordinary_remaining(conn, project):
    row = conn.execute(f"""SELECT least(
        p.daily_tokens-coalesce(pu.reserved_tokens,0),
        c.daily_tokens-coalesce(cu.reserved_tokens,0)
        ) AS remaining FROM projects p CROSS JOIN cluster_policy c
        LEFT JOIN daily_usage pu ON pu.day={_UTC_DAY} AND pu.scope=p.id
        LEFT JOIN daily_usage cu ON cu.day={_UTC_DAY} AND cu.scope='*'
        WHERE p.id=%s""", (project,)).fetchone()
    return max(0, row["remaining"])


def budget_epoch(conn, project):
    row = conn.execute(f"""SELECT {_UTC_DAY} AS day,
        (({_UTC_DAY}+1)::timestamp AT TIME ZONE 'UTC') AS reset_at,
        coalesce((SELECT reservation_offset FROM learning_quota_resets
            WHERE project=%s AND day={_UTC_DAY}),0) AS reservation_offset""", (project,)).fetchone()
    return f'{row["day"]}:{row["reservation_offset"]}', row["reset_at"]


def _available(batch_budget, ordinary_remaining):
    shared = max(0, batch_budget["cluster"]["limit"] - batch_budget["cluster"]["reserved"])
    return min(shared, ordinary_remaining)


def reset_allowed(budget, ordinary_remaining, batch_tokens):
    project = budget["project"]
    available = _available(budget, ordinary_remaining)
    return (project["reserved"] > 0 and min(project["limit"], available) >= batch_tokens
            and available > project["limit"] - project["reserved"])


def reset_quota(db, project, epoch, reserved):
    from .learning import TOKENS, _audit, _budget

    checked_scope(db, project)
    with db.transaction() as conn:
        # The lease reservation path takes this same lock before reading usage.
        conn.execute("SELECT pg_advisory_xact_lock(712558420205)")
        current_epoch, _ = budget_epoch(conn, project)
        budget = _budget(conn, project)
        current = budget["project"]
        if epoch != current_epoch or reserved != current["reserved"]:
            raise ClusterError("conflict")
        if not reset_allowed(budget, _ordinary_remaining(conn, project), TOKENS):
            raise ClusterError("capacity")
        conn.execute(f"""INSERT INTO learning_quota_resets(project,day,reservation_offset)
            VALUES (%s,{_UTC_DAY},%s) ON CONFLICT(project,day) DO UPDATE
            SET reservation_offset=EXCLUDED.reservation_offset""", (project, current["lifetime_reserved"]))
        _audit(conn, project, "learning_quota_reset")


def status(conn, scope, policy, workers, budget):
    from .learning_protocol import TOKENS

    row = conn.execute("""SELECT c.running,c.last_check_at,
        c.last_check_at>clock_timestamp()-make_interval(secs=>%s) AS reachable,
        EXISTS(SELECT 1 FROM tasks WHERE project=c.project AND worker_id=c.worker_id
            AND kind='learning' AND status='leased' AND attempt_deadline>clock_timestamp()
            AND (learning_grading OR lease_until>clock_timestamp())) AS leased
        FROM personal_learning_controllers c WHERE c.project=%s AND c.worker_id=%s""",
                       (_CONTROLLER_GRACE_SECONDS, scope.project, scope.worker_id)).fetchone()
    worker = next((worker for worker in workers if worker["id"] == scope.worker_id), None)
    enabled = _enabled(policy)
    reachable = bool(row and row["reachable"])
    running = bool(row and row["running"] and reachable)
    leased = bool(row and row["leased"])
    ordinary_remaining = _ordinary_remaining(conn, scope.project)
    shared_remaining = _available(budget, ordinary_remaining)
    available_after_reset = min(budget["project"]["limit"], shared_remaining)
    available = max(0, min(budget["project"]["limit"] - budget["project"]["reserved"], shared_remaining))
    reason = None
    if not enabled:
        state = "stopping" if running or leased else "off"
    elif leased:
        state = "running"
    elif not reachable:
        state = "offline"
    elif not running:
        state = "starting"
    elif not worker or not worker["eligible"]:
        state = "blocked"
        reason = (worker or {}).get("hardware", {}).get("learning", {}).get("reason")
    elif available < TOKENS:
        state = "waiting_quota"
        reason = "shared_quota" if shared_remaining < TOKENS else "project_quota"
    else:
        state = "idle"
    return {"worker_id": scope.worker_id, "model": _MODEL_NAME, "enabled": enabled, "status": state,
            "reason": reason, "last_check_at": row["last_check_at"] if row else None, "batch_tokens": TOKENS,
            "available": available, "available_after_reset": available_after_reset, "ordinary_remaining": ordinary_remaining,
            "can_reset": reset_allowed(budget, ordinary_remaining, TOKENS)}
