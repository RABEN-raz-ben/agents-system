"""Authentication and project permissions for installations joined to a coordinator."""

from contextlib import contextmanager
from hashlib import sha256
from hmac import compare_digest
import secrets

from .contracts import KINDS, bounded, matching
from .db import ClusterError
from .queue import Queue, _QUEUE_REASON, _REQUEST_KEY, _event, _scope, _task_view
from .routing import ONLINE_SECONDS
from .shared import SharedConflict, SharedStore, canonical, content_digest, validate_knowledge, validate_receipt


IDENTIFIER = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
PROJECT = r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}"
CLUSTER_ID = r"[a-f0-9]{32}"
TOKEN = r"[A-Za-z0-9_-]{43}"
PERMISSIONS = frozenset({"read", "submit", "share"})
INVITATION_MINUTES = 30
MAX_PENDING_EVALUATIONS = 60


def _fingerprint(token):
    return sha256(token.encode()).hexdigest()


def _owners(member_id, browser):
    return (None, member_id) if browser else (member_id, None)


class _Transaction:
    """Reuse the authorization transaction for the downstream storage operation."""

    def __init__(self, connection, database):
        self.connection = connection
        self.storage_budget = database.storage_budget

    @contextmanager
    def transaction(self):
        yield self.connection


def _view(cluster_id, row):
    return {
        "cluster_id": cluster_id,
        "member_id": row["id"],
        "worker_id": row["worker_id"],
        "projects": row["projects"],
        "permissions": row["permissions"],
    }


