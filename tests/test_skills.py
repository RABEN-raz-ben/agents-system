"""Immutable scoped skill versions, declared examples and the independent host grant boundary."""

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from memory.knowledge import Knowledge
from memory.store import Store
from tools import skills
from tools.skills import SkillConflict, SkillRegistry, catalog, validate_definition, validate_inputs


def brief():
    return {
        "schema_version": 1, "title": "Project brief", "description": "Prepare a bounded status summary",
        "instructions": "Read only this project's durable metadata.",
        "triggers": ["project brief", "סיכום פרויקט"], "inputs": {},
        "steps": [{"action": "project.summary", "arguments": {}},
                  {"action": "text.normalize", "arguments": {"text": {"step": 0, "field": "title"}, "lowercase": True}}],
        "tests": [{"inputs": {}, "expect": [{"step": 0, "field": "project", "equals": "skill-fixture"},
                                            {"step": 1, "field": "text", "equals": "skill fixture"}]}],
    }


def lookup():
    return {**brief(), "title": "Evidence lookup", "triggers": ["indexed evidence", "מידע מתועד"],
            "inputs": {"query": {"type": "text", "required": True},
                       "hits": {"type": "integer", "required": False, "default": 2},
                       "detail": {"type": "boolean", "required": False, "default": False}},
            "steps": [{"action": "project.memory_search", "arguments": {
                "query": {"input": "query"}, "limit": {"input": "hits"}, "include_excerpts": {"input": "detail"}}},
                {"action": "project.source_status", "arguments": {}}],
            "tests": [{"inputs": {"query": "archive"}, "expect": [{"step": 0, "field": "count", "equals": 0},
                                                                  {"step": 1, "field": "indexed", "equals": False}]}]}


class ReviewedSkillTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name, "relay.db")
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.registry = SkillRegistry(self.store)
        for project in ("atlas", "other"):
            self.store.conversations.create_project(project, "  " + project.upper() + "  ", actor="admin")

    def draft(self, definition=None, scope="project", **kwargs):
        return self.registry.draft("atlas", scope, "brief", definition or brief(), **{"expected_generation": 0, **kwargs})

    def change(self, state, op):
        return getattr(self.registry, op)("atlas", state["scope"], state["slug"], state["version"],
                                          expected_generation=state["generation"])

    def release(self, draft):
        for op in ("validate", "test", "enable"):
            draft = self.change(draft, op)
        return draft

    def test_review_cas_and_immutable_rollback_survive_restart(self):
        first = self.draft()
        self.assertIsNone(first["active_version"])
        self.assertEqual(self.registry.discover("atlas", "project brief"), [])
        with self.assertRaises(SkillConflict):
            self.change(first, "enable")
        validated = self.change(first, "validate")
        with self.assertRaises(SkillConflict):
            self.change(first, "test")
        tested = self.change(validated, "test")
        self.assertEqual(tested["test_result"], {"passed": 1, "failed": 0})
        active = self.change(tested, "enable")
        second = self.draft({**brief(), "description": "Read the next version"}, expected_generation=active["generation"])
        self.assertEqual(self.registry.discover("atlas", "סיכום פרויקט")[0]["version"], 1)
        with self.assertRaises(SkillConflict):
            self.registry.run("atlas", "project", "brief", 1, {}, allowed_capabilities=first["capabilities"],
                              expected_generation=active["generation"])
        current = self.release(second)
        disabled = self.change(current, "disable")
        with self.assertRaises(SkillConflict):
            self.registry.run("atlas", "project", "brief", 2, {}, allowed_capabilities=current["capabilities"])
        restored = self.registry.rollback("atlas", "project", "brief", 1, expected_generation=disabled["generation"])
        self.assertEqual((restored["digest"], restored["history"][0]["version"]), (first["digest"], 2))
        with closing(Store(self.path)) as reopened:
            restarted = SkillRegistry(reopened)
            self.assertEqual(restarted.get("atlas", "project", "brief", 1)["active_version"], 1)
            out = restarted.run("atlas", "project", "brief", 1, {}, allowed_capabilities=restored["capabilities"])
        self.assertEqual(out["steps"][-1]["result"], {"text": "atlas"})
        self.assertEqual({r["action"] for r in self.store.audits() if r["action"].startswith("skill.")},
                         {"skill.draft", "skill.validate", "skill.test", "skill.enable",
                          "skill.disable", "skill.rollback", "skill.run"})

    def test_regression_tests_cannot_be_edited_or_lost_by_racing_drafts(self):
        first = self.release(self.draft())
        changed = brief()
        changed["tests"][0]["expect"][0]["field"] = "title"
        with self.assertRaises(SkillConflict):
            self.draft(changed, expected_generation=first["generation"])
        next_def = brief()
        next_def["tests"].append({"inputs": {}, "expect": [{"step": 0, "field": "title", "equals": "Skill fixture"}]})
        second = self.draft(next_def, expected_generation=first["generation"])
        older_candidate = self.draft(brief(), expected_generation=second["generation"])
        second["generation"] = older_candidate["generation"]
        second = self.release(second)
        older_candidate["generation"] = second["generation"]
        older_candidate = self.change(self.change(older_candidate, "validate"), "test")
        with self.assertRaises(SkillConflict):
            self.change(older_candidate, "enable")

    def test_declared_failing_case_is_recorded_and_cannot_activate(self):
        wrong = brief()
        wrong["tests"][0]["expect"][1]["equals"] = "different"
        tested = self.change(self.change(self.draft(wrong), "validate"), "test")
        self.assertEqual(tested["test_result"], {"passed": 0, "failed": 1})
        self.assertFalse(tested["tested"])
        with self.assertRaises(SkillConflict):
            self.change(tested, "enable")
        self.assertEqual(self.registry.discover("atlas", "project brief"), [])

    def test_strict_grammar_rejects_unknown_effects_references_and_uncovered_steps(self):
        for mutate in (
            lambda d: d.update(schema_version=True),
            lambda d: d.update(capabilities=["project.write"]),
            lambda d: d.update(instructions=" "),
            lambda d: d["steps"][0].update(action="network.fetch"),
            lambda d: d["steps"][0]["arguments"].update(project="other"),
            lambda d: d["steps"][1]["arguments"].update(text={"step": 1, "field": "text"}),
            lambda d: d["steps"][1]["arguments"].update(text={"step": 0, "field": "recent_tasks"}),
            lambda d: d["steps"][1]["arguments"].update(text={"input": "missing"}),
            lambda d: d["steps"].extend(d["steps"] * 3),
            lambda d: d.update(tests=[]),
            lambda d: d["tests"][0].update(expect=[]),
            lambda d: d["tests"][0]["expect"].pop(),
            lambda d: d["tests"][0]["expect"][0].update(field="truth"),
            lambda d: d["steps"][0].update(script="print('ok')"),
            lambda d: d.update(instructions="x" * 3000),
        ):
            definition = brief()
            mutate(definition)
            with self.subTest(definition=definition), self.assertRaises(ValueError):
                self.draft(definition)
        self.assertEqual(self.registry.list("atlas"), [])

    def test_discovery_orders_by_triggers_and_enforces_scope_independently_of_grants(self):
        local = self.release(self.draft())
        shared = self.release(self.draft(scope="global"))
        self.assertEqual([r["scope"] for r in self.registry.discover("atlas", "סיכום פרויקט")], ["project", "global"])
        self.assertEqual(self.registry.discover("atlas", "deploy the project"), [])
        self.assertEqual(len(self.registry.discover("atlas", "סִיכּוּם פְּרוֹיֶקְט")), 2)
        self.assertEqual(self.registry.discover("other", "project brief")[0]["scope"], "global")
        self.assertEqual(len(self.registry.list("other")), 1)
        with self.assertRaises(KeyError):
            self.registry.get("other", "project", "brief")
        for grants in ([], ["project.read"], ["text.transform"], ["project.read", "grant.everything"]):
            with self.subTest(grants=grants), self.assertRaises(PermissionError):
                self.registry.run("atlas", "project", "brief", 1, {}, allowed_capabilities=grants)
        self.assertEqual(self.registry.run("other", "global", "brief", 1, {},
                         allowed_capabilities=shared["capabilities"])["steps"][0]["result"]["project"], "other")
        self.assertEqual(local["definition"]["title"], shared["definition"]["title"])

    def test_typed_defaults_literal_search_and_filtered_project_evidence(self):
        state = self.release(self.draft(lookup()))
        memory = Knowledge(self.store)
        for project, title, exposed in (("atlas", "Atlas public", True), ("atlas", "Blind", False),
                                       ("other", "Foreign", True)):
            memory.create(project, category="decision", trust="user_recorded", title=title, content="Archive material",
                          evidence_key=title, model_context=exposed, actor="user")
        def execute(**inputs):
            return self.registry.run("atlas", "project", "brief", 1, inputs, allowed_capabilities=state["capabilities"])

        result = execute(query="Archive")
        hits = result["steps"][0]["result"]["items"]
        self.assertEqual([r["title"] for r in hits], ["Atlas public"])
        self.assertNotIn("excerpt", hits[0])
        self.assertEqual(execute(query="Archive", detail=True)["steps"][0]["result"]["items"][0]["excerpt"],
                         "Archive material")
        self.assertEqual(result["steps"][1]["result"], {"indexed": False, "dirty": False, "revision": None})
        for inputs in ({}, {"query": "a", "hits": True}, {"query": "a", "detail": 1}, {"query": "a", "hits": 6},
                       {"query": "a", "project": "other"}, {"query": "x"*2049}):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                execute(**inputs)
        audits = json.dumps([r for r in self.store.audits() if r["action"] == "skill.run"])
        self.assertNotIn("Archive", audits)

    def test_search_uses_local_bilingual_evidence_without_matching_surface_tokens(self):
        state = self.release(self.draft(lookup()))
        for project, title, text, allowed in (
            ("atlas", "נהלים פנימיים", "יש להשלים את גיבוי הנתונים מדי לילה.", True),
            ("atlas", "Private note", "A backup is planned.", False),
            ("other", "Other team", "A backup is scheduled.", True),
        ):
            Knowledge(self.store).create(project, category="decision", trust="user_recorded", title=title,
                content=text, evidence_key=title, model_context=allowed, actor="user")
        receipt = self.registry.run("atlas", "project", "brief", 1, {"query": "backup"},
                                    allowed_capabilities=state["capabilities"])
        self.assertEqual([x["title"] for x in receipt["steps"][0]["result"]["items"]], ["נהלים פנימיים"])

    def test_concurrent_drafts_conflict_without_partial_inserts(self):
        first = self.draft()
        barrier = threading.Barrier(2)
        def save(description):
            with closing(Store(self.path)) as other:
                barrier.wait(timeout=5)
                try:
                    SkillRegistry(other).draft("atlas", "project", "brief", {**brief(), "description": description},
                                               expected_generation=first["generation"])
                    return "committed"
                except SkillConflict:
                    return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(save, ("one", "two")), ("committed", "conflict"))
        self.assertEqual(len(self.registry.get("atlas", "project", "brief")["history"]), 2)

    def test_derived_draft_requires_project_local_verified_receipt_and_exact_live_source(self):
        from backend.skill_service import SkillService

        base = self.release(self.draft())
        source_run = SkillService(self.store).execute("atlas", "project", "brief", 1, {}, actor="worker")
        origin = {key: source_run[key] for key in ("project", "scope", "slug", "version", "digest", "receipt_id")}
        def derive(scope, definition, **fields):
            return self.registry.draft("atlas", scope, "derived", definition, origin={**origin, **fields},
                                       expected_generation=0)
        with self.assertRaises(SkillConflict):
            derive("global", brief())
        with self.assertRaises(SkillConflict):
            derive("project", {**brief(), "title": "Altered"})
        with self.assertRaises(SkillConflict):
            derive("project", brief(), receipt_id="absent")
        derived = derive("project", brief())
        self.assertEqual((derived["origin"], derived["active_version"], derived["tested"]), (origin, None, False))
        self.change(base, "disable")
        with self.assertRaises(SkillConflict):
            self.registry.draft("atlas", "project", "stale", brief(), expected_generation=0, origin=origin)

    def test_resource_limits_and_defensive_copies(self):
        definition = lookup()
        detached = validate_definition(definition)
        detached["description"] = "a change"
        self.assertNotEqual(detached, definition)
        self.assertEqual(validate_inputs(definition, {"query":"evidence"}), {"query":"evidence","hits":2,"detail":False})
        from tools.skill_contract import ACTIONS

        copy_catalog = catalog()
        copy_catalog["actions"][0]["outputs"].clear()
        self.assertTrue(ACTIONS["project.summary"][3])
        released = self.release(self.draft())
        with patch.object(skills.time, "monotonic", side_effect=[0, 4]), self.assertRaises(ValueError):
            self.registry.run("atlas", "project", "brief", 1, {}, allowed_capabilities=released["capabilities"])
