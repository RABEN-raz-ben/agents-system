"""Project-scoped browser identities for the hosted Coordinator."""

from contextlib import contextmanager
import re
import secrets

from .contracts import matching
from .db import ClusterError
from .membership import IDENTIFIER, PERMISSIONS, PROJECT, TOKEN, Membership, _Transaction, _fingerprint


WEB_TOKEN = r"web_" + TOKEN
MAX_USERS = 100
MUTATIONS_PER_MINUTE = 45
_METADATA = "id,permissions,created_at,revoked_at,credential_hash IS NOT NULL AS credential_ready"


class ControlIdentity:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def _projects(conn, user_id):
        return [row["project"] for row in conn.execute(
            "SELECT project FROM control_user_projects WHERE user_id=%s ORDER BY project", (user_id,)
        )]

    @staticmethod
    def _validate_grants(conn, projects, permissions):
        if (type(projects) is not list or not 1 <= len(projects) <= 16
                or type(permissions) is not list or len(permissions) > len(PERMISSIONS)
                or any(type(item) is not str or item not in PERMISSIONS for item in permissions)):
            raise ClusterError("invalid_input")
        projects = sorted({matching(project, PROJECT) for project in projects})
        registered = {row["id"] for row in conn.execute(
            "SELECT id FROM projects WHERE id=ANY(%s)", (projects,)
        )}
        if registered != set(projects):
            raise ClusterError("not_found")
        return projects, sorted(set(permissions) | {"read"})

    @staticmethod
    def _assign_projects(conn, user_id, projects):
        conn.execute("DELETE FROM control_user_projects WHERE user_id=%s", (user_id,))
        conn.execute(
            "INSERT INTO control_user_projects(user_id,project) SELECT %s, unnest(%s::text[])",
            (user_id, projects),
        )

    @staticmethod
    def _audit(conn, action, user_id):
        conn.execute("INSERT INTO audit(action,control_user_id) VALUES (%s,%s)", (action, user_id))

    def users(self):
        with self.database.transaction() as conn:
            return conn.execute(
                f"""SELECT {_METADATA},
                          ARRAY(SELECT project FROM control_user_projects WHERE user_id=u.id ORDER BY project) AS projects
                   FROM control_users u ORDER BY created_at DESC,id LIMIT %s""",
                (MAX_USERS,),
            ).fetchall()

    def issue(self, user_id, projects, permissions):
        matching(user_id, IDENTIFIER)
        token = "web_" + secrets.token_urlsafe(32)
        with self.database.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(712558420204)")
            projects, permissions = self._validate_grants(conn, projects, permissions)
            if conn.execute("SELECT count(*) AS count FROM control_users").fetchone()["count"] >= MAX_USERS:
                raise ClusterError("capacity")
            row = conn.execute(
                f"""INSERT INTO control_users(id,credential_hash,permissions) VALUES (%s,%s,%s)
                    RETURNING {_METADATA}""",
                (user_id, _fingerprint(token), permissions),
            ).fetchone()
            self._assign_projects(conn, user_id, projects)
            self._audit(conn, "control_user_issued", user_id)
            return dict(row, projects=projects, token=token)

    def configure(self, user_id, projects, permissions):
        matching(user_id, IDENTIFIER)
        with self.database.transaction() as conn:
            projects, permissions = self._validate_grants(conn, projects, permissions)
            row = conn.execute(
                f"""UPDATE control_users SET permissions=%s WHERE id=%s AND revoked_at IS NULL
                    RETURNING {_METADATA}""",
                (permissions, user_id),
            ).fetchone()
            if not row:
                raise ClusterError("not_found")
            self._assign_projects(conn, user_id, projects)
            self._audit(conn, "control_user_grants_changed", user_id)
            return dict(row, projects=projects)

    def rotate(self, user_id):
        matching(user_id, IDENTIFIER)
        token = "web_" + secrets.token_urlsafe(32)
        with self.database.transaction() as conn:
            row = conn.execute(
                f"""UPDATE control_users SET credential_hash=%s WHERE id=%s AND revoked_at IS NULL
                    RETURNING {_METADATA}""",
                (_fingerprint(token), user_id),
            ).fetchone()
            if not row:
                raise ClusterError("not_found")
            self._audit(conn, "control_user_rotated", user_id)
            return dict(row, projects=self._projects(conn, user_id), token=token)

    def revoke(self, user_id):
        matching(user_id, IDENTIFIER)
        with self.database.transaction() as conn:
            result = conn.execute(
                """UPDATE control_users SET revoked_at=clock_timestamp(),credential_hash=NULL
                   WHERE id=%s AND revoked_at IS NULL""", (user_id,)
            )
            if result.rowcount:
                self._audit(conn, "control_user_revoked", user_id)
            elif not conn.execute("SELECT 1 FROM control_users WHERE id=%s", (user_id,)).fetchone():
                raise ClusterError("not_found")
            return {"id": user_id, "revoked": True}

    @contextmanager
    def access(self, token, *, project=None, permission="read"):
        if type(token) is not str or re.fullmatch(WEB_TOKEN, token) is None:
            raise ClusterError("invalid_credential")
        if project is not None:
            matching(project, PROJECT)
        with self.database.transaction() as conn:
            row = conn.execute(
                """SELECT id,permissions FROM control_users
                   WHERE credential_hash=%s AND revoked_at IS NULL FOR SHARE""",
                (_fingerprint(token),),
            ).fetchone()
            if not row:
                raise ClusterError("invalid_credential")
            if permission not in row["permissions"]:
                raise ClusterError("unauthorized")
            projects = self._projects(conn, row["id"])
            if project is not None and project not in projects:
                raise ClusterError("unauthorized")
            if permission != "read":
                self.database.limit_requests(conn, "web:" + row["id"], MUTATIONS_PER_MINUTE)
            yield _Transaction(conn, self.database), {
                "cluster_id": Membership._cluster(conn), "user_id": row["id"], "member_id": row["id"],
                "worker_id": None, "projects": projects, "permissions": row["permissions"],
            }

    def authenticate(self, token):
        with self.access(token) as (_, identity):
            return identity
