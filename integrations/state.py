"""Project-bound integration state and one-use external action approvals."""

from datetime import datetime, timedelta, timezone
import re
import uuid

from memory.store import decoded, now
from security.integration_vault import redact, variants

from .sdk import IntegrationError, canonical

_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_TTL = 300


def integration_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid integration identifier")
    return value


class IntegrationState:
    def __init__(self, store, vault):
        self.store = store
        self.db = store._db
        self.vault = vault

    def recover(self):
        with self.store._write():
            self.db.execute("UPDATE integration_approvals SET status='interrupted' WHERE status='executing'")
            self.db.execute("UPDATE integration_approvals SET status='invalidated' WHERE status='pending'")

    def _project(self, project):
        self.store.conversations.project(project)

    def _get(self, project, key):
        return decoded(self.db.execute(
            "SELECT * FROM project_integrations WHERE project=? AND id=?", (project, integration_id(key)),
        ).fetchone(), "config")

    def get(self, project, key):
        with self.store._lock:
            return self._get(project, key)

    def list(self, project):
        with self.store._lock:
            self._project(project)
            return [decoded(row, "config") for row in self.db.execute(
                "SELECT * FROM project_integrations WHERE project=? ORDER BY id", (project,),
            )]

    def install(self, project, key, kind, config, actor):
        integration_id(key)
        with self.store._write():
            self._project(project)
            if self.db.execute("SELECT count(*) FROM project_integrations WHERE project=?", (project,)).fetchone()[0] >= 16:
                raise IntegrationError("limit", "Project integration limit reached")
            row = self.db.execute(
                "INSERT OR IGNORE INTO project_integrations VALUES(?,?,?,?,1,?,0,NULL,?)",
                (project, key, kind, canonical(config, max_bytes=48_000), uuid.uuid4().hex, now()),
            )
            if not row.rowcount:
                raise IntegrationError("conflict", "Integration already exists")
            self._audit(actor, "install", project, key)
            return self._get(project, key)

    def _invalidate(self, project, key):
        self.db.execute(
            """UPDATE integration_approvals SET status='invalidated'
               WHERE project=? AND integration=? AND status='pending'""", (project, key),
        )

    def _audit(self, actor, action, project, key, **fields):
        self.store._audit(actor, "integration." + action, {"project": project, "integration": key, **fields})

    def configure(self, project, key, config, actor, *, epoch):
        with self.store._write():
            previous = self._get(project, key)
            if previous["epoch"] != epoch:
                raise IntegrationError("conflict", "The integration was replaced during this update")
            self.db.execute(
                """UPDATE project_integrations SET config=?, revision=revision+1, enabled=0,
                   credential_ref=NULL, updated_at=? WHERE project=? AND id=?""",
                (canonical(config, max_bytes=48_000), now(), project, key),
            )
            self._invalidate(project, key)
            self._audit(actor, "configure", project, key)
            result = self._get(project, key)
        self.vault.remove(previous["credential_ref"])
        return result

    def enable(self, project, key, enabled, actor):
        with self.store._write():
            self._get(project, key)
            self.db.execute(
                """UPDATE project_integrations SET enabled=?,revision=revision+1,updated_at=?
                   WHERE project=? AND id=?""", (int(enabled), now(), project, key),
            )
            self._invalidate(project, key)
            self._audit(actor, "enable" if enabled else "disable", project, key)
            return self._get(project, key)

    def rotate(self, project, key, secret, actor):
        ref = self.vault.put(secret) if secret is not None else None
        try:
            with self.store._write():
                previous = self._get(project, key)
                self.db.execute(
                    """UPDATE project_integrations SET credential_ref=?, revision=revision+1,updated_at=?
                       WHERE project=? AND id=?""", (ref, now(), project, key),
                )
                self._invalidate(project, key)
                self._audit(actor, "credential.rotate", project, key)
                result = self._get(project, key)
        except BaseException:
            self.vault.remove(ref)
            raise
        self.vault.remove(previous["credential_ref"])
        return result

    def remove(self, project, key, actor):
        with self.store._write():
            previous = self._get(project, key)
            self.db.execute("DELETE FROM project_integrations WHERE project=? AND id=?", (project, key))
            self._invalidate(project, key)
            self._audit(actor, "remove", project, key)
        self.vault.remove(previous["credential_ref"])

    @staticmethod
    def _approval(row):
        data = decoded(row, "arguments", "destinations", "result", "error")
        if data["status"] == "pending" and data["expires_at"] <= now():
            data["status"] = "expired"
        data.pop("epoch")
        return data

    def approval(self, project, key):
        with self.store._lock:
            return self._approval(self.db.execute(
                "SELECT * FROM integration_approvals WHERE project=? AND id=?", (project, key),
            ).fetchone())

    def approvals(self, project):
        with self.store._lock:
            self._project(project)
            return [self._approval(row) for row in self.db.execute(
                """SELECT * FROM integration_approvals WHERE project=?
                   ORDER BY (status='pending' AND expires_at>?) DESC,created_at DESC LIMIT 40""", (project, now()),
            )]

    def request(self, profile, capability, arguments, actor):
        project, key = profile["project"], profile["id"]
        identifier = uuid.uuid4().hex
        with self.store._write():
            current = self._get(project, key)
            if (not current["enabled"] or current["epoch"] != profile["epoch"]
                    or current["revision"] != profile["revision"]):
                raise IntegrationError("invalidated", "The integration is disabled or its configuration changed")
            private = ()
            if current["credential_ref"]:
                try:
                    private = variants(self.vault.get(current["credential_ref"]))
                except (OSError, ValueError) as error:
                    raise IntegrationError("credential_unavailable", "The integration credential is unavailable") from error
            if redact(arguments, private) != arguments:
                raise IntegrationError("sensitive_input", "Use the credential store for credentials")
            timestamp = now()
            if self.db.execute(
                """SELECT count(*) FROM integration_approvals WHERE project=?
                   AND status='pending' AND expires_at>?""", (project, timestamp),
            ).fetchone()[0] >= 32:
                raise IntegrationError("limit", "Project pending approval limit reached")
            expiry = (datetime.now(timezone.utc) + timedelta(seconds=_TTL)).isoformat(timespec="microseconds")
            self.db.execute(
                """INSERT INTO integration_approvals VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,NULL,NULL)""",
                (identifier, project, key, current["epoch"], current["revision"], capability.name, capability.effect,
                 canonical(arguments, max_bytes=32_000), canonical(list(capability.destinations), max_bytes=24_000),
                 capability.description or capability.title, timestamp, expiry),
            )
            self._audit(actor, "request", project, key, approval=identifier, capability=capability.name)
            return self.approval(project, identifier)

    def claim(self, project, key, approve, actor):
        with self.store._write():
            raw = self.db.execute(
                "SELECT * FROM integration_approvals WHERE project=? AND id=?", (project, key),
            ).fetchone()
            item = self._approval(raw)
            if raw["status"] != "pending":
                raise IntegrationError("conflict", "Approval has already been resolved")
            destination, secret = None, None
            if item["status"] == "expired":
                state = "expired"
            elif not approve:
                state = "denied"
            else:
                try:
                    profile = self._get(project, raw["integration"])
                except KeyError:
                    profile = None
                if (profile and profile["enabled"] and profile["epoch"] == raw["epoch"]
                        and profile["revision"] == raw["revision"]):
                    destination = profile
                    if profile["credential_ref"]:
                        try:
                            secret = self.vault.get(profile["credential_ref"])
                        except (OSError, ValueError) as error:
                            raise IntegrationError("credential_unavailable", "The integration credential is unavailable") from error
                    state = "executing"
                else:
                    state = "invalidated"
            self.db.execute("UPDATE integration_approvals SET status=? WHERE id=?", (state, key))
            self._audit(actor, state, project, raw["integration"], approval=key)
            item["status"] = state
            return item, destination, secret

    def finish(self, item, actor, *, result=None, error=None, note=None):
        project, key = item["project"], item["id"]
        state = "failed" if error else "completed"
        with self.store._write():
            if note:
                note_id = self.store._insert_note(project, "private", "user", note["title"], note["report"], "document")
                result = dict(result, note_id=note_id)
            fields = (state, None if result is None else canonical(result), None if error is None else canonical(error))
            row = self.db.execute(
                "UPDATE integration_approvals SET status=?,result=?,error=? WHERE id=? AND status='executing'",
                (*fields, key),
            )
            if not row.rowcount:
                raise IntegrationError("conflict", "The integration receipt could not be recorded")
            self._audit(actor, state, project, item["integration"], approval=key)
        return self.approval(project, key)