class Membership:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _cluster(conn):
        row = conn.execute("SELECT id FROM cluster_identity WHERE singleton").fetchone()
        if not row:
            raise ClusterError("schema_unready")
        return row["id"]

    def identity(self):
        with self.db.transaction() as conn:
            return {"cluster_id": self._cluster(conn), "name": "Relay", "protocol": 1}

    @staticmethod
    def _serialize_enrollment(conn):
        conn.execute("SELECT pg_advisory_xact_lock(712558420203)")

    @staticmethod
    def _member(conn, member_id, *, lock=False):
        return conn.execute(
            """SELECT m.*, ARRAY(SELECT project FROM cluster_member_projects WHERE member_id=m.id
                                      ORDER BY project) AS projects
               FROM cluster_members m WHERE id=%s""" + (" FOR SHARE" if lock else ""),
            (member_id,),
        ).fetchone()

    def issue(self, member_id, worker_id, projects, permissions, kinds, max_parallel=1, max_tokens=12000):
        matching(member_id, IDENTIFIER)
        matching(worker_id, IDENTIFIER)
        if (member_id == worker_id or type(permissions) not in {list, tuple} or len(permissions) > len(PERMISSIONS)
                or any(type(item) is not str or item not in PERMISSIONS for item in permissions)):
            raise ClusterError("invalid_input")
        projects, kinds = _scope(projects, kinds, max_parallel, max_tokens)
        for project in projects:
            matching(project, PROJECT)
        permissions = sorted(set(permissions) | {"read"})
        token = secrets.token_urlsafe(32)
        with self.db.transaction() as conn:
            self._serialize_enrollment(conn)
            cluster_id = self._cluster(conn)
            if {row["id"] for row in conn.execute("SELECT id FROM projects WHERE id=ANY(%s)", (projects,))} != set(projects):
                raise ClusterError("not_found")
            if (self._member(conn, member_id) or conn.execute("SELECT id FROM workers WHERE id=%s", (worker_id,)).fetchone()
                    or conn.execute("""SELECT 1 FROM cluster_invitations WHERE redeemed_at IS NULL
                                       AND revoked_at IS NULL AND expires_at > clock_timestamp()
                                       AND (member_id=%s OR worker_id=%s)""", (member_id, worker_id)).fetchone()):
                raise ClusterError("conflict")
            conn.execute("DELETE FROM cluster_invitations WHERE expires_at <= clock_timestamp()")
            if conn.execute("SELECT count(*) AS count FROM cluster_invitations").fetchone()["count"] >= 128:
                raise ClusterError("capacity")
            result = conn.execute(
                """INSERT INTO cluster_invitations(code_hash,member_id,worker_id,projects,permissions,kinds,max_parallel,max_tokens,expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+make_interval(mins => %s)) RETURNING expires_at""",
                (_fingerprint(token), member_id, worker_id, projects, permissions, kinds, max_parallel, max_tokens,
                 INVITATION_MINUTES),
            ).fetchone()
            _event(conn, "cluster_invitation_issued", worker=worker_id)
        return {"cluster_id": cluster_id, "code": token, **result}

    def exchange(self, code, cluster_id, member_token, worker_token):
        for token in (code, member_token, worker_token):
            matching(token, TOKEN)
        matching(cluster_id, CLUSTER_ID)
        if len({code, member_token, worker_token}) != 3:
            raise ClusterError("invalid_input")
        member_hash = _fingerprint(member_token)
        worker_hash = _fingerprint(worker_token)
        with self.db.transaction() as conn:
            self._serialize_enrollment(conn)
            if cluster_id != self._cluster(conn):
                raise ClusterError("conflict")
            invite = conn.execute(
                """SELECT * FROM cluster_invitations WHERE code_hash=%s AND revoked_at IS NULL
                   AND expires_at > clock_timestamp() FOR UPDATE""",
                (_fingerprint(code),),
            ).fetchone()
            if not invite:
                raise ClusterError("unauthorized")
            if invite["redeemed_at"]:
                member = self._member(conn, invite["member_id"], lock=True)
                worker = conn.execute("SELECT credential_hash FROM workers WHERE id=%s",
                                      (invite["worker_id"],)).fetchone()
                if (not member or member["revoked_at"] or member["worker_id"] != invite["worker_id"] or not worker
                        or not compare_digest(member_hash, member["credential_hash"])
                        or not compare_digest(worker_hash, worker["credential_hash"])):
                    raise ClusterError("unauthorized")
                return _view(cluster_id, member)
            Queue(self.db).enroll_in(conn, invite["worker_id"], invite["projects"], invite["kinds"],
                                     invite["max_parallel"], invite["max_tokens"], token=worker_token)
            member = dict(id=invite["member_id"], worker_id=invite["worker_id"],
                          projects=invite["projects"], permissions=invite["permissions"])
            conn.execute(
                "INSERT INTO cluster_members(id,worker_id,credential_hash,permissions) VALUES (%s,%s,%s,%s)",
                (member["id"], member["worker_id"], member_hash, member["permissions"]),
            )
            for project in member["projects"]:
                conn.execute("INSERT INTO cluster_member_projects(member_id,project) VALUES (%s,%s)",
                             (member["id"], project))
            conn.execute("UPDATE cluster_invitations SET redeemed_at=clock_timestamp() WHERE code_hash=%s",
                         (_fingerprint(code),))
            _event(conn, "cluster_member_joined", worker=member["worker_id"])
            return _view(cluster_id, member)

    @contextmanager
    def access(self, member_id, token, cluster_id, *, project=None, permission="read"):
        matching(member_id, IDENTIFIER)
        matching(token, TOKEN)
        matching(cluster_id, CLUSTER_ID)
        if project is not None:
            matching(project, PROJECT)
        with self.db.transaction() as conn:
            if cluster_id != self._cluster(conn):
                raise ClusterError("conflict")
            member = self._member(conn, member_id, lock=True)
            if (not member or member["revoked_at"] or not compare_digest(member["credential_hash"], _fingerprint(token))
                    or permission not in member["permissions"]
                    or project is not None and project not in member["projects"]):
                raise ClusterError("unauthorized")
            yield _Transaction(conn, self.db), _view(cluster_id, member)

    def members(self):
        with self.db.transaction() as conn:
            return conn.execute(
                """SELECT id AS member_id,worker_id,permissions,created_at,revoked_at,
                          ARRAY(SELECT project FROM cluster_member_projects WHERE member_id=m.id ORDER BY project) AS projects
                   FROM cluster_members m ORDER BY created_at DESC,id LIMIT 100""",
            ).fetchall()

    def revoke(self, member_id):
        matching(member_id, IDENTIFIER)
        with self.db.transaction() as conn:
            self._serialize_enrollment(conn)
            revoked = conn.execute(
                """UPDATE cluster_invitations SET revoked_at=clock_timestamp()
                   WHERE member_id=%s AND revoked_at IS NULL AND redeemed_at IS NULL AND expires_at > clock_timestamp()""",
                (member_id,),
            )
            member = conn.execute(
                "UPDATE cluster_members SET revoked_at=clock_timestamp() WHERE id=%s AND revoked_at IS NULL RETURNING worker_id",
                (member_id,),
            ).fetchone()
            if not member:
                if revoked.rowcount or self._member(conn, member_id):
                    return {"member_id": member_id, "revoked": True}
                raise ClusterError("not_found")
            worker = member["worker_id"]
            conn.execute(
                "UPDATE workers SET active=false,credential_hash=%s,last_seen=NULL WHERE id=%s",
                (_fingerprint(secrets.token_urlsafe(32)), worker),
            )
            conn.execute(
                """UPDATE tasks SET status=CASE WHEN attempt < max_attempts THEN 'queued' ELSE 'failed' END,
                      lease_hash=NULL,lease_until=NULL,attempt_deadline=NULL,available_at=clock_timestamp(),
                      updated_at=clock_timestamp(),error='worker_revoked'
                   WHERE worker_id=%s AND status='leased'""",
                (worker,),
            )
            _event(conn, "cluster_member_revoked", worker=worker)
            return {"member_id": member_id, "revoked": True}

    @staticmethod
    def workers(conn, project):
        return conn.execute(
            """SELECT w.id,active,last_seen,hardware,models,revision,kinds,max_parallel,max_tokens,
                      active AND coalesce(last_seen>clock_timestamp()-make_interval(secs=>%s),false) AS available
               FROM workers w WHERE EXISTS(SELECT 1 FROM memberships WHERE worker_id=w.id AND project=%s)
               ORDER BY id LIMIT 64""", (ONLINE_SECONDS, project),
        ).fetchall()

    @staticmethod
    def tasks(conn, project, member_id, *, browser=False):
        rows = conn.execute(
            f"""SELECT t.id,t.project,t.kind,t.status,t.attempt,t.worker_id,t.created_at,t.updated_at,t.error,
                       t.checkpoint,t.selected_model,t.available_at,{_QUEUE_REASON},
                      coalesce(m.member_id=%s OR m.control_user_id=%s,false) AS owned
               FROM tasks t LEFT JOIN cluster_member_tasks m ON m.task_id=t.id
               WHERE t.project=%s ORDER BY t.created_at DESC,t.id LIMIT 60""",
            (ONLINE_SECONDS, *_owners(member_id, browser), project),
        ).fetchall()
        return [dict(_task_view(row), owned=row["owned"]) for row in rows]

    @staticmethod
    def _owns_task(conn, task_id, member_id, browser):
        return conn.execute(
            "SELECT 1 FROM cluster_member_tasks WHERE task_id=%s AND (member_id=%s OR control_user_id=%s)",
            (task_id, *_owners(member_id, browser)),
        ).fetchone() is not None

    @staticmethod
    def task(database, project, member_id, task_id, *, browser=False):
        view = Queue(database).task(project, task_id)
        return dict(view, owned=Membership._owns_task(database.connection, task_id, member_id, browser))

    @staticmethod
    def enqueue(database, member_id, project, *, browser=False, **job):
        if job["kind"] not in KINDS - {"fixture", "learning"}:
            raise ClusterError("invalid_input")
        client_key = matching(job.pop("request_key"), _REQUEST_KEY)
        namespace = "web:" if browser else "member:"
        key = namespace + _fingerprint(member_id + "\0" + client_key)
        task = Queue(database).enqueue(project, key, **job)
        database.connection.execute(
            """INSERT INTO cluster_member_tasks(task_id,member_id,control_user_id)
               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
            (task["id"], *_owners(member_id, browser)),
        )
        return task

    @staticmethod
    def cancel(database, member_id, project, task_id, *, browser=False):
        if not Membership._owns_task(database.connection, task_id, member_id, browser):
            raise ClusterError("unauthorized")
        return Queue(database).cancel(project, task_id)

    @staticmethod
    def share_knowledge(database, member_id, project, item_id, record, expected_version, *, browser=False):
        validate_knowledge(record)
        if record["verification"] != "unverified":
            raise ClusterError("unauthorized")
        namespace = "web-" if browser else "member-"
        actor = namespace + _fingerprint(member_id)[:32]
        SharedStore._project(database.connection, project, lock=True)
        existing = database.connection.execute(
            "SELECT actor,body FROM knowledge WHERE project=%s AND id=%s", (project, item_id)
        ).fetchone()
        if (existing and (existing["actor"] != actor or not existing["body"]
                          or existing["body"]["verification"] != "unverified")):
            raise ClusterError("unauthorized")
        return SharedStore(database).put_knowledge(project, item_id, record, expected_version, actor)

    @staticmethod
    def submit_evaluation(conn, member_id, project, receipt, *, browser=False):
        validate_receipt(receipt)
        digest = content_digest(receipt)
        SharedStore._project(conn, project, lock=True)
        existing = conn.execute(
            """SELECT id,member_id,control_user_id,digest FROM cluster_evaluation_submissions
               WHERE project=%s AND id=%s""",
            (project, receipt["id"]),
        ).fetchone()
        if existing:
            owners = (existing["member_id"], existing["control_user_id"])
            if owners != _owners(member_id, browser) or existing["digest"] != digest:
                raise SharedConflict("Evaluation submission differs")
            return {"id": existing["id"], "digest": digest}
        pending = conn.execute(
            "SELECT count(*) AS count FROM cluster_evaluation_submissions WHERE project=%s AND published_at IS NULL",
            (project,),
        ).fetchone()
        if pending["count"] >= MAX_PENDING_EVALUATIONS:
            raise ClusterError("capacity")
        conn.execute(
            """INSERT INTO cluster_evaluation_submissions(project,id,member_id,control_user_id,digest,body)
               VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
            (project, receipt["id"], *_owners(member_id, browser), digest, canonical(receipt)),
        )
        _event(conn, "member_evaluation_pending", project=project)
        return {"id": receipt["id"], "digest": digest}

    def pending_evaluations(self, project, limit=20):
        matching(project, PROJECT)
        bounded(limit, 1, MAX_PENDING_EVALUATIONS)
        with self.db.transaction() as conn:
            SharedStore._project(conn, project)
            return conn.execute(
                """SELECT id,member_id,control_user_id,digest,body,submitted_at FROM cluster_evaluation_submissions
                   WHERE project=%s AND published_at IS NULL ORDER BY submitted_at DESC,id LIMIT %s""", (project, limit),
            ).fetchall()

    def publish_evaluation(self, project, run_id, digest):
        matching(project, PROJECT)
        matching(run_id, CLUSTER_ID)
        matching(digest, r"[a-f0-9]{64}")
        with self.db.transaction() as conn:
            SharedStore._project(conn, project, lock=True)
            pending = conn.execute(
                """SELECT * FROM cluster_evaluation_submissions
                   WHERE project=%s AND id=%s FOR UPDATE""", (project, run_id),
            ).fetchone()
            if not pending:
                raise ClusterError("not_found")
            if not compare_digest(pending["digest"], digest):
                raise SharedConflict("Evaluation differs from the reviewed submission")
            store = SharedStore(_Transaction(conn, self.db))
            if pending["published_at"]:
                return store.evaluation(project, run_id)
            result = store.put_feedback(project, pending["body"], "admin")
            conn.execute(
                """UPDATE cluster_evaluation_submissions SET published_at=clock_timestamp(),body=NULL
                   WHERE project=%s AND id=%s""",
                (project, run_id),
            )
            _event(conn, "member_evaluation_published", project=project)
            return result
