"""Project-scoped conversation state and atomic execution transitions."""

from __future__ import annotations

import json
import re
import uuid

from .conversation_research import expire_review
from .scope import PROJECT_ID
from .store import checked_limit, decoded, identifier, now, packed, text_field

ACTIVE = {"queued", "running"}
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
MODES = {"auto", "direct", "specialist", "multi_agent", "workflow", "dynamic"}
MAX_DISPATCHES = 3
MAX_NODE_ATTEMPTS = 4
INTERRUPTED = {"code": "interrupted", "message": "Execution was interrupted", "retryable": True}


class ConversationConflict(ValueError):
    """The requested change conflicts with the current persisted conversation state."""


class AttemptLimit(ValueError):
    """The persisted attempt limit for a step has been reached."""


def seed_projects(db):
    """Expose legacy projects backed by tasks or notes without rewriting those records."""
    timestamp = now()
    db.execute("INSERT INTO projects VALUES('default', 'Default', ?, ?)", (timestamp, timestamp))
    rows = db.execute("""
        SELECT project, min(created_at), max(updated_at)
        FROM (SELECT project, created_at, updated_at FROM tasks
              UNION ALL SELECT project, created_at, updated_at FROM notes)
        GROUP BY project
    """)
    for project, created, updated in rows:
        if PROJECT_ID.fullmatch(project):
            db.execute("""
                INSERT INTO projects VALUES(?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET created_at=excluded.created_at, updated_at=excluded.updated_at
            """, (project, project, created, updated))


def _project(value):
    if not isinstance(value, str) or not PROJECT_ID.fullmatch(value):
        raise ValueError("Invalid project identifier")
    return value


def _title(value):
    text_field(value, "title", 400)
    if len(value) > 100:
        raise ValueError("Title exceeds 100 characters")
    return value.strip()


