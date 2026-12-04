"""Reviewed local skills: scoped immutable definitions, optimistic activation and bounded reads."""

import json
import re
import sqlite3
import time
from contextlib import closing
from unicodedata import normalize

from memory.hybrid import search_local
from memory.knowledge import Knowledge
from memory.retrieval import tokens
from memory.store import Store, identifier
from .skill_contract import (MAX_OUTPUT, MAX_SECONDS, canonical, capabilities, catalog, check_argument,
                             digest, parameterize_definition, validate_definition, validate_inputs)

SLUG = re.compile(r"[a-z][a-z0-9_-]{0,47}")
HEBREW_MARKS = re.compile(r"[\u0591-\u05bd\u05bf-\u05c2\u05c4-\u05c5\u05c7]")


def _terms(text):
    return set(tokens(HEBREW_MARKS.sub("", normalize("NFKC", text))))


def _phrase_match(words, phrase):
    terms = _terms(phrase)
    overlap = len(words & terms)
    if terms and overlap == len(terms):
        return 3 * overlap + 4
    if overlap >= 2 and 2 * overlap > len(terms):
        return 3 * overlap
    return 0


class SkillConflict(ValueError):
    """A reviewed revision or lifecycle precondition has changed."""


def _search(store, project, args):
    limit = args.get("limit", 3)
    query = args["query"]
    candidates = Knowledge(store).candidates(project, query, context=True)
    # Rank scoped chunks using the same offline bilingual path as project memory.
    matches = search_local(query, candidates, limit=24, bilingual=True, rerank=True)
    items, seen = [], set()
    for item in matches["items"]:
        key = item["id"]
        if key in seen:
            continue
        seen.add(key)
        hit = {name: item[name] for name in ("id", "title", "revision", "trust")}
        if args.get("include_excerpts", True):
            hit["excerpt"] = item["excerpt"][:320]
        items.append(hit)
        if len(items) == limit:
            break
    return {"count": len(items), "items": items}


def _dispatch(store, project, name, args):
    if name == "project.summary":
        row = store.conversations.project(project)
        recent = store._db.execute(
            "SELECT id,status FROM tasks WHERE project=? ORDER BY created_at DESC,id LIMIT 8", (project,))
        return {"project": project, "title": row["title"], "recent_tasks": [dict(r) for r in recent]}
    if name == "project.source_status":
        row = Knowledge(store).repository_state(project)
        return {"indexed": row is not None, "revision": row["revision"] if row else None,
                "dirty": bool(row and row["dirty"])}
    if name == "project.memory_search":
        return _search(store, project, args)
    if name == "text.normalize":
        value = " ".join(args["text"].split())
        return {"text": value.casefold() if args.get("lowercase", False) else value}
    raise PermissionError("Unregistered skill operation")


def _execute(store, project, definition, inputs, allowed):
    if not set(capabilities(definition)) <= set(allowed):
        raise PermissionError("The caller lacks a required skill capability")
    inputs = validate_inputs(definition, inputs)
    deadline = time.monotonic() + MAX_SECONDS
    # Only held inside the registry's transaction or on the disposable fixture connection.
    store._db.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
    try:
        return _steps(store, project, definition, inputs, deadline)
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
            raise ValueError("Skill execution exceeded its time budget") from None
        raise
    finally:
        store._db.set_progress_handler(None, 0)


def _steps(store, project, definition, inputs, deadline):
    completed = []
    for step in definition["steps"]:
        args = {}
        for key, value in step["arguments"].items():
            if type(value) is dict and "input" in value:
                value = inputs[value["input"]]
            elif type(value) is dict:
                value = completed[value["step"]]["result"][value["field"]]
            check_argument(key, value)
            args[key] = value
        result = _dispatch(store, project, step["action"], args)
        completed.append({"action": step["action"], "result": result})
        canonical(completed, MAX_OUTPUT)
        if time.monotonic() > deadline:
            raise ValueError("Skill execution exceeded its time budget")
    return completed


def _test(definition):
    passed, failed = 0, 0
    with closing(Store(":memory:")) as scratch:
        scratch.conversations.create_project("skill-fixture", "Skill fixture", actor="admin")
        for case in definition["tests"]:
            try:
                steps = _execute(scratch, "skill-fixture", definition, case["inputs"], capabilities(definition))
                matches = all(canonical(steps[c["step"]]["result"][c["field"]]) == canonical(c["equals"])
                              for c in case["expect"])
            except ValueError:
                matches = False
            if matches:
                passed += 1
            else:
                failed += 1
    return {"passed": passed, "failed": failed}


