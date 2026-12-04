"""Versioned project evidence and scoped derived indexes in Relay's SQLite store."""

from hashlib import sha256
import json
import re
import unicodedata
import uuid

from security.credential_material import contains_credential_material

from .retrieval import tokens
from .bilingual import personal_name_terms, translated_keywords
from .store import checked_limit, decoded, now, packed, text_field

CATEGORIES = frozenset({"requirement", "decision", "constraint", "issue", "completed_work", "preference",
                        "workflow", "solution", "lesson", "pattern", "document", "repository", "message"})
TRUST = frozenset({"user_recorded", "user_approved", "observed", "model_assumption", "untrusted"})
STATUSES = frozenset({"active", "stale"})
MAX_ITEMS = 400
MAX_PROJECT_BYTES = 8 * 1024 * 1024
MAX_CONTENT = 48 * 1024
MAX_REVISIONS = 12
MAX_CANDIDATES = 384
MAX_CHUNKS = 36
MAX_VECTOR_CACHE = 4096
_TOKEN = re.compile(r"[a-zA-Z0-9_.:-]{1,120}")
_SHA = re.compile(r"[0-9a-f]{64}")

_JOIN = """FROM project_memory m LEFT JOIN project_repository_memory repo ON repo.project=m.project"""


def _current(alias):
    """Check a record's own source and its single direct provenance link."""
    return f"""({alias}.status='active' AND {alias}.source_missing=0
      AND NOT ({alias}.source_kind='repository' AND coalesce(repo.dirty,0)=1)
      AND ({alias}.source_kind<>'reference' OR EXISTS (
        SELECT 1 FROM project_memory origin WHERE origin.id={alias}.locator AND origin.project={alias}.project
        AND origin.revision=json_extract({alias}.source_detail,'$.revision') AND origin.status='active'
        AND origin.source_missing=0 AND NOT (origin.source_kind='repository' AND coalesce(repo.dirty,0)=1))))"""


def _conflict(alias):
    return f"""({alias}.normalized_key<>'' AND {_current(alias)} AND EXISTS (
      SELECT 1 FROM project_memory other WHERE other.project={alias}.project AND other.category={alias}.category
      AND other.normalized_key={alias}.normalized_key AND {_current("other")}
      AND other.content_sha256<>{alias}.content_sha256))"""


_CONFLICT = _conflict("m")
# A reference points to an original project record, never another reference.
_STATUS = f"""CASE WHEN NOT {_current("m")} OR (m.source_kind='reference' AND EXISTS (
      SELECT 1 FROM project_memory parent WHERE parent.id=m.locator AND parent.project=m.project AND {_conflict("parent")}))
    THEN 'stale' ELSE m.status END"""
_ROW = f"m.*, ({_STATUS}) AS effective_status, ({_CONFLICT}) AS conflict"


class MemoryConflict(ValueError):
    """A conflicting or already superseded memory update."""


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def clip(text, maximum):
    return text.encode("utf-8")[:maximum].decode("utf-8", errors="ignore")


def _keywords(text):
    normalized = unicodedata.normalize("NFKD", text).casefold()
    plain = "".join(letter for letter in normalized if not unicodedata.combining(letter))
    return list(dict.fromkeys(personal_name_terms(tokens(plain))))


def _message_category(content):
    # Classify explicit labels only. Ordinary statements stay general messages.
    label, separator, _ = content.partition(":")
    if separator:
        return {"decision": "decision", "החלטה": "decision",
                "requirement": "requirement", "דרישה": "requirement",
                "constraint": "constraint", "אילוץ": "constraint",
                "known issue": "issue", "בעיה ידועה": "issue"}.get(label.strip().casefold(), "message")
    return "message"


def _chunks(content, sections):
    for section in sections or ({"label": "text", "text": content},):
        remainder = section["text"].strip()
        while remainder:
            excerpt = clip(remainder, 2200)
            if len(excerpt) < len(remainder):
                boundary = max(excerpt.rfind("\n"), excerpt.rfind(" "))
                if boundary > len(excerpt) // 2:
                    excerpt = excerpt[:boundary]
            yield section["label"], excerpt
            remainder = remainder[max(1, len(excerpt) - 44):].lstrip() if len(excerpt) < len(remainder) else ""