def _cursor(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError("Invalid event or message cursor")
    return value


def recover_usage(usage):
    """Charge reservations whose provider response was lost on process exit."""
    if usage.get("pending_calls", 0):
        usage = dict(usage)
        usage["uncertain_calls"] += usage["pending_calls"]
        usage["input_tokens"] += usage["reserved_input_tokens"]
        usage["output_tokens"] += usage["reserved_output_tokens"]
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        usage.update(pending_calls=0, reserved_tokens=0, reserved_input_tokens=0,
                     reserved_output_tokens=0, reserved_cost_usd=0)
    return usage


class ConversationStore:
    def __init__(self, store):
        self._store = store
        self._db = store._db

    def projects(self, limit=100, *, after=None):
        beginning = "" if after is None else _project(after)
        with self._store._lock:
            return [dict(row) for row in self._db.execute(
                "SELECT * FROM projects WHERE id>? ORDER BY id LIMIT ?",
                (beginning, checked_limit(limit, 100)))]

    def create_project(self, project, title, *, actor):
        data = {"id": _project(project), "title": _title(title),
                "created_at": now()}
        data["updated_at"] = data["created_at"]
        with self._store._write():
            inserted = self._db.execute(
                "INSERT OR IGNORE INTO projects VALUES(:id,:title,:created_at,:updated_at)", data)
            if not inserted.rowcount:
                raise ConversationConflict("Project already exists")
            self._store._audit(actor, "project.create", {"project": project})
        return data

    def _require_project(self, project):
        if not self._db.execute("SELECT 1 FROM projects WHERE id=?", (_project(project),)).fetchone():
            raise KeyError("Resource unavailable")

    def project(self, project):
        with self._store._lock:
            return decoded(self._db.execute(
                "SELECT * FROM projects WHERE id=?", (_project(project),)).fetchone())

    def conversations(self, project, limit=100, *, before=None):
        with self._store._lock:
            self._require_project(project)
            params = [project]
            boundary = ""
            if before is not None:
                boundary = "AND (created_at,id)<(?,?)"
                params.extend((self._conversation(project, before)["created_at"], before))
            params.append(checked_limit(limit, 100))
            return [dict(row) for row in self._db.execute(
                f"""SELECT * FROM conversations WHERE project=? {boundary}
                    ORDER BY created_at DESC, id DESC LIMIT ?""", params)]

    def register_legacy_project(self, project, timestamp):
        # Called only while the legacy writer holds the same SQLite transaction.
        if PROJECT_ID.fullmatch(project):
            self._db.execute("INSERT OR IGNORE INTO projects VALUES(?,?,?,?)",
                             (project, project, timestamp, timestamp))

    def create_conversation(self, project, title, *, actor):
        data = {"id": uuid.uuid4().hex, "project": _project(project), "title": _title(title),
                "created_at": now()}
        data["updated_at"] = data["created_at"]
        with self._store._write():
            self._require_project(project)
            self._db.execute(
                "INSERT INTO conversations VALUES(:id,:project,:title,:created_at,:updated_at)", data)
            self._db.execute("UPDATE projects SET updated_at=? WHERE id=?", (data["updated_at"], project))
            self._store._audit(actor, "conversation.create", {"project": project, "conversation": data["id"]})
        return data

    def _conversation(self, project, conversation):
        return decoded(self._db.execute(
            "SELECT * FROM conversations WHERE project=? AND id=?",
            (_project(project), identifier(conversation))).fetchone())

    def _run_row(self, project, conversation, run_id, fields="r.*"):
        # Field expressions are internal constants, never client input.
        row = self._db.execute(
            f"""SELECT {fields} FROM conversation_runs AS r
                JOIN conversations AS c ON c.id=r.conversation
                WHERE c.project=? AND c.id=? AND r.id=?""",
            (_project(project), identifier(conversation), identifier(run_id))).fetchone()
        if row is None:
            raise KeyError("Resource unavailable")
        return row

    def _latest(self, conversation):
        return self._db.execute(
            "SELECT id FROM conversation_runs WHERE conversation=? ORDER BY sequence DESC LIMIT 1",
            (conversation,)).fetchone()

    def _resumable(self, record, latest):
        if record.get("strategy") == "research":
            return False
        eligible = (record["id"] == latest and record["dispatches"] < MAX_DISPATCHES
                    and (record["status"] in {"cancelled", "interrupted"}
                         or record["status"] == "failed" and record["error"]["retryable"]))
        return eligible and self._db.execute("""
            SELECT 1 FROM conversation_run_steps WHERE run_id=? AND checkpoint IS NULL AND attempts>=?
        """, (record["id"], MAX_NODE_ATTEMPTS)).fetchone() is None

    def _partial_answer(self, info):
        if info["status"] == "completed":
            return
        rows = self._db.execute("""
            SELECT id,kind,detail FROM conversation_run_events WHERE run_id=?
            AND kind IN ('answer_delta','answer_reset') AND id>=COALESCE((
                SELECT max(id) FROM conversation_run_events WHERE run_id=? AND kind='answer_reset'
            ),0) ORDER BY id
        """, (info["id"], info["id"]))
        fragments = []
        for row in rows:
            info["answer_cursor"] = row["id"]
            if row["kind"] == "answer_delta":
                fragments.append(json.loads(row["detail"])["text"])
        if fragments:
            info["partial_answer"] = "".join(fragments)

    def _run(self, project, conversation, run_id):
        data = decoded(self._run_row(project, conversation, run_id), "plan", "result", "error", "usage")
        data.pop("sequence")
        if data.pop("dynamic_requested"):
            data["mode"] = "dynamic"
        data["project"] = project
        if self._db.execute("SELECT 1 FROM engineering_conversation_runs WHERE run_id=?", (run_id,)).fetchone():
            data["strategy"] = "engineering"
        elif data["plan"] and data["plan"].get("strategy") in ("repository", "application", "skill", "research", "engineering_consult"):
            data["strategy"] = data["plan"]["strategy"]
        data["resumable"] = self._resumable(data, self._latest(conversation)["id"])
        self._partial_answer(data)
        data["steps"] = {row["node_id"]: decoded(row, "checkpoint") for row in self._db.execute(
            "SELECT node_id, attempts, checkpoint FROM conversation_run_steps WHERE run_id=?", (run_id,))}
        return data

    def run(self, project, conversation, run_id):
        expire_review(self, project, conversation)
        with self._store._lock:
            return self._run(project, conversation, run_id)

    def status(self, project, conversation, run_id):
        expire_review(self, project, conversation)
        with self._store._lock:
            return self._run_row(project, conversation, run_id, "r.status")["status"]

    def conversation(self, project, conversation, *, before=None, limit=100):
        expire_review(self, project, conversation)
        limit = checked_limit(limit, 100)
        boundary = 2**63 - 1 if before is None else _cursor(before) - 1
        with self._store._lock:
            data = self._conversation(project, conversation)
            messages = [decoded(row, "replies") for row in self._db.execute("""
                SELECT id, role, content, run_id, created_at, replies FROM conversation_messages
                WHERE conversation=? AND id<=? ORDER BY id DESC LIMIT ?
            """, (conversation, boundary, limit + 1))]
            messages, overflow = messages[:limit], len(messages) > limit
            locators = {f"{conversation}/{message['id']}": message for message in messages}
            if locators:
                slots = ",".join("?" for _ in locators)
                for row in self._db.execute(f"""
                    SELECT DISTINCT locator FROM project_memory
                    WHERE project=? AND source_kind='conversation' AND locator IN ({slots})
                """, (project, *locators)):
                    locators[row["locator"]]["memory_saved"] = True
            for message in messages:
                if message["replies"] is None:
                    del message["replies"]
            data["messages"] = list(reversed(messages))
            data["next_cursor"] = messages[-1]["id"] if overflow else None
            ids = tuple(dict.fromkeys(message["run_id"] for message in messages))
            placeholders = ",".join("?" for _ in ids) or "NULL"
            latest = self._latest(conversation)
            data["runs"] = []
            for row in self._db.execute(f"""
                SELECT id,status,CASE WHEN dynamic_requested THEN 'dynamic' ELSE mode END AS mode,
                    strength,error,dispatches,created_at,updated_at,
                    json_extract(plan,'$.strategy') AS plan_strategy,
                    CASE WHEN status='completed' AND json_extract(plan,'$.strategy')='research'
                         THEN json_extract(result,'$.sources') END AS web_sources,
                    EXISTS(SELECT 1 FROM engineering_conversation_runs WHERE run_id=r.id) AS engineering
                FROM conversation_runs AS r WHERE conversation=? AND id IN ({placeholders})
                ORDER BY sequence
            """, (conversation, *ids)):
                info = decoded(row, "error", "web_sources")
                web_sources = info.pop("web_sources")
                if web_sources:
                    info["web_sources"] = [
                        {"id": source["id"], "url": source["url"], "title": source["title"],
                         "excerpt": source["excerpt"][:240]}
                        for source in web_sources[:8]]
                plan_strategy = info.pop("plan_strategy")
                if info.pop("engineering"):
                    info["strategy"] = "engineering"
                elif plan_strategy in {"repository", "application", "skill", "research", "engineering_consult"}:
                    info["strategy"] = plan_strategy
                info["resumable"] = self._resumable(info, latest["id"])
                self._partial_answer(info)
                data["runs"].append(info)
            return data

    def repeats_unavailable_search(self, conversation, run_id, integration, query):
        """Match only the immediately preceding receipt for this turn and provider."""
        with self._store._lock:
            row = self._db.execute("""
                SELECT 1 FROM conversation_runs current
                JOIN conversation_runs previous ON previous.conversation=current.conversation
                    AND previous.sequence=(SELECT max(sequence) FROM conversation_runs
                        WHERE conversation=current.conversation AND sequence<current.sequence)
                JOIN integration_approvals a ON a.id=previous.id
                WHERE current.conversation=? AND current.id=? AND a.integration=?
                AND a.capability='research.run'
                AND ((a.status='failed' AND json_extract(a.error,'$.code')='search_unavailable')
                    OR (a.status='completed' AND json_array_length(a.result,'$.sources')=0
                        AND json_extract(a.result,'$.trace.errors.search_unavailable')>0))
                    AND json_extract(a.arguments,'$.query')=?
                """, (conversation, run_id, integration, query)).fetchone()
            return row is not None

    def previous_public_search(self, project, conversation):
        """Reuse only the immediately preceding successfully dispatched public search."""
        with self._store._lock:
            self._conversation(project, conversation)
            row = self._db.execute("""
                SELECT json_extract(a.arguments, '$.query') AS query FROM conversation_runs r
                JOIN integration_approvals a ON a.id=r.id AND a.project=?
                WHERE r.id=(SELECT id FROM conversation_runs WHERE conversation=? ORDER BY sequence DESC LIMIT 1)
                AND r.status='completed' AND a.status='completed' AND a.capability='research.run'
                AND json_array_length(a.arguments, '$.sources')=0
                AND json_array_length(a.result, '$.sources')>0
                AND COALESCE(json_extract(r.plan,'$.individual_query_review'), 0)=0
                """, (project, conversation)).fetchone()
            return row["query"] if row else None

    def previous_website_candidate(self, project, conversation, run_id):
        """Retrieve the immediately preceding verified candidate in this project and conversation."""
        with self._store._lock:
            current = self._run_row(project, conversation, run_id, "r.sequence")
            previous = self._db.execute("""
                SELECT id, status FROM conversation_runs WHERE conversation=? AND sequence<?
                ORDER BY sequence DESC LIMIT 1
            """, (conversation, current["sequence"])).fetchone()
            if not previous or previous["status"] != "completed":
                return None
            record = self._run(project, conversation, previous["id"])
            if record.get("strategy") != "engineering":
                return None
            design = record["steps"]["design"]["checkpoint"]
            verified = record["steps"]["verification"]["checkpoint"]
            delivered = record["result"]["delivery"]["source_sha256"]
            if verified["evidence"]["source_sha256"] != delivered:
                raise ValueError("Stored website verification differs from delivery")
            return {"run_id": record["id"], "revision": delivered, "base": design["workspace"]["base"],
                    "design": design["design"], "edits": verified["edits"],
                    "simulated": record["result"].get("simulated") is not False}

    def context(self, conversation, run_id, *, max_chars=6000, max_messages=12):
        """Return a bounded prefix snapshot ordered before the current user turn."""
        with self._store._lock:
            rows = [dict(row) for row in self._db.execute("""
                SELECT role,content,replies FROM conversation_messages WHERE conversation=?
                AND id < (SELECT id FROM conversation_messages WHERE conversation=? AND run_id=? AND role='user')
                ORDER BY id DESC LIMIT ?
            """, (conversation, conversation, run_id, max_messages))]
        selected = []
        for row in rows:
            if max_chars <= 0:
                break
            text = row["content"]
            if row["replies"]:
                comments = [item["comment"] for item in json.loads(row["replies"]) if item["comment"].strip()]
                text = "\n".join(filter(None, [text, *comments]))
            excerpt = text[:min(max_chars, 1600)]
            selected.append({"role": row["role"], "content": excerpt})
            max_chars -= len(excerpt)
        return list(reversed(selected))

    def _event(self, run_id, kind, detail):
        self._db.execute(
            "INSERT INTO conversation_run_events(run_id,kind,detail,created_at) VALUES(?,?,?,?)",
            (run_id, identifier(kind), packed(detail, maximum=16_384), now()))

    def event(self, run_id, kind, detail):
        with self._store._write():
            self._event(run_id, kind, detail)

    def events(self, project, conversation, run_id, *, after=0, limit=100):
        expire_review(self, project, conversation)
        with self._store._lock:
            self._run_row(project, conversation, run_id, "r.id")
            rows = self._db.execute("""
                SELECT id,kind,detail,created_at FROM conversation_run_events
                WHERE run_id=? AND id>? ORDER BY id LIMIT ?
            """, (run_id, _cursor(after), checked_limit(limit, 100)))
            return [decoded(row, "detail") for row in rows]

    def _touch(self, conversation, timestamp):
        self._db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (timestamp, conversation))
        self._db.execute(
            "UPDATE projects SET updated_at=? WHERE id=(SELECT project FROM conversations WHERE id=?)",
            (timestamp, conversation))

    def create_run(self, project, conversation, prompt, mode, max_tokens, *, actor, engineering=False, plan=None,
                   replies=None, strength=None):
        expire_review(self, project, conversation)
        if not replies or prompt:
            text_field(prompt, "prompt", 64_000)
        encoded_replies = None
        if replies:
            if not isinstance(replies, list) or len(replies) > 8:
                raise ValueError("A message can include up to 8 excerpt replies")
            total = 0
            for pair in replies:
                if not isinstance(pair, dict) or set(pair) != {"quote", "comment"}:
                    raise ValueError("Each reply needs a quote and a comment field")
                for name, value in pair.items():
                    if not isinstance(value, str) or len(value) > 4000 or "\x00" in value:
                        raise ValueError("Invalid excerpt reply text")
                    if not value.strip() and (name == "quote" or not prompt.strip()):
                        raise ValueError("Add a comment to each excerpt or write a message")
                    total += len(value)
            if total > 16000:
                raise ValueError("Excerpt replies exceed 16000 characters")
            encoded_replies = packed(replies, maximum=98_304)
        if mode not in MODES:
            raise ValueError("Unknown execution mode")
        run_id, timestamp = uuid.uuid4().hex, now()
        with self._store._write():
            self._conversation(project, conversation)
            if self._db.execute("""
                SELECT 1 FROM conversation_runs WHERE conversation=? AND status IN ('queued','running')
            """, (conversation,)).fetchone():
                raise ConversationConflict("Finish or cancel the active conversation run before sending another message")
            self._db.execute("""
                INSERT INTO conversation_runs(id,conversation,mode,status,usage,max_tokens,dispatches,
                    created_at,updated_at,plan,strength,dynamic_requested) VALUES(?,?,?,'queued','{}',?,1,?,?,?,?,?)
            """, (run_id, conversation, "workflow" if mode == "dynamic" else mode, max_tokens, timestamp,
                  timestamp, packed(plan) if plan else None, strength, int(mode == "dynamic")))
            if engineering:
                self._db.execute("INSERT INTO engineering_conversation_runs VALUES(?)", (run_id,))
            self._db.execute("""
                INSERT INTO conversation_messages(conversation,run_id,role,content,created_at,replies)
                VALUES(?,?,'user',?,?,?)
            """, (conversation, run_id, prompt, timestamp, encoded_replies))
            # Insert first so SQLite cannot reuse a deleted message's ID and memory locator.
            removed = self._db.execute("""
                DELETE FROM conversation_messages WHERE conversation=? AND run_id IN (
                    SELECT id FROM conversation_runs WHERE conversation=? AND status='failed'
                )
            """, (conversation, conversation))
            if removed.rowcount:
                # Older transcripts may already have compacted a failed turn.
                self._db.execute("DELETE FROM conversation_compactions WHERE conversation=?", (conversation,))
            self._touch(conversation, timestamp)
            self._event(run_id, "run.status", {"status": "queued"})
            action = "engineering.submit" if engineering else "conversation.submit"
            if plan:
                self._event(run_id, "run.planned", {"mode": mode, "nodes": len(plan["nodes"])})
                action = plan["strategy"] + ".submit"
            self._store._audit(actor, action, {"project": project, "conversation": conversation, "id": run_id})
            return self._run(project, conversation, run_id)

    def run_message(self, conversation, run_id):
        with self._store._lock:
            return decoded(self._db.execute("""
                SELECT content,replies FROM conversation_messages WHERE conversation=? AND run_id=? AND role='user'
            """, (conversation, run_id)).fetchone(), "replies")

    def resume(self, project, conversation, run_id, *, actor):
        with self._store._write():
            data = self._run(project, conversation, run_id)
            if not data["resumable"]:
                raise ConversationConflict("This run cannot be resumed")
            timestamp = now()
            self._db.execute("""
                UPDATE conversation_runs SET status='queued', error=NULL, dispatches=dispatches+1,
                    updated_at=? WHERE id=?
            """, (timestamp, run_id))
            self._touch(conversation, timestamp)
            if data.get("partial_answer"):
                self._event(run_id, "answer_reset", {})
            self._event(run_id, "run.status", {"status": "queued", "resumed": True})
            self._store._audit(actor, "conversation.resume", {"project": project, "conversation": conversation, "id": run_id})
            return self._run(project, conversation, run_id)

    def start(self, run_id):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET status='running', updated_at=? WHERE id=? AND status='queued'
            """, (now(), run_id))
            if not update.rowcount:
                raise RuntimeError("Run did not enter the running state")
            self._event(run_id, "run.status", {"status": "running"})

    def set_plan(self, run_id, plan):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET plan=?, updated_at=? WHERE id=? AND status='running' AND plan IS NULL
            """, (packed(plan), now(), run_id))
            if not update.rowcount:
                raise RuntimeError("Run plan could not be published")
            self._event(run_id, "run.planned", {"mode": plan["mode"], "nodes": len(plan["nodes"])})

    def bind_engineering_skill(self, run_id, pin):
        """Record the first selection before any model call; reuse it on retry."""
        with self._store._write():
            prior = self._db.execute("""SELECT detail FROM conversation_run_events
                WHERE run_id=? AND kind='skill.selected' AND json_extract(detail,'$.slug')=?
                ORDER BY id LIMIT 1""", (run_id, pin["slug"])).fetchone()
            if prior:
                return decoded(prior, "detail")["detail"]
            self._event(run_id, "skill.selected", pin)
            return pin

    def claim_replan(self, run_id, node_id):
        with self._store._write():
            if self._db.execute("""
                SELECT 1 FROM conversation_run_events WHERE run_id=? AND kind='run.replan_requested'
            """, (run_id,)).fetchone():
                return False
            self._event(run_id, "run.replan_requested", {"node_id": node_id})
            return True

    def revise_plan(self, run_id, before, after, detail):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET plan=?, updated_at=?
                WHERE id=? AND status='running' AND plan=?
            """, (packed(after), now(), run_id, packed(before)))
            if not update.rowcount:
                raise RuntimeError("Saved plan changed before revision")
            self._event(run_id, "run.replanned", detail)

    def skip_node(self, run_id, node_id, agent, data):
        with self._store._write():
            self._db.execute("""
                INSERT INTO conversation_run_steps(run_id,node_id,attempts,checkpoint) VALUES(?,?,1,?)
                ON CONFLICT(run_id,node_id) DO UPDATE SET checkpoint=excluded.checkpoint
                WHERE checkpoint IS NULL
            """, (run_id, identifier(node_id), packed(data, maximum=131_072)))
            self._event(run_id, "node.skipped", {"node_id": node_id, "agent": agent})

    def begin_node(self, run_id, node_id, agent):
        with self._store._write():
            row = self._db.execute("""
                INSERT INTO conversation_run_steps(run_id,node_id,attempts) VALUES(?,?,1)
                ON CONFLICT(run_id,node_id) DO UPDATE SET attempts=attempts+1
                WHERE attempts<? AND checkpoint IS NULL RETURNING attempts
            """, (run_id, identifier(node_id), MAX_NODE_ATTEMPTS)).fetchone()
            if row is None:
                raise AttemptLimit("This step reached its lifetime attempt limit")
            self._event(run_id, "node.started", {"node_id": node_id, "agent": agent, "attempt": row["attempts"]})
            return row["attempts"]

    def checkpoint(self, run_id, node_id, agent, data, *, event="node.completed"):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_run_steps SET checkpoint=? WHERE run_id=? AND node_id=? AND checkpoint IS NULL
            """, (packed(data, maximum=131_072), run_id, node_id))
            if not update.rowcount:
                raise RuntimeError("Run checkpoint could not be published")
            if event:
                self._event(run_id, event, {"node_id": node_id, "agent": agent})

    def skill_checkpoint(self, project, conversation, run_id, pin):
        """Recover completed work even if the underlying project or active skill has since changed."""
        with self._store._lock:
            row = self._run_row(project, conversation, run_id, "r.status,r.plan")
            plan = decoded(row, "plan")["plan"]
            if (row["status"] != "running" or not plan or plan.get("strategy") != "skill"
                    or plan.get("skill") != pin or pin.get("project") != project):
                raise ConversationConflict("The conversation does not match the pinned skill execution")
            saved = self._db.execute("""SELECT checkpoint FROM conversation_run_steps
                WHERE run_id=? AND node_id='skill'""", (run_id,)).fetchone()
            if saved is None:
                return None
            checkpoint = decoded(saved, "checkpoint")["checkpoint"]
            if (not isinstance(checkpoint, dict) or checkpoint.get("pin") != pin
                    or checkpoint.get("conversation") != conversation or checkpoint.get("run_id") != run_id):
                raise ConversationConflict("Saved skill result does not match its original execution")
            result = checkpoint["result"]
            if (result.get("status") != "completed" or any(result.get(key) != pin[key]
                    for key in ("project", "scope", "slug", "version", "generation", "digest"))):
                raise ConversationConflict("Saved skill result does not match the reviewed version")
            return result

    def save_skill_checkpoint(self, project, conversation, run_id, pin, result):
        """Called inside the skill receipt writer transaction."""
        if not self._db.in_transaction or self.skill_checkpoint(project, conversation, run_id, pin) is not None:
            raise ConversationConflict("The skill result has already been saved or its run is inactive")
        checkpoint = {"conversation": conversation, "run_id": run_id, "pin": pin, "result": result}
        self._db.execute("""INSERT INTO conversation_run_steps(run_id,node_id,attempts,checkpoint)
            VALUES(?,'skill',1,?)""", (run_id, packed(checkpoint, maximum=131_072)))
        self._event(run_id, "skill.completed", {key: result[key] for key in ("scope", "slug", "version", "receipt_id")})

    def save_engineering_progress(self, run_id, strategy, state, usage):
        """Commit the resumable cursor and corresponding resource usage together."""
        with self._store._write():
            changed = self._db.execute("""
                UPDATE conversation_runs SET usage=?, updated_at=?
                WHERE id=? AND status='running' AND json_extract(plan,'$.strategy')=?
            """, (packed(usage, maximum=4096), now(), run_id, strategy))
            if not changed.rowcount:
                raise ConversationConflict("Engineering run is no longer active")
            self._db.execute("""
                INSERT INTO conversation_run_steps(run_id,node_id,attempts,checkpoint)
                VALUES(?,?,1,?)
                ON CONFLICT(run_id,node_id) DO UPDATE SET checkpoint=excluded.checkpoint
            """, (run_id, strategy, packed(state, maximum=131_072)))

    def set_usage(self, run_id, usage):
        with self._store._write():
            update = self._db.execute("""
                UPDATE conversation_runs SET usage=? WHERE id=? AND status='running'
            """, (packed(usage, maximum=4096), run_id))
            if not update.rowcount:
                raise RuntimeError("Run budget could not be published")

    def _finish(self, run_id, status, result, error, usage, actor):
        row = self._db.execute("""
            SELECT status,conversation,usage FROM conversation_runs WHERE id=?
        """, (run_id,)).fetchone()
        if status not in TERMINAL or row is None or row["status"] not in ACTIVE:
            raise RuntimeError("Invalid terminal run transition")
        timestamp = now()
        usage = recover_usage(decoded(row, "usage")["usage"] if usage is None else usage)
        if status == "completed":
            if row["status"] != "running":
                raise RuntimeError("Cannot complete a run before execution")
            answer = text_field(result["answer"], "assistant answer", 131_072)
            self._db.execute("""
                INSERT INTO conversation_messages(conversation,run_id,role,content,created_at)
                VALUES(?,?,'assistant',?,?)
            """, (row["conversation"], run_id, answer, timestamp))
            self._event(run_id, "run.stage", {"stage": "complete"})
        self._db.execute("""
            UPDATE conversation_runs SET status=?,result=?,error=?,usage=?,updated_at=? WHERE id=?
        """, (status, packed(result, maximum=131_072) if result is not None else None,
              packed(error) if error is not None else None, packed(usage, maximum=4096), timestamp, run_id))
        self._event(run_id, "run.status", {"status": status})
        self._touch(row["conversation"], timestamp)
        if actor is not None:
            self._store._audit(actor, "conversation.cancel", {"conversation": row["conversation"], "id": run_id})

    def finish(self, run_id, status, *, result=None, error=None, usage=None, actor=None):
        with self._store._write():
            self._finish(run_id, status, result, error, usage, actor)

    def recover(self):
        with self._store._write():
            ids = self._db.execute("SELECT id FROM conversation_runs WHERE status IN ('queued','running')").fetchall()
            for row in ids:
                self._finish(row["id"], "interrupted", None, INTERRUPTED, None, None)

    def counts(self, ids):
        placeholders = ",".join("?" for _ in ids) or "NULL"
        with self._store._lock:
            return dict(self._db.execute(
                f"SELECT status,count(*) FROM conversation_runs WHERE id IN ({placeholders}) GROUP BY status", ids))
