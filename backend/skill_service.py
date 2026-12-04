"""Trusted entry point for checked local skill execution and receipt-bound reuse."""

import hashlib
import json
import uuid

from memory.store import now
from tools.skill_contract import parameterize_definition
from tools.skills import SkillConflict, SkillRegistry, validate_inputs


# These are the local operations the operator, conversation and scheduled-run hosts can grant.
# Activating a new tool in registry code alone does not extend this boundary.
READ_GRANTS = frozenset({"project.read", "source.index.read", "memory.context.read", "text.transform"})
MAX_RECEIPTS = 256


def fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


class SkillService:
    def __init__(self, store):
        self.store = store
        self.registry = SkillRegistry(store)

    def review_execution(self, project, scope, slug, version, inputs):
        self.store.conversations.project(project)
        state = self.registry.get(project, scope, slug, version)
        if state["active_version"] != version or not state["tested"] or not state["validated"]:
            raise SkillConflict("Review the enabled skill version before running it")
        if not READ_GRANTS.issuperset(state["capabilities"]):
            raise PermissionError("This skill requires unavailable host capabilities")
        validated = validate_inputs(state["definition"], inputs)
        return {"scope": scope, "slug": slug, "version": version, "generation": state["generation"],
                "digest": state["digest"], "capabilities": sorted(state["capabilities"]),
                "input_sha256": fingerprint(validated), "project": project}

    def execute(self, project, scope, slug, version, inputs, *, actor, expected=None, conversation_run=None):
        with self.store._lock:
            if conversation_run is not None:
                conversation, run_id = conversation_run
                saved = self.store.conversations.skill_checkpoint(project, conversation, run_id, expected)
                if saved is not None:
                    return saved
            pin = self.review_execution(project, scope, slug, version, inputs)
            if expected is not None and pin != expected:
                raise SkillConflict("The reviewed skill or inputs changed before execution")

            def complete(result):
                if result["status"] != "completed" or result["digest"] != pin["digest"] or not result["steps"]:
                    raise SkillConflict("The executed skill did not return a complete matching result")
                receipt_id = uuid.uuid4().hex
                receipt = {**result, "actor": actor, "receipt_id": receipt_id, "output": result["steps"][-1]["result"]}
                self.store._db.execute("""
                    INSERT INTO skill_run_receipts(id,project,actor,scope,slug,version,generation,digest,input_sha256,
                        result_sha256,step_count,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    """, (receipt_id, project, actor, scope, slug, version, pin["generation"], pin["digest"],
                          pin["input_sha256"], fingerprint(result["steps"]), len(result["steps"]), now()))
                self.store._db.execute("""
                    DELETE FROM skill_run_receipts WHERE project=? AND id NOT IN (
                        SELECT id FROM skill_run_receipts WHERE project=? ORDER BY created_at DESC,id LIMIT ?)
                    """, (project, project, MAX_RECEIPTS))
                detail = {key: receipt[key] for key in ("project", "scope", "slug", "version", "generation", "receipt_id")}
                if conversation_run is not None:
                    self.store.conversations.save_skill_checkpoint(project, conversation, run_id, pin, receipt)
                    detail.update(conversation=conversation, run_id=run_id)
                self.store._audit(actor, "skill.run", detail)
                return receipt

            return self.registry.run(project, scope, slug, version, inputs, actor=actor, on_complete=complete,
                                     expected_generation=pin["generation"], allowed_capabilities=READ_GRANTS)

    def receipts(self, project, limit):
        with self.store._lock:
            rows = self.store._db.execute("""
                SELECT id AS receipt_id,actor,scope,slug,version,digest,generation,step_count,created_at
                FROM skill_run_receipts WHERE project=? ORDER BY created_at DESC,id LIMIT ?
                """, (project, limit))
            return [dict(row) for row in rows]

    def derive(self, project, slug, receipt_id, *, expected_generation, actor, parameterize=None):
        if expected_generation != 0:
            raise SkillConflict("Choose a new project skill name for the derived workflow")
        with self.store._lock:
            receipt = self.store._db.execute("SELECT * FROM skill_run_receipts WHERE project=? AND id=?",
                                             (project, receipt_id)).fetchone()
            if receipt is None:
                raise KeyError("Unknown project execution receipt")
            original = self.registry.get(project, receipt["scope"], receipt["slug"], receipt["version"])
            if (original["active_version"] != receipt["version"] or original["digest"] != receipt["digest"]
                    or original["generation"] != receipt["generation"] or not original["tested"]):
                raise SkillConflict("The source skill changed. Execute the reviewed version again")
            origin = {name: receipt[name] for name in ("project", "scope", "slug", "version", "digest")}
            definition = original["definition"]
            if parameterize is not None:
                from tools.engineering_skills import skill_pin
                creator = skill_pin("skill-creator")
                definition = parameterize_definition(definition, **parameterize)
                origin.update(parameterize=parameterize, creator=creator)
            draft = self.registry.draft(project, "project", slug, definition, expected_generation=0,
                                       origin={**origin, "receipt_id": receipt_id}, actor=actor)
            return dict(draft, creator=creator) if parameterize is not None else draft

    def match(self, project, goal, *, text_input=None, automatic=False):
        if automatic and (not goal.strip() or len(goal.encode()) > 4096):
            return None
        matches = self.registry.discover(project, goal)
        if not matches or (len(matches) > 1 and matches[0]["score"] == matches[1]["score"]):
            if automatic:
                return None
            raise ValueError("The request needs one matching skill. Select one in Skills or refine the task")
        best = matches[0]
        state = self.registry.get(project, best["scope"], best["slug"], best["version"])
        if automatic:
            # Enablement is necessary but fuzzy discovery alone cannot invoke a skill.
            names = [state["definition"]["title"], *state["definition"]["triggers"]]
            request = " ".join(goal.casefold().strip(" .!?").split())
            if not any(request == " ".join(name.casefold().split()) for name in names):
                return None
        fields = state["definition"]["inputs"]
        if len(fields) == 1 and next(iter(fields.values()))["type"] == "text":
            inputs = {next(iter(fields)): text_input if text_input is not None else goal}
        elif text_input is not None:
            raise ValueError("This skill cannot accept excerpt replies. Choose a text-input skill or use conversation mode")
        else:
            if automatic and fields:
                return None
            inputs = {}
        pin = self.review_execution(project, best["scope"], best["slug"], best["version"], inputs)
        return pin, inputs