def _origin(value, project):
    if value is None:
        return None
    keys = {"project", "receipt_id", "scope", "slug", "version", "digest"}
    if (type(value) is not dict or value.keys() not in (keys, keys | {"parameterize", "creator"}) or value["project"] != project
            or type(value["receipt_id"]) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", value["receipt_id"])
            or value["scope"] not in ("global", "project") or type(value["slug"]) is not str
            or not SLUG.fullmatch(value["slug"]) or type(value["version"]) is not int or value["version"] < 1
            or type(value["digest"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", value["digest"])):
        raise ValueError("Invalid verified skill origin")
    if "parameterize" in value:
        from .engineering_skills import skill_pin
        if value["creator"] != skill_pin("skill-creator"):
            raise SkillConflict("The skill creator changed before the draft could be saved")
        params = value["parameterize"]
        if type(params) is not dict or params.keys() != {"step", "argument", "trigger"}:
            raise ValueError("Invalid parameterized origin")
    return canonical(value)


class SkillRegistry:
    catalog = staticmethod(catalog)

    def __init__(self, store):
        self.store = store
        self.db = store._db

    def _identity(self, project, scope, slug):
        self.store.conversations.project(project)
        if scope not in ("global", "project") or type(slug) is not str or not SLUG.fullmatch(slug):
            raise ValueError("Invalid skill identity")
        return (project if scope == "project" else "", slug)

    def _head(self, key):
        row = self.db.execute("SELECT generation,active_version FROM reviewed_skills WHERE owner=? AND slug=?", key).fetchone()
        if row is None:
            raise KeyError("Skill unavailable")
        return row

    @staticmethod
    def _cas(expected, actual):
        if type(expected) is not int or expected < 0:
            raise ValueError("An integer skill generation is required")
        if expected != actual:
            raise SkillConflict("Skill generation changed; refresh the reviewed version")

    def _version(self, key, version):
        if version is not None and (type(version) is not int or version < 1):
            raise ValueError("Invalid skill version")
        if version is None:
            row = self.db.execute("""SELECT * FROM reviewed_skill_versions
                WHERE owner=? AND slug=? ORDER BY version DESC LIMIT 1""", key).fetchone()
        else:
            row = self.db.execute("SELECT * FROM reviewed_skill_versions WHERE owner=? AND slug=? AND version=?",
                                  (*key, version)).fetchone()
        if row is None:
            raise KeyError("Skill version unavailable")
        return row

    def _history(self, key):
        rows = self.db.execute("""SELECT version,digest,validated,test_result,ever_enabled FROM reviewed_skill_versions
            WHERE owner=? AND slug=? ORDER BY version DESC""", key)
        return [{"version": r["version"], "digest": r["digest"], "validated": bool(r["validated"]),
                 "tested": self._passed(r), "ever_enabled": bool(r["ever_enabled"])} for r in rows]

    @staticmethod
    def _passed(row):
        result = json.loads(row["test_result"]) if row["test_result"] else {}
        return result.get("passed", 0) > 0 and result.get("failed") == 0

    def _view(self, project, key, version):
        row = self._version(key, version)
        definition = json.loads(row["definition"])
        origin = json.loads(row["origin"]) if row["origin"] else None
        return {"scope": "project" if key[0] else "global", "slug": key[1], **dict(self._head(key)),
                "version": row["version"], "definition": definition, "digest": row["digest"],
                "validated": bool(row["validated"]), "tested": self._passed(row),
                "test_result": json.loads(row["test_result"]) if row["test_result"] else None,
                "capabilities": capabilities(definition), "history": self._history(key),
                "origin": origin if origin and origin["project"] == project else None}

    def get(self, project, scope, slug, version=None):
        with self.store._lock:
            return self._view(project, self._identity(project, scope, slug), version)

    def list(self, project):
        with self.store._lock:
            self.store.conversations.project(project)
            return [self._view(project, tuple(row), None) for row in self.db.execute(
                "SELECT owner,slug FROM reviewed_skills WHERE owner IN ('',?) ORDER BY slug,owner DESC", (project,))]

    def discover(self, project, query):
        if type(query) is not str or not query.strip() or len(query.encode()) > 4096:
            raise ValueError("Invalid skill discovery query")
        words = _terms(query)
        scored = []
        with self.store._lock:
            self.store.conversations.project(project)
            rows = self.db.execute("""SELECT h.owner,h.slug,v.version,v.digest,v.definition FROM reviewed_skills h
                JOIN reviewed_skill_versions v ON (v.owner,v.slug,v.version)=(h.owner,h.slug,h.active_version)
                WHERE h.owner IN ('',?)""", (project,))
            for row in rows:
                definition = json.loads(row["definition"])
                trigger_score = max(_phrase_match(words, trigger) for trigger in definition["triggers"])
                score = trigger_score + _phrase_match(words, definition["title"])
                if score:
                    scored.append({"scope": "project" if row["owner"] else "global", "slug": row["slug"],
                                   "version": row["version"], "digest": row["digest"], "title": definition["title"],
                                   "description": definition["description"], "capabilities": capabilities(definition),
                                   "score": score})
        return sorted(scored, key=lambda x: (-x["score"], x["scope"] != "project", x["slug"]))[:12]

    def _retain_tests(self, key, definition):
        authored = {canonical(case) for case in definition["tests"]}
        for row in self.db.execute("SELECT definition FROM reviewed_skill_versions WHERE owner=? AND slug=? AND ever_enabled=1", key):
            if any(canonical(case) not in authored for case in json.loads(row["definition"])["tests"]):
                raise SkillConflict("Keep all regression cases from released skill versions")

    def _check_origin(self, project, scope, slug, definition, origin, expected_generation):
        if scope != "project" or expected_generation != 0:
            raise SkillConflict("A verified run may derive only a new project-local skill")
        source = self._identity(project, origin["scope"], origin["slug"])
        if source == (project, slug):
            raise SkillConflict("Choose a distinct derived skill identity")
        receipt = self.db.execute("""SELECT scope,slug,version,generation,digest,step_count
            FROM skill_run_receipts WHERE project=? AND id=?""", (project, origin["receipt_id"])).fetchone()
        if receipt is None or any(receipt[k] != origin[k] for k in ("scope", "slug", "version", "digest")):
            raise SkillConflict("The derivation requires a matching verified project receipt")
        head = self._head(source)
        row = self._version(source, origin["version"])
        original = json.loads(row["definition"])
        expected = original
        if "parameterize" in origin:
            expected = parameterize_definition(original, **origin["parameterize"])
            trigger = expected["title"].casefold()
            active = self.db.execute("""SELECT v.definition FROM reviewed_skills h JOIN reviewed_skill_versions v
                ON (v.owner,v.slug,v.version)=(h.owner,h.slug,h.active_version) WHERE h.owner IN ('',?)""", (project,))
            for installed in active:
                current = json.loads(installed["definition"])
                if any(name.strip().casefold() == trigger for name in [current["title"], *current["triggers"]]):
                    raise SkillConflict("An enabled skill already answers this trigger")
        if (head["active_version"] != origin["version"] or head["generation"] != receipt["generation"]
                or digest(original) != receipt["digest"] or expected != definition
                or row["digest"] != receipt["digest"] or receipt["step_count"] != len(definition["steps"])
                or not row["validated"] or not self._passed(row)):
            raise SkillConflict("The reviewed source or its receipt changed")

    def draft(self, project, scope, slug, definition, *, expected_generation, actor="admin", origin=None):
        definition = validate_definition(definition)
        provenance = _origin(origin, project)
        with self.store._write():
            key = self._identity(project, scope, slug)
            if origin is not None:
                self._check_origin(project, scope, slug, definition, origin, expected_generation)
            row = self.db.execute("SELECT generation FROM reviewed_skills WHERE owner=? AND slug=?", key).fetchone()
            self._cas(expected_generation, row["generation"] if row else 0)
            if row:
                self._retain_tests(key, definition)
                version = self._version(key, None)["version"] + 1
                if version > 32:
                    raise ValueError("Skill version limit reached")
                self.db.execute("UPDATE reviewed_skills SET generation=generation+1 WHERE owner=? AND slug=?", key)
            else:
                count = self.db.execute("SELECT COUNT(*) FROM reviewed_skills WHERE owner=?", (key[0],)).fetchone()[0]
                if count >= 64:
                    raise ValueError("Skill scope limit reached")
                self.db.execute("INSERT INTO reviewed_skills(owner,slug,generation) VALUES(?,?,1)", key)
                version = 1
            self.db.execute("""INSERT INTO reviewed_skill_versions(owner,slug,version,digest,definition,origin)
                VALUES(?,?,?,?,?,?)""", (*key, version, digest(definition), canonical(definition), provenance))
            self._audit(actor, "draft", project, scope, slug, version, expected_generation + 1)
            return self._view(project, key, version)

    def _audit(self, actor, action, project, scope, slug, version, generation):
        self.store._audit(actor, "skill." + action, {"project": project, "scope": scope, "slug": slug,
                                                     "version": version, "generation": generation})

    def _change(self, action, project, scope, slug, version, expected_generation, actor):
        if type(version) is not int or version < 1:
            raise ValueError("An exact skill version is required")
        with self.store._write():
            key = self._identity(project, scope, slug)
            head = self._head(key)
            self._cas(expected_generation, head["generation"])
            row = self._version(key, version)
            definition = validate_definition(json.loads(row["definition"]))
            if row["digest"] != digest(definition):
                raise SkillConflict("Skill content digest changed")
            active = head["active_version"]
            pin = (*key, version)
            if action == "validate":
                self.db.execute("UPDATE reviewed_skill_versions SET validated=1 WHERE owner=? AND slug=? AND version=?", pin)
            elif action == "test":
                if not row["validated"]:
                    raise SkillConflict("Validate this exact version before testing")
                result = _test(definition)
                self.db.execute("UPDATE reviewed_skill_versions SET test_result=? WHERE owner=? AND slug=? AND version=?",
                                (canonical(result), *pin))
                if result["failed"] and active == version:
                    active = None
            elif action == "disable":
                if active != version:
                    raise SkillConflict("Only the current active version can be disabled")
                active = None
            else:
                if not row["validated"] or not self._passed(row) or active == version:
                    raise SkillConflict("Activate a tested, inactive skill version")
                highest = self.db.execute("""SELECT MAX(version) FROM reviewed_skill_versions
                    WHERE owner=? AND slug=? AND ever_enabled=1""", key).fetchone()[0] or 0
                if action == "rollback":
                    if not row["ever_enabled"] or version >= (active or highest):
                        raise SkillConflict("Select a previously activated older revision to roll back")
                elif version < highest:
                    raise SkillConflict("Use rollback for an older released revision")
                else:
                    self._retain_tests(key, definition)
                self.db.execute("UPDATE reviewed_skill_versions SET ever_enabled=1 WHERE owner=? AND slug=? AND version=?", pin)
                active = version
            self.db.execute("UPDATE reviewed_skills SET active_version=?,generation=generation+1 WHERE owner=? AND slug=?",
                            (active, *key))
            self._audit(actor, action, project, scope, slug, version, expected_generation + 1)
            return self._view(project, key, version)

    def validate(self, project, scope, slug, version, *, expected_generation, actor="admin"):
        return self._change("validate", project, scope, slug, version, expected_generation, actor)

    def test(self, project, scope, slug, version, *, expected_generation, actor="admin"):
        return self._change("test", project, scope, slug, version, expected_generation, actor)

    def enable(self, project, scope, slug, version, *, expected_generation, actor="admin"):
        return self._change("enable", project, scope, slug, version, expected_generation, actor)

    def disable(self, project, scope, slug, version, *, expected_generation, actor="admin"):
        return self._change("disable", project, scope, slug, version, expected_generation, actor)

    def rollback(self, project, scope, slug, version, *, expected_generation, actor="admin"):
        return self._change("rollback", project, scope, slug, version, expected_generation, actor)

    def run(self, project, scope, slug, version, inputs, *, allowed_capabilities, actor="worker",
            expected_generation=None, on_complete=None):
        identifier(actor)
        if type(version) is not int or version < 1:
            raise ValueError("An exact skill version is required")
        with self.store._write():
            key = self._identity(project, scope, slug)
            head = self._head(key)
            if expected_generation is not None:
                self._cas(expected_generation, head["generation"])
            if head["active_version"] != version:
                raise SkillConflict("Skill version is disabled or changed")
            row = self._version(key, version)
            definition = validate_definition(json.loads(row["definition"]))
            if not self._passed(row) or not row["validated"] or digest(definition) != row["digest"]:
                raise SkillConflict("Skill release validation no longer matches")
            steps = _execute(self.store, project, definition, inputs, allowed_capabilities)
            result = {"project": project, "scope": scope, "slug": slug, "version": version, "digest": row["digest"],
                      "generation": head["generation"], "status": "completed", "steps": steps}
            if on_complete is not None:
                # The host persists the public receipt, audit and optional workflow checkpoint in this transaction.
                return on_complete(result)
            self._audit(actor, "run", project, scope, slug, version, head["generation"])
            return result
