"""SQLite authority for approved schedules, run receipts and safe recovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from uuid import uuid4

from memory.store import checked_limit, decoded, packed, text_field

from .triggers import instant, latest_occurrence, next_occurrence, stamp, validate_trigger

MAX_SCHEDULES = 32
MAX_QUEUE = 48
MAX_HISTORY = 200
MAX_DELIVERY_KEYS = 2048
DELIVERY_PROTECTION = timedelta(seconds=601)
MAX_STEPS = 8
MAX_STEP_RESULT = 24_000
DUE_BATCH = 32
MISFIRE_GRACE = timedelta(seconds=30)
_ACTIVE = frozenset({"queued", "running"})
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_MESSAGES = {
    "completed": "Workflow completed. Open the run to inspect the step receipts.",
    "failed": "Workflow failed. Inspect the failed step and its recorded attempts.",
    "cancelled": "Workflow cancelled. Inspect any completed steps before running again.",
    "expired": "Workflow reached a deadline or its schedule expired.",
    "skipped": "Trigger skipped. Inspect the run for the reason.",
    "uncertain": "An action may already have run. Check its destination before deciding what to do next.",
    "approval_required": "An administrator decision is pending. Open Integrations to review the exact action and expiry.",
}


class AutomationError(RuntimeError):
    """An expected, structured workflow failure with a reviewed retry hint."""

    def __init__(self, code, message, *, retryable=False, uncertain=False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.uncertain = uncertain


def utc_now():
    return datetime.now(timezone.utc)


def details(code, message):
    return {"code": code, "message": message}


class AutomationStore:
    def __init__(self, store):
        self.store = store
        self.db = store._db

    def _schedule(self, project, schedule_id):
        return self._schedule_view(self.db.execute(
            "SELECT * FROM automation_schedules WHERE project=? AND id=?",
            (project, schedule_id),
        ).fetchone())

    @staticmethod
    def _schedule_view(row):
        data = decoded(row, "spec")
        data.pop("spec_hash", None)
        return data

    def get(self, project, schedule_id):
        with self.store._lock:
            return self._schedule(project, schedule_id)

    def dynamic_schedule_status(self):
        with self.store._lock:
            return [dict(row) for row in self.db.execute("""
                SELECT DISTINCT json_extract(step.value,'$.arguments.profile') AS profile,
                       a.next_due, a.status, a.id, a.project
                FROM automation_schedules AS a, json_each(a.spec,'$.steps') AS step
                WHERE json_extract(step.value,'$.action')='lab.enqueue'
                  AND json_extract(step.value,'$.arguments.profile') IN ('dynamic-standard','dynamic-deep')
                  AND a.status IN ('enabled','paused')
                  AND json_array_length(a.spec,'$.steps')=1
                ORDER BY a.next_due LIMIT 12""")]

    def list(self, project):
        with self.store._lock:
            self.store.conversations.project(project)
            return [self._schedule_view(row) for row in self.db.execute(
                """SELECT a.*, (SELECT status FROM automation_runs WHERE schedule_id=a.id
                                 ORDER BY sequence DESC LIMIT 1) AS latest_run_status
                   FROM automation_schedules a WHERE a.project=? ORDER BY a.created_at DESC,a.id""",
                (project,),
            )]

    def _audit(self, actor, verb, project=None, **fields):
        if project is not None:
            fields["project"] = project
        self.store._audit(actor, "automation." + verb, fields)

    def create(self, project, spec, actor, now):
        trigger = validate_trigger(spec["trigger"])
        title = text_field(spec["title"], "workflow title", 256).strip()
        budget = spec["budget"]
        count = budget["max_steps"]
        attempts = budget["max_attempts"]
        timeout = budget["timeout_seconds"]
        tokens = budget["max_tokens"]
        cost = budget["max_cost_usd"]
        if (type(count) is not int or not 1 <= len(spec["steps"]) <= count <= MAX_STEPS
                or type(attempts) is not int or not 1 <= attempts <= 4
                or type(timeout) is not int or not 1 <= timeout <= 240
                or type(tokens) is not int or not 0 <= tokens <= 58_000
                or type(cost) not in {int, float} or cost != 0
                or spec["misfire"] not in {"skip", "latest"}
                or not all(type(step["replay_safe"]) is bool for step in spec["steps"])):
            raise AutomationError("invalid_spec", "Workflow settings exceed the approved limits.")
        spec = dict(spec, title=title, trigger=trigger)
        identifier, timestamp = uuid4().hex, stamp(now)
        expires = instant(spec["expires_at"]) if spec.get("expires_at") else None
        if expires is not None:
            spec["expires_at"] = stamp(expires)
        encoded = packed(spec, 48_000)
        canonical = json.dumps(spec, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        fingerprint = sha256(canonical.encode("utf-8")).hexdigest()
        due = instant(trigger["at"]) if trigger["kind"] == "once" else next_occurrence(trigger, now)
        with self.store._write():
            self.store.conversations.project(project)
            previous = self.db.execute("SELECT * FROM automation_schedules WHERE project=? AND spec_hash=?",
                                       (project, fingerprint)).fetchone()
            if previous is not None:
                return self._schedule_view(previous)
            if (expires is not None and expires <= now) or (due is not None and due <= now):
                raise AutomationError("expired", "A new workflow must start and expire in the future.")
            if expires is not None and due is not None and due >= expires:
                raise AutomationError("invalid_spec", "The first occurrence must precede expiration.")
            if self.db.execute(
                "SELECT count(*) FROM automation_schedules WHERE project=?", (project,),
            ).fetchone()[0] >= MAX_SCHEDULES:
                raise AutomationError("limit", "Project workflow quota reached.")
            self.db.execute(
                """INSERT INTO automation_schedules
                   (id,project,title,spec,spec_hash,status,next_due,expires_at,created_at,updated_at)
                   VALUES(?,?,?,?,?,'enabled',?,?,?,?)""",
                (identifier, project, title, encoded, fingerprint,
                 stamp(due) if due is not None else None, spec.get("expires_at"), timestamp, timestamp),
            )
            self._audit(actor, "create", project, schedule=identifier)
            return self._schedule(project, identifier)

    def global_enabled(self):
        with self.store._lock:
            return bool(self.db.execute("SELECT enabled FROM automation_settings WHERE id=1").fetchone()[0])

    def has_dispatch_authorization(self):
        """An older schema seeded enabled=1 before any administrator used the scheduler."""
        with self.store._lock:
            switch = self.db.execute(
                "SELECT actor,action FROM audit WHERE action IN ('automation.global_enable','automation.global_disable') "
                "ORDER BY id DESC LIMIT 1").fetchone()
            if switch is not None:
                return switch["actor"] == "admin" and switch["action"] == "automation.global_enable"
            return self.db.execute(
                """SELECT 1 FROM audit a JOIN automation_schedules s
                       ON s.id=json_extract(CASE WHEN json_valid(a.detail) THEN a.detail END,'$.schedule')
                      AND s.project=json_extract(CASE WHEN json_valid(a.detail) THEN a.detail END,'$.project')
                   WHERE a.actor='admin' AND a.action IN ('automation.create','automation.resume')
                     AND s.status IN ('enabled','paused') LIMIT 1"""
            ).fetchone() is not None

    def set_global(self, enabled, actor, now):
        with self.store._write():
            self.db.execute("UPDATE automation_settings SET enabled=? WHERE id=1", (int(enabled),))
            if not enabled:
                self._halt(
                    "1=1", (), "cancelled", "global_disabled",
                    "The global automation switch was turned off.", stamp(now),
                )
            self._audit(actor, "global_enable" if enabled else "global_disable")
        return {"enabled": bool(enabled)}

    def set_enabled(self, project, schedule_id, enabled, actor, now):
        timestamp = stamp(now)
        with self.store._write():
            schedule = self._schedule(project, schedule_id)
            if schedule["status"] == "expired" or schedule["expires_at"] and schedule["expires_at"] <= timestamp:
                raise AutomationError("expired", "This schedule has expired.")
            self.db.execute("UPDATE automation_schedules SET status=?,updated_at=? WHERE id=?",
                            ("enabled" if enabled else "paused", timestamp, schedule_id))
            self._audit(actor, "resume" if enabled else "pause", project, schedule=schedule_id)
            return self._schedule(project, schedule_id)

    def _run(self, row, detail):
        data = decoded(row, "event", "error")
        data.pop("sequence", None)
        if detail:
            data["steps"] = [decoded(step, "result", "error") for step in self.db.execute(
                """SELECT step_id AS id,position,status,attempts,result,error,started_at,finished_at
                   FROM automation_run_steps WHERE run_id=? ORDER BY position""", (data["id"],),
            )]
        return data

    def run(self, project, run_id, detail=True):
        with self.store._lock:
            return self._run(self.db.execute(
                """SELECT r.*,a.project,a.title FROM automation_runs r
                   JOIN automation_schedules a ON a.id=r.schedule_id
                   WHERE a.project=? AND r.id=?""", (project, run_id),
            ).fetchone(), detail)

    def runs(self, project, limit=50):
        with self.store._lock:
            self.store.conversations.project(project)
            return [self._run(row, False) for row in self.db.execute(
                """SELECT r.*,a.project,a.title FROM automation_runs r
                   JOIN automation_schedules a ON a.id=r.schedule_id WHERE a.project=?
                   ORDER BY r.sequence DESC LIMIT ?""", (project, checked_limit(limit, 100)),
            )]

    def _notice(self, run_id, status, timestamp):
        if status == "completed" and self.db.execute(
            """SELECT 1 FROM automation_run_steps WHERE run_id=? AND status='completed'
               AND json_extract(result,'$.status')='approval_required'
               AND json_type(result,'$.approval_id')='text'""", (run_id,),
        ).fetchone():
            status = "approval_required"
        self.db.execute(
            "INSERT INTO automation_notices VALUES(?,?,?,?,?,NULL)",
            (uuid4().hex, run_id, status, _MESSAGES[status], timestamp),
        )

    def notifications(self, project, limit=50):
        with self.store._lock:
            self.store.conversations.project(project)
            return [dict(row) for row in self.db.execute(
                """SELECT n.*,r.schedule_id,a.project,a.title FROM automation_notices n
                   JOIN automation_runs r ON r.id=n.run_id
                   JOIN automation_schedules a ON a.id=r.schedule_id WHERE a.project=?
                   ORDER BY n.created_at DESC,n.id LIMIT ?""", (project, checked_limit(limit, 100)),
            )]

    def ack(self, project, notification_id, actor, now):
        with self.store._write():
            row = self.db.execute(
                """SELECT n.*,r.schedule_id,a.project,a.title FROM automation_notices n
                   JOIN automation_runs r ON r.id=n.run_id JOIN automation_schedules a ON a.id=r.schedule_id
                   WHERE a.project=? AND n.id=?""", (project, notification_id),
            ).fetchone()
            value = decoded(row)
            if value["read_at"] is None:
                value["read_at"] = stamp(now)
                self.db.execute("UPDATE automation_notices SET read_at=? WHERE id=?",
                                (value["read_at"], notification_id))
                self._audit(actor, "ack", project, notification=notification_id)
            return value

    def _ready_error(self, schedule, timestamp):
        if not self.global_enabled():
            return details("global_disabled", "Automations are globally disabled.")
        if schedule["status"] == "expired" or schedule["expires_at"] and schedule["expires_at"] <= timestamp:
            return details("expired", "The schedule has expired.")
        if schedule["status"] != "enabled":
            return details("paused", "The schedule is paused.")
        if self.db.execute(
            """SELECT 1 FROM automation_runs WHERE schedule_id=? AND status IN ('queued','running')""",
            (schedule["id"],),
        ).fetchone():
            return details("overlap", "A run for this schedule is already active.")
        if self.db.execute(
            "SELECT count(*) FROM automation_runs WHERE status='queued'",
        ).fetchone()[0] >= MAX_QUEUE:
            return details("queue_full", "The workflow backlog is full.")
        return None

    def _prune(self, schedule_id):
        self.db.execute(
            """DELETE FROM automation_runs WHERE id IN (
                SELECT id FROM automation_runs WHERE schedule_id=?
                  AND status NOT IN ('queued','running')
                ORDER BY (status='uncertain') DESC,sequence DESC LIMIT -1 OFFSET ?
            )""", (schedule_id, MAX_HISTORY),
        )

    def _create_run(self, schedule, occurrence, source, when, now, *, event=None, skip=None):
        identifier, timestamp = uuid4().hex, stamp(now)
        status = "skipped" if skip else "queued"
        inserted = self.db.execute(
            """INSERT INTO automation_runs
               (id,schedule_id,occurrence,source,scheduled_for,event,status,available_at,error,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(schedule_id,occurrence) DO NOTHING""",
            (identifier, schedule["id"], occurrence, source, stamp(when), packed(event, 4096) if event else None,
             status, timestamp, packed(skip, 2048) if skip else None, timestamp, timestamp),
        )
        if not inserted.rowcount:
            return self.db.execute(
                "SELECT id FROM automation_runs WHERE schedule_id=? AND occurrence=?",
                (schedule["id"], occurrence),
            ).fetchone()["id"]
        if skip:
            self._notice(identifier, status, timestamp)
        else:
            self.db.executemany(
                """INSERT INTO automation_run_steps(run_id,position,step_id,status,replay_safe,attempts)
                   VALUES(?,?,?,'pending',?,0)""",
                ((identifier, position, step["id"], int(step["replay_safe"]))
                 for position, step in enumerate(schedule["spec"]["steps"])),
            )
        self._prune(schedule["id"])
        return identifier

    def _delivery(self, schedule_id, source, key):
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            raise AutomationError("invalid_delivery", "Invalid delivery identifier.")
        return self.db.execute(
            """SELECT run_id FROM automation_delivery_keys
               WHERE schedule_id=? AND source=? AND event_key=?""",
            (schedule_id, source, key),
        ).fetchone()

    def _remember(self, schedule_id, source, key, run_id, now):
        count = self.db.execute(
            "SELECT count(*) FROM automation_delivery_keys WHERE schedule_id=?", (schedule_id,),
        ).fetchone()[0]
        if count >= MAX_DELIVERY_KEYS:
            # A signed timestamp can be five minutes ahead, then stay valid for five more.
            # Reject a burst before evicting a delivery whose signature may still be valid.
            earliest = max(datetime(1970, 1, 1, tzinfo=timezone.utc), now - DELIVERY_PROTECTION)
            removed = self.db.execute(
                """DELETE FROM automation_delivery_keys WHERE sequence IN (
                    SELECT sequence FROM automation_delivery_keys WHERE schedule_id=? AND received_at<?
                    ORDER BY sequence LIMIT ?
                )""", (schedule_id, stamp(earliest), count - MAX_DELIVERY_KEYS + 1),
            )
            if removed.rowcount <= count - MAX_DELIVERY_KEYS:
                raise AutomationError("limit", "The workflow delivery ledger is full. Try again later.")
        self.db.execute(
            """INSERT INTO automation_delivery_keys(schedule_id,source,event_key,run_id,received_at)
               VALUES(?,?,?,?,?)""", (schedule_id, source, key, run_id, stamp(now)),
        )

    def manual(self, project, schedule_id, now, *, idempotency_key=None):
        with self.store._write():
            schedule = self._schedule(project, schedule_id)
            if idempotency_key is not None:
                previous = self._delivery(schedule_id, "manual", idempotency_key)
                if previous is not None:
                    try:
                        return self.run(project, previous["run_id"])
                    except KeyError:
                        raise AutomationError("duplicate", "This manual request was already received.") from None
            error = self._ready_error(schedule, stamp(now))
            if error:
                raise AutomationError(error["code"], error["message"])
            # Use a randomized occurrence for manual work. The caller's optional key is deduplicated separately.
            identifier = self._create_run(schedule, "manual:" + uuid4().hex, "manual", now, now)
            if idempotency_key is not None:
                self._remember(schedule_id, "manual", idempotency_key, identifier, now)
            return self.run(project, identifier)

    def webhook(self, project, schedule_id):
        with self.store._lock:
            schedule = self._schedule(project, schedule_id)
            trigger = schedule["spec"]["trigger"]
            row = self.db.execute("SELECT key_ref,revision FROM automation_webhooks WHERE schedule_id=?",
                                  (schedule_id,)).fetchone()
            if trigger["kind"] != "event" or row is None:
                raise KeyError("Resource unavailable")
            return {**row, "event": trigger["event"]}

    def rotate_webhook(self, project, schedule_id, ref, actor):
        with self.store._write():
            schedule = self._schedule(project, schedule_id)
            if schedule["spec"]["trigger"]["kind"] != "event":
                raise AutomationError("invalid_trigger", "This schedule has no webhook event trigger.")
            current = self.db.execute("SELECT key_ref FROM automation_webhooks WHERE schedule_id=?",
                                      (schedule_id,)).fetchone()
            self.db.execute(
                """INSERT INTO automation_webhooks VALUES(?,?,1)
                   ON CONFLICT(schedule_id) DO UPDATE SET key_ref=excluded.key_ref,revision=revision+1""",
                (schedule_id, ref),
            )
            self._audit(actor, "webhook_rotate", project, schedule=schedule_id)
            return current["key_ref"] if current else None

    def enqueue_event(self, project, schedule_id, *, key_ref, event, delivery_id, summary, at):
        with self.store._write():
            binding = self.webhook(project, schedule_id)
            if key_ref != binding["key_ref"] or event != binding["event"]:
                raise KeyError("Resource unavailable")
            previous = self._delivery(schedule_id, "event", delivery_id)
            if previous is not None:
                return {"id": previous["run_id"], "state": "duplicate"}
            schedule = self._schedule(project, schedule_id)
            error = self._ready_error(schedule, stamp(at))
            if error and error["code"] in {"paused", "expired", "global_disabled"}:
                # Retain the delivery key so an old outage does not trigger work after resume.
                self._remember(schedule_id, "event", delivery_id, None, at)
                return {"id": None, "state": "skipped"}
            identifier = self._create_run(
                schedule, "event:" + uuid4().hex, "event", at, at,
                event={"name": event, "delivery_id": delivery_id, "summary": summary}, skip=error,
            )
            self._remember(schedule_id, "event", delivery_id, identifier, at)
            return {"id": identifier, "state": "skipped" if error else "queued"}

    def _halt(self, where, args, status, code, message, timestamp):
        queued = self.db.execute(
            f"SELECT id FROM automation_runs WHERE status='queued' AND ({where})", args,
        ).fetchall()
        for row in queued:
            self._finish(row["id"], status, details(code, message), timestamp)
        self.db.execute(
            f"""UPDATE automation_runs SET cancel_reason=COALESCE(cancel_reason,?),updated_at=?
                WHERE status='running' AND ({where})""", (code, timestamp, *args),
        )

    def _expire(self, timestamp):
        self.db.execute(
            """UPDATE automation_schedules SET status='expired',next_due=NULL,updated_at=?
               WHERE status<>'expired' AND expires_at IS NOT NULL AND expires_at<=?""",
            (timestamp, timestamp),
        )
        self._halt(
            """(deadline_at IS NOT NULL AND deadline_at<=?) OR schedule_id IN
               (SELECT id FROM automation_schedules WHERE status='expired')""",
            (timestamp,), "expired", "deadline", "The workflow deadline elapsed.", timestamp,
        )

    def enqueue_due(self, now):
        timestamp = stamp(now)
        with self.store._write():
            self._expire(timestamp)
            if not self.global_enabled():
                return
            due = self.db.execute(
                """SELECT * FROM automation_schedules WHERE status='enabled' AND next_due<=?
                   ORDER BY next_due,id LIMIT ?""", (timestamp, DUE_BATCH),
            ).fetchall()
            for raw in due:
                schedule = decoded(raw, "spec")
                spec, first = schedule["spec"], instant(schedule["next_due"])
                trigger = spec["trigger"]
                latest = latest_occurrence(trigger, first, now) or first
                after = next_occurrence(trigger, latest)
                if schedule["expires_at"] and after is not None and stamp(after) >= schedule["expires_at"]:
                    after = None
                skip = self._ready_error(schedule, timestamp)
                if spec["misfire"] == "skip" and now - latest > MISFIRE_GRACE:
                    skip = details("misfire", "The scheduled occurrence was too late.")
                if skip and skip["code"] == "queue_full":
                    break
                self._create_run(schedule, "at:" + stamp(latest), "scheduled", latest, now, skip=skip)
                self.db.execute("UPDATE automation_schedules SET next_due=?,updated_at=? WHERE id=?",
                                (stamp(after) if after is not None else None, timestamp, schedule["id"]))

    def claim(self, now, *, max_active):
        timestamp = stamp(now)
        with self.store._write():
            self._expire(timestamp)
            if not self.global_enabled() or self.db.execute(
                "SELECT count(*) FROM automation_runs WHERE status='running'",
            ).fetchone()[0] >= max_active:
                return None
            row = self.db.execute(
                """SELECT r.*,a.project,a.spec,a.expires_at FROM automation_runs r
                   JOIN automation_schedules a ON a.id=r.schedule_id
                   WHERE r.status='queued' AND r.available_at<=? AND a.status='enabled'
                   ORDER BY r.available_at,r.sequence LIMIT 1""", (timestamp,),
            ).fetchone()
            if row is None:
                return None
            if row["started_at"] is not None and timestamp < row["started_at"]:
                self._finish(row["id"], "expired", details("clock_changed", "The clock moved before the run started."), timestamp)
                return None
            timeout = decoded(row, "spec")["spec"]["budget"]["timeout_seconds"]
            deadline = row["deadline_at"] or stamp(now + timedelta(seconds=timeout))
            if row["expires_at"]:
                deadline = min(deadline, row["expires_at"])
            self.db.execute(
                """UPDATE automation_runs SET status='running',started_at=COALESCE(started_at,?),
                   deadline_at=?,updated_at=? WHERE id=?""",
                (timestamp, deadline, timestamp, row["id"]),
            )
            return self.run(row["project"], row["id"])

    def cancelled(self, run_ids):
        if not run_ids:
            return set()
        with self.store._lock:
            placeholders = ",".join("?" for _ in run_ids)
            return {row["id"] for row in self.db.execute(
                f"SELECT id FROM automation_runs WHERE cancel_reason IS NOT NULL AND id IN ({placeholders})",
                tuple(run_ids),
            )}

    def _run_row(self, run_id):
        return decoded(self.db.execute(
            "SELECT * FROM automation_runs WHERE id=?", (run_id,),
        ).fetchone(), "error")

    def _running_step(self, run_id):
        return self.db.execute(
            "SELECT * FROM automation_run_steps WHERE run_id=? AND status='running'", (run_id,),
        ).fetchone()

    def begin_step(self, run_id, position, now):
        timestamp = stamp(now)
        with self.store._write():
            row = self._run_row(run_id)
            if row["status"] != "running" or row["cancel_reason"] or timestamp >= row["deadline_at"]:
                return False
            updated = self.db.execute(
                """UPDATE automation_run_steps SET status='running',attempts=attempts+1,started_at=?,finished_at=NULL
                   WHERE run_id=? AND position=? AND status='pending'""", (timestamp, run_id, position),
            )
            if not updated.rowcount:
                raise AutomationError("conflict", "Workflow checkpoint is no longer available.")
            return True

    def complete_step(self, run_id, position, now, *, result=None, skipped=False):
        timestamp = stamp(now)
        encoded = packed(result, MAX_STEP_RESULT) if result is not None else None
        with self.store._write():
            state = "skipped" if skipped else "completed"
            expected = "pending" if skipped else "running"
            updated = self.db.execute(
                """UPDATE automation_run_steps SET status=?,result=?,error=NULL,finished_at=?
                   WHERE run_id=? AND position=? AND status=?""",
                (state, encoded, timestamp, run_id, position, expected),
            )
            if not updated.rowcount:
                raise AutomationError("conflict", "Workflow checkpoint is no longer available.")
            self.db.execute("UPDATE automation_runs SET updated_at=? WHERE id=?", (timestamp, run_id))

    def fail_step(self, run_id, error, now, *, retryable=False, uncertain=False):
        timestamp = stamp(now)
        with self.store._write():
            row, step = self._run_row(run_id), self._running_step(run_id)
            if row["status"] != "running" or step is None:
                raise AutomationError("conflict", "Workflow attempt is no longer available.")
            budget = self.db.execute(
                "SELECT spec FROM automation_schedules WHERE id=?", (row["schedule_id"],),
            ).fetchone()
            attempts = decoded(budget, "spec")["spec"]["budget"]["max_attempts"]
            available_at = stamp(now + timedelta(seconds=2 ** (step["attempts"] - 1)))
            if (retryable and step["replay_safe"] and step["attempts"] < attempts
                    and not row["cancel_reason"] and available_at < row["deadline_at"]):
                self._requeue(run_id, step["position"], error, available_at, timestamp)
            else:
                status = "uncertain" if uncertain and not step["replay_safe"] else "failed"
                self._finish(run_id, status, error, timestamp)

    def _requeue(self, run_id, position, error, available_at, timestamp):
        if position is not None:
            self.db.execute(
                """UPDATE automation_run_steps SET status='pending',error=?,finished_at=?
                   WHERE run_id=? AND position=?""",
                (packed(error, 2048), timestamp, run_id, position),
            )
        self.db.execute(
            "UPDATE automation_runs SET status='queued',available_at=?,updated_at=? WHERE id=?",
            (available_at, timestamp, run_id),
        )

    def _finish(self, run_id, status, error, timestamp):
        row = self._run_row(run_id)
        if row["status"] not in _ACTIVE:
            return
        if status == "completed" and self.db.execute(
            """SELECT 1 FROM automation_run_steps WHERE run_id=? AND status NOT IN ('completed','skipped')""",
            (run_id,),
        ).fetchone():
            raise AutomationError("conflict", "Workflow has unfinished steps.")
        encoded = packed(error, 2048) if error else None
        if status != "completed":
            step_state = "uncertain" if status == "uncertain" else "failed"
            self.db.execute(
                """UPDATE automation_run_steps SET status=?,error=?,finished_at=?
                   WHERE run_id=? AND status='running'""", (step_state, encoded, timestamp, run_id),
            )
        self.db.execute("UPDATE automation_runs SET status=?,error=?,updated_at=? WHERE id=?",
                        (status, encoded, timestamp, run_id))
        if status == "uncertain":
            self.db.execute(
                """UPDATE automation_schedules SET status='paused',updated_at=?
                   WHERE id=? AND status='enabled'""", (timestamp, row["schedule_id"]),
            )
        self._notice(run_id, status, timestamp)
        self._prune(row["schedule_id"])

    def complete(self, run_id, now):
        with self.store._write():
            row = self._run_row(run_id)
            if row["cancel_reason"]:
                self._interrupt(row, now, closing=False)
            else:
                self._finish(run_id, "completed", None, stamp(now))

    def cancel(self, project, run_id, actor, now):
        with self.store._write():
            row = self.run(project, run_id, False)
            if row["status"] not in _ACTIVE:
                raise AutomationError("conflict", "This workflow run is already terminal.")
            self._halt("id=?", (run_id,), "cancelled", "cancelled",
                       "The operator cancelled the workflow.", stamp(now))
            self._audit(actor, "cancel", project, run=run_id)
            return self.run(project, run_id)

    def _interrupt(self, row, now, *, closing):
        timestamp, running = stamp(now), self._running_step(row["id"])
        reason = row["cancel_reason"]
        if running is not None and not running["replay_safe"]:
            self._finish(row["id"], "uncertain",
                         details("uncertain", "The dispatched action has an unknown outcome. Review it before retrying."),
                         timestamp)
            return
        deadline = reason == "deadline" or timestamp >= row["deadline_at"] or timestamp < row["started_at"]
        if deadline or reason:
            status = "expired" if deadline else "cancelled"
            self._finish(row["id"], status, details(status, _MESSAGES[status]), timestamp)
            return
        if closing:
            state = self.db.execute("SELECT spec FROM automation_schedules WHERE id=?",
                                    (row["schedule_id"],)).fetchone()
            attempts = decoded(state, "spec")["spec"]["budget"]["max_attempts"]
            if running is not None and running["attempts"] >= attempts:
                self._finish(row["id"], "failed",
                             details("attempt_limit", "An interrupted step reached its attempt limit."), timestamp)
            else:
                self._requeue(row["id"], running["position"] if running is not None else None,
                              details("interrupted", "Safe work can resume from the last checkpoint."), timestamp, timestamp)
        else:
            self._finish(row["id"], "expired", details("deadline", _MESSAGES["expired"]), timestamp)

    def interrupt(self, run_id, now, *, closing=False):
        with self.store._write():
            row = self._run_row(run_id)
            if row["status"] == "running":
                self._interrupt(row, now, closing=closing)

    def expire_run(self, run_id, now):
        with self.store._write():
            raw = self.db.execute("SELECT * FROM automation_runs WHERE id=?", (run_id,)).fetchone()
            if raw is None:
                return
            row = decoded(raw, "error")
            if row["status"] == "queued":
                self._finish(run_id, "expired", details("deadline", _MESSAGES["expired"]), stamp(now))
            elif row["status"] == "running":
                self._interrupt(row, now, closing=False)

    def active(self, run_id):
        with self.store._lock:
            return self.db.execute(
                "SELECT 1 FROM automation_runs WHERE id=? AND status IN ('queued','running')", (run_id,),
            ).fetchone() is not None

    def recover(self, now):
        timestamp = stamp(now)
        with self.store._write():
            self._expire(timestamp)
            # After restart, backoff can hide a retry from claim until the wall clock catches up.
            self._halt("started_at>?", (timestamp,), "expired", "clock_changed",
                       "The clock moved before the run started.", timestamp)
            running = self.db.execute("SELECT * FROM automation_runs WHERE status='running'").fetchall()
            for record in running:
                self._interrupt(dict(record), now, closing=True)