def _source(row):
    return {"kind": row["source_kind"], "locator": row["locator"], "sha256": row["source_sha256"],
            **json.loads(row["source_detail"])}


def _view(row):
    if row is None:
        raise KeyError("Memory is unavailable")
    return {
        "id": row["id"], "category": row["category"], "trust": row["trust"],
        "status": row["effective_status"] if "effective_status" in row.keys() else row["status"],
        "title": row["title"], "content": row["content"], "key": row["evidence_key"],
        "source": _source(row),
        "model_context": bool(row["model_context"]), "revision": row["revision"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
        "conflict": bool(row["conflict"]) if "conflict" in row.keys() else False,
    }


class Knowledge:
    def __init__(self, store):
        self.store = store
        self.db = store._db

    def _project(self, project):
        self.store.conversations.project(project)

    def _get(self, project, key):
        return _view(self.db.execute(
            f"SELECT {_ROW} {_JOIN} WHERE m.project=? AND m.id=?", (project, key),
        ).fetchone())

    def get(self, project, key, *, history=False):
        with self.store._lock:
            item = self._get(project, key)
            if history:
                item["revisions"] = [decoded(row, "snapshot")["snapshot"] for row in self.db.execute(
                    "SELECT snapshot FROM project_memory_versions WHERE memory_id=? ORDER BY revision DESC", (key,),
                )]
            return item

    @staticmethod
    def _filters(project, category, trust, status):
        sql = ["m.project=?"]
        arguments = [project]
        for value, allowed, column in ((category, CATEGORIES, "m.category"), (trust, TRUST, "m.trust"),
                                       (status, STATUSES, f"({_STATUS})")):
            if value is not None:
                if value not in allowed:
                    raise ValueError("Invalid memory filter")
                sql.append(column + "=?")
                arguments.append(value)
        return sql, arguments

    def list(self, project, *, category=None, trust=None, status=None, offset=0, limit=25):
        sql, args = self._filters(project, category, trust, status)
        where = " WHERE " + " AND ".join(sql)
        checked_limit(limit, 50)
        if not 0 <= offset <= MAX_ITEMS:
            raise ValueError("Invalid memory offset")
        with self.store._lock:
            self._project(project)
            count = self.db.execute(f"SELECT count(*) {_JOIN}{where}", args).fetchone()[0]
            items = [_view(row) for row in self.db.execute(
                f"""SELECT {_ROW} {_JOIN}{where}
                    ORDER BY m.updated_at DESC,m.id LIMIT ? OFFSET ?""", (*args, limit, offset),
            )]
            return items, count

    def _build_chunks(self, project, identifier, revision, title, content, sections):
        self.db.execute("DELETE FROM project_memory_chunks WHERE memory_id=?", (identifier,))
        chunks = []
        for position, (label, excerpt) in enumerate(_chunks(content, sections)):
            if position == MAX_CHUNKS:
                break
            fingerprint = digest(packed([project, identifier, revision, position, excerpt]))
            terms = " " + " ".join(_keywords(title + " " + excerpt)[:384]) + " "
            chunks.append((identifier, position, clip(label, 240), excerpt, terms, fingerprint))
        self.db.executemany("INSERT INTO project_memory_chunks VALUES(?,?,?,?,?,?)", chunks)

    def _write_item(self, project, *, category, trust, title, content, evidence_key, status,
                    model_context, source, actor, current=None, sections=None, missing=None):
        title = text_field(title, "memory title", 256).strip()
        content = text_field(content, "memory content", MAX_CONTENT)
        if source["kind"] != "conversation" or sections is None:
            content = content.strip()
        evidence_key = evidence_key.strip()
        if len(evidence_key.encode("utf-8")) > 240 or any(ord(char) < 32 for char in evidence_key):
            raise ValueError("Invalid memory conflict key")
        material = (title, content, evidence_key, source, sections)
        if contains_credential_material(json.dumps(material, ensure_ascii=False).encode()):
            raise ValueError("Remove credential material before saving project memory")
        normalized = unicodedata.normalize("NFKC", evidence_key).casefold()
        timestamp = now()
        if not current:
            count = self.db.execute("SELECT count(*) FROM project_memory WHERE project=?", (project,)).fetchone()[0]
            if count >= MAX_ITEMS:
                raise ValueError("Project memory item quota reached")
        identifier = current["id"] if current else uuid.uuid4().hex
        used = self.db.execute("""SELECT coalesce(sum(length(CAST(content AS BLOB))),0)
                                FROM project_memory WHERE project=? AND id<>?""", (project, identifier)).fetchone()[0]
        if used + len(content.encode("utf-8")) > MAX_PROJECT_BYTES:
            raise ValueError("Project memory text quota reached")
        body_digest = digest(content)
        location, source_sha = source["locator"], source["sha256"] or body_digest
        revision = current["revision"] + 1 if current else 1
        detail = packed({field: source[field] for field in ("format", "truncated", "bytes", "revision", "origin")
                         if field in source}, 1024)
        fields = (status, title, content, evidence_key, normalized, body_digest, location,
                  source_sha, detail, int(model_context), revision, timestamp)
        if current:
            self.db.execute("INSERT INTO project_memory_versions VALUES(?,?,?)",
                            (identifier, current["revision"], packed(current, 100_000)))
            self.db.execute("DELETE FROM project_memory_versions WHERE memory_id=? AND revision<=?",
                            (identifier, revision - MAX_REVISIONS))
            self.db.execute("""
                UPDATE project_memory SET status=?,title=?,content=?,evidence_key=?,normalized_key=?,
                    content_sha256=?,locator=?,source_sha256=?,source_detail=?,model_context=?,revision=?,updated_at=? WHERE id=?
            """, (*fields, identifier))
            if missing is not None:
                self.db.execute("UPDATE project_memory SET source_missing=? WHERE id=?", (int(missing), identifier))
        else:
            self.db.execute("""
                INSERT INTO project_memory(id,project,category,trust,source_kind,status,title,content,evidence_key,
                  normalized_key,content_sha256,locator,source_sha256,source_detail,model_context,revision,updated_at,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (identifier, project, category, trust, source["kind"], *fields, timestamp))
        self._build_chunks(project, identifier, revision, title, content, sections)
        self.store._audit(actor, "memory.update" if current else "memory.create",
                          {"project": project, "id": identifier, "revision": revision, "category": category})
        return self._get(project, identifier)

    def _anchor(self, project, anchor, model_context):
        parent = self._get(project, anchor["id"])
        if (parent["revision"] != anchor["revision"] or parent["status"] != "active" or parent["conflict"]
                or parent["source"]["kind"] == "reference" or (model_context and not parent["model_context"])):
            raise MemoryConflict("Review the current, eligible source revision before referencing it")
        return {"kind": "reference", "locator": parent["id"], "revision": parent["revision"],
                "sha256": parent["source"]["sha256"], "origin": parent["source"]["kind"]}

    def create(self, project, *, category, trust, title, content, evidence_key, model_context, actor,
               source=None, sections=None, anchor=None):
        if category not in CATEGORIES or trust not in TRUST:
            raise ValueError("Invalid memory type")
        with self.store._write():
            self._project(project)
            if anchor is not None:
                if category not in {"decision", "pattern", "lesson", "solution", "workflow"} or source is not None:
                    raise ValueError("References are supported for decisions, patterns, lessons, solutions and workflows")
                source = self._anchor(project, anchor, model_context)
            return self._write_item(project, category=category, trust=trust, title=title, content=content,
                                    evidence_key=evidence_key, model_context=model_context, actor=actor,
                                    status="active", source=source or {
                                        "kind": "manual", "locator": "Relay project memory", "sha256": "",
                                    }, sections=sections)

    def _conversation_message(self, project, conversation, message_id):
        row = self.db.execute("""
            SELECT m.content,m.role,m.replies FROM conversation_messages m JOIN conversations c ON m.conversation=c.id
            WHERE c.project=? AND c.id=? AND m.id=?
        """, (project, conversation, message_id)).fetchone()
        if row is None:
            raise KeyError("Project conversation message is unavailable")
        return row

    def quick_save(self, project, *, conversation, message_id, actor):
        """Save the immutable transcript selection once, keeping authorship and quoted material distinct."""
        with self.store._write():
            row = self._conversation_message(project, conversation, message_id)
            locator = f"{conversation}/{message_id}"
            existing = self.db.execute("""
                SELECT id FROM project_memory WHERE project=? AND source_kind='conversation' AND locator=?
                ORDER BY updated_at DESC LIMIT 1
            """, (project, locator)).fetchone()
            if existing:
                return self._get(project, existing["id"])
            sections = []
            for reply in json.loads(row["replies"] or "[]"):
                sections.append({"label": "quoted passage", "text": reply["quote"]})
                if reply["comment"]:
                    sections.append({"label": "user comment", "text": reply["comment"]})
            if row["content"]:
                sections.append({"label": row["role"], "text": row["content"]})
            content = "\n\n".join(part["text"] for part in sections)
            title = clip(" ".join((row["content"] or content).split()), 120)
            return self._write_item(project, category=_message_category(row["content"]),
                                    trust="user_recorded" if row["role"] == "user" else "model_assumption",
                                    title=title, content=content, evidence_key="", model_context=True,
                                    actor=actor, status="active", sections=sections,
                                    source={"kind": "conversation", "locator": locator,
                                            "sha256": digest(content), "origin": row["role"]})

    def from_conversation(self, project, *, conversation, message_id, expected_sha256, title, category, model_context, actor):
        """Promote only the immutable message reviewed by this project's operator."""
        if category not in {"decision", "requirement", "constraint", "issue"} or type(model_context) is not bool:
            raise ValueError("Choose a supported conversation memory category and context permission")
        with self.store._write():
            row = self._conversation_message(project, conversation, message_id)
            if digest(row["content"]) != expected_sha256:
                raise MemoryConflict("Reload the message before recording it in project memory")
            locator = f"{conversation}/{message_id}"
            existing = self.db.execute("""
                SELECT id FROM project_memory WHERE project=? AND source_kind='conversation' AND locator=? AND category=?
            """, (project, locator, category)).fetchone()
            if existing:
                saved = self._get(project, existing["id"])
                if (saved["source"]["sha256"] != expected_sha256 or saved["title"] != title.strip()
                        or saved["model_context"] != model_context or saved["status"] != "active"):
                    raise MemoryConflict("Review the existing memory revision to change its settings")
                return saved
            return self._write_item(project, category=category,
                                    trust="user_recorded" if row["role"] == "user" else "model_assumption",
                                    title=title, content=row["content"], evidence_key="", model_context=model_context,
                                    actor=actor, status="active", source={"kind": "conversation", "locator": locator,
                                    "sha256": expected_sha256, "origin": row["role"]})

    def update(self, project, key, *, expected_revision, title, content, evidence_key, status,
               model_context, actor, anchor=None):
        if status not in STATUSES:
            raise ValueError("Invalid memory status")
        with self.store._write():
            current = self._get(project, key)
            if expected_revision != current["revision"]:
                raise MemoryConflict("Reload the latest memory revision")
            source = dict(current["source"])
            if anchor is not None and (source["kind"] != "reference" or source["locator"] != anchor["id"]):
                raise MemoryConflict("A reference must retain its original project record")
            if source["kind"] == "manual":
                source["sha256"] = ""
            elif source["kind"] == "reference":
                if anchor is not None or status == "active":
                    source = self._anchor(project, anchor or {"id": source["locator"], "revision": source["revision"]},
                                          model_context)
            elif (title, content, evidence_key) != (current["title"], current["content"], current["key"]):
                raise MemoryConflict("Save an independent authored memory to revise source material")
            sections = None
            if source["kind"] not in {"manual", "reference"}:
                # Status and context changes preserve the source labels and exact chunk boundaries.
                sections = [dict(row) for row in self.db.execute(
                    """SELECT label,excerpt AS text FROM project_memory_chunks
                        WHERE memory_id=? ORDER BY position""", (key,),
                )]
            return self._write_item(
                project, category=current["category"], trust=current["trust"], title=title, content=content,
                evidence_key=evidence_key, status=status, model_context=model_context, source=source,
                actor=actor, current=current, sections=sections,
            )

    def delete(self, project, key, revision, actor):
        with self.store._write():
            current = self._get(project, key)
            if current["revision"] != revision:
                raise MemoryConflict("Reload the latest memory revision")
            if current["source"]["kind"] == "repository":
                self.db.execute("INSERT OR IGNORE INTO project_repository_exclusions VALUES(?,?)",
                                (project, current["source"]["locator"]))
            self.db.execute("DELETE FROM project_memory WHERE id=?", (key,))
            self.store._audit(actor, "memory.delete", {"project": project, "id": key, "revision": revision})

    def candidates(self, project, query, *, context=False, category=None, trust=None, status=None):
        sql, args = self._filters(project, category, trust, "active" if context else status)
        if context:
            sql.extend(("m.model_context=1", f"NOT ({_CONFLICT})"))
        direct = _keywords(query)[:16]
        terms = [" " + term + " " for term in dict.fromkeys(direct + translated_keywords(direct))]
        relative = "+".join("CASE WHEN instr(c.terms,?)>0 THEN 1 ELSE 0 END" for _ in terms) or "0"
        where = " AND ".join(sql)
        with self.store._lock:
            self._project(project)
            rows = self.db.execute(f"""
                SELECT m.id,m.project,m.category,m.trust,m.title,m.source_kind,m.locator,m.source_sha256,m.source_detail,
                       m.revision,m.updated_at,c.position,c.label,c.excerpt,c.fingerprint,
                       ({relative}) AS match_count
                {_JOIN} JOIN project_memory_chunks c ON c.memory_id=m.id
                WHERE {where} ORDER BY match_count DESC,c.position,m.updated_at DESC,m.id
                LIMIT {MAX_CANDIDATES}""", (*terms, *args))
            return [{
                "id": row["id"], "chunk_id": f"{row['id']}:{row['position']}", "project": row["project"],
                "category": row["category"], "trust": row["trust"], "title": row["title"],
                "revision": row["revision"], "updated_at": row["updated_at"], "label": row["label"],
                "excerpt": row["excerpt"], "embedding_fingerprint": row["fingerprint"],
                "source": _source(row),
            } for row in rows if not contains_credential_material(json.dumps(
                [row[key] for key in ("title", "excerpt", "label", "locator", "source_detail")],
                ensure_ascii=False).encode())]

    def load_embeddings(self, model_key, fingerprints):
        if not _TOKEN.fullmatch(model_key) or not 1 <= len(fingerprints) <= MAX_CANDIDATES:
            return {}
        with self.store._lock:
            return dict(self.db.execute(
                f"""SELECT fingerprint,vector FROM project_memory_vectors WHERE model_key=?
                    AND fingerprint IN ({','.join('?' for _ in fingerprints)})""", (model_key, *fingerprints),
            ))

    def save_embeddings(self, model_key, entries):
        if not _TOKEN.fullmatch(model_key) or not 1 <= len(entries) <= 80:
            return
        with self.store._write():
            timestamp = now()
            for fingerprint, data in entries.items():
                if not _SHA.fullmatch(fingerprint) or not isinstance(data, bytes) or not 8 <= len(data) <= 32_768:
                    continue
                self.db.execute("""INSERT OR REPLACE INTO project_memory_vectors
                    SELECT ?,?,?,? WHERE EXISTS(SELECT 1 FROM project_memory_chunks WHERE fingerprint=?)""",
                    (fingerprint, model_key, data, timestamp, fingerprint))
                # Keep at most two artifact versions per chunk.
                self.db.execute("""DELETE FROM project_memory_vectors WHERE fingerprint=?
                    AND model_key NOT IN (SELECT model_key FROM project_memory_vectors WHERE fingerprint=?
                    ORDER BY cached_at DESC,model_key LIMIT 2)""", (fingerprint, fingerprint))
            self.db.execute("""DELETE FROM project_memory_vectors WHERE (fingerprint,model_key) IN (
                SELECT fingerprint,model_key FROM project_memory_vectors
                ORDER BY cached_at DESC,fingerprint,model_key LIMIT -1 OFFSET ?)""", (MAX_VECTOR_CACHE,))

    def repository_state(self, project):
        with self.store._lock:
            row = self.db.execute("SELECT * FROM project_repository_memory WHERE project=?", (project,)).fetchone()
            return dict(row) if row else None

    def mark_repository_dirty(self, project):
        with self.store._write():
            self.db.execute("UPDATE project_repository_memory SET dirty=1 WHERE project=?", (project,))

    def repository_rows(self, project):
        with self.store._lock:
            return {row["locator"]: row["source_sha256"] for row in self.db.execute(
                """SELECT locator,source_sha256 FROM project_memory WHERE project=? AND source_kind='repository'
                   AND source_missing=0""",
                (project,),
            )}

    def repository_exclusions(self, project):
        with self.store._lock:
            return {row[0] for row in self.db.execute(
                "SELECT path FROM project_repository_exclusions WHERE project=?", (project,),
            )}

    def sync_repository(self, project, revision, manifest, changed, *, model_context, actor):
        with self.store._write():
            self._project(project)
            policy = self.repository_state(project)
            change_policy = policy is not None and bool(policy["model_context"]) != model_context
            exclusions = self.repository_exclusions(project)
            # Clear the coarse invalidation only in the same transaction as new source data.
            self.db.execute("""INSERT INTO project_repository_memory VALUES(?,?,?,0,?)
                ON CONFLICT(project) DO UPDATE SET revision=excluded.revision,
                model_context=excluded.model_context,dirty=0,updated_at=excluded.updated_at""",
                (project, revision, int(model_context), now()))
            previous = {row["locator"]: (_view(row), bool(row["source_missing"])) for row in self.db.execute(
                """SELECT * FROM project_memory WHERE project=? AND source_kind='repository'""", (project,),
            )}
            stats = {"added": 0, "updated": 0, "unchanged": 0, "stale": 0, "revision": revision}
            for path, row in changed.items():
                if path in exclusions:
                    continue
                current, was_missing = previous.get(path, (None, False))
                opted_in = (current["model_context"] if current and not change_policy else model_context)
                self._write_item(
                    project, category="repository", trust="untrusted", title=path, content=row["content"],
                    evidence_key="", status=current["status"] if current else "active", model_context=opted_in,
                    actor=actor, source={"kind": "repository", "locator": path, "sha256": row["sha256"],
                                         "bytes": row["size"], "truncated": row["truncated"]},
                    current=dict(current, status="stale") if was_missing else current, missing=False,
                )
                stats["updated" if current else "added"] += 1
            for path, (current, was_missing) in previous.items():
                if path in changed:
                    continue
                present = path in manifest
                opted_in = model_context if change_policy else current["model_context"]
                newly_missing = not present and not was_missing
                if newly_missing or opted_in != current["model_context"]:
                    self._write_item(
                        project, category="repository", trust="untrusted", title=path, content=current["content"],
                        evidence_key="", status=current["status"], model_context=opted_in,
                        source=current["source"], actor=actor,
                        current=dict(current, status="stale") if was_missing else current, missing=not present,
                    )
                    stats["stale" if newly_missing else "updated"] += 1
                elif present:
                    stats["unchanged"] += 1
            return stats

    def lesson(self, project, run_id, category, title, content, source_sha256=""):
        with self.store._write():
            if self.db.execute("""SELECT 1 FROM project_memory WHERE project=? AND source_kind='run'
                                  AND locator=? AND category=?""", (project, run_id, category)).fetchone():
                return
            self._write_item(
                project, category=category, trust="observed", title=title, content=content,
                evidence_key="", status="active", model_context=False, actor="runtime",
                source={"kind": "run", "locator": run_id, "sha256": source_sha256},
            )
