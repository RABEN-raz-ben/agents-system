"""Generic descriptors exercise the trusted schema interpreter and SQLite boundaries."""

from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution import app_schema
from execution.app_schema import AppError, AppStore, migrate, revision, run_spec_tests, validate_spec


def descriptor():
    return {
        "title": "Collections", "locale": "en", "resource": "items", "singular": "Item", "plural": "Items",
        "fields": [
            {"key": "name", "label": "Name", "type": "text", "required": True},
            {"key": "state", "label": "State", "type": "choice", "options": ["open", "closed"], "required": False},
            {"key": "quantity", "label": "Quantity", "type": "integer", "required": True, "default": 0},
            {"key": "contact", "label": "Address", "type": "email", "required": False},
        ],
        "search": ["name", "contact"], "filters": ["state", "quantity"], "dashboard_group": "state",
        "tests": [
            {"name": "Minimal item", "record": {"name": "Shelf"}, "valid": True},
            {"name": "Empty item", "record": {}, "valid": False},
        ],
    }


class AppSchemaTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.spec = descriptor()
        self.base = migrate(self.connection, self.spec, None)
        self.store = AppStore(self.connection)

    def assert_code(self, code, operation, *args, **kwargs):
        with self.assertRaises(AppError) as error:
            operation(*args, **kwargs)
        self.assertEqual(error.exception.code, code)

    def test_revision_canonicalizes_key_order_preserves_text_and_copies_nested_inputs(self):
        original = descriptor()
        original.update(locale="he", title="אוסף פרטי")
        self.assertEqual(revision(original), revision(dict(reversed(list(original.items())))))
        normalized = validate_spec(original)
        original["fields"][1]["options"].pop()
        original["tests"][0]["record"]["name"] = "changed"
        self.assertEqual(normalized["fields"][1]["options"], ["open", "closed"])
        self.assertNotEqual(revision(original), revision(normalized))
        self.assertEqual(normalized["tests"][0]["record"]["name"], "Shelf")

    def test_invalid_descriptors_cannot_select_sql_or_publish_unbounded_or_ambiguous_fields(self):
        changes = [
            {"sql": "data only"}, {"resource": "bad-table"}, {"resource": "id"}, {"locale": "xx"},
            {"dashboard_group": "name"}, {"filters": ["missing"]}, {"search": ["quantity"]},
            {"search": ["name", "name"]}, {"tests": []}, {"title": "x" * 101},
        ]
        bad_fields = [
            {**self.spec["fields"][0], "key": key} for key in ("id", "where=''", "state")
        ] + [
            {**self.spec["fields"][0], "required": "yes"},
            {**self.spec["fields"][0], "options": []},
            {**self.spec["fields"][2], "default": True},
            {**self.spec["fields"][1], "options": ["x", "x"]},
            {**self.spec["fields"][1], "default": "missing"},
        ]
        for field in bad_fields:
            changes.append({"fields": [field, *self.spec["fields"][1:]]})
        changes.extend(({"tests": self.spec["tests"][:1] * 2}, {"fields": self.spec["fields"] * 5}))
        for change in changes:
            with self.subTest(change=change):
                self.assert_code("invalid_spec", validate_spec, self.spec | change)

    def test_crud_defaults_validation_literal_search_filters_pagination_and_dashboard(self):
        self.assertEqual(self.store.list(), {"items": [], "total": 0})
        self.assertEqual(self.store.dashboard(), {"total": 0, "groups": [
            {"value": "open", "count": 0}, {"value": "closed", "count": 0}, {"value": None, "count": 0}]})
        first = self.store.create({"name": "Bench 100%_A"})
        self.assertEqual(first, {"id": 1, "name": "Bench 100%_A", "quantity": 0, "state": None, "contact": None})
        second = self.store.create({"name": "מדף", "quantity": 2, "state": "open", "contact": "a@example.com"})
        self.assertEqual(self.store.list(search="100%_a")["items"], [first])
        self.assertEqual(self.store.list(search="מדף", filters={"quantity": "2"})["items"], [second])
        self.assertEqual(self.store.list(filters={"state": None})["items"], [first])
        self.assertEqual(self.store.list(limit=1, offset=1), {"items": [first], "total": 2})
        self.assertEqual(self.store.dashboard()["groups"], [
            {"value": "open", "count": 1}, {"value": "closed", "count": 0}, {"value": None, "count": 1}])
        changed = self.store.update(first["id"], {"name": "A 'quoted' value", "state": "closed"})
        self.assertEqual(self.store.get(first["id"]), changed)
        self.assertEqual(self.store.list(search="'quoted'")["items"], [changed])
        self.assertEqual(self.store.delete(second["id"]), second)
        self.assert_code("not_found", self.store.get, second["id"])
        self.assertEqual(self.store.dashboard()["total"], 1)

    def test_coercions_unknown_inputs_and_quotas_do_not_change_records(self):
        for invalid in (
            {}, {"id": 1, "name": "A"}, {"name": None}, {"name": ""}, {"name": "A", "state": "missing"},
            {"name": "A", "quantity": True}, {"name": "A", "quantity": "10"}, {"name": "A", "quantity": 1.0},
            {"name": "A", "quantity": 2**53}, {"name": "A", "contact": "two@@domain.com"},
            {"name": "A", "contact": ""}, {"name": "\ud800"}, {"name": "א" * 1025}, {"name": "A", "other": 1},
        ):
            with self.subTest(invalid=invalid):
                self.assert_code("invalid_record", self.store.create, invalid)
        row = self.store.create({"name": "Keep", "quantity": -5})
        self.assert_code("invalid_record", self.store.update, row["id"], {"id": 7})
        self.assert_code("invalid_record", self.store.update, row["id"], {})
        self.assert_code("invalid_record", self.store.list, filters={"name": "Keep"})
        self.assert_code("invalid_record", self.store.list, filters={"quantity": "3.0"})
        self.assert_code("invalid_record", self.store.list, limit=True)
        self.assert_code("invalid_record", self.store.list, offset=-1)
        self.assert_code("invalid_record", self.store.get, False)
        with patch.object(app_schema, "MAX_RECORDS", 1):
            self.assert_code("limit", self.store.create, {"name": "Over quota"})
        self.assertEqual(self.store.list()["items"], [row])

    def test_atomic_addition_backfills_default_and_preserves_deleted_highwater_and_prior_tests(self):
        first = self.store.create({"name": "Existing"})
        last = self.store.create({"name": "Removed"})
        self.store.delete(last["id"])
        later = deepcopy(self.spec)
        later["fields"][1]["options"].append("paused")
        later["fields"].insert(0, {"key": "score", "type": "integer", "label": "Score", "required": True, "default": 7})
        later["tests"].append({"name": "Wrong score type", "record": {"name": "A", "score": "7"}, "valid": False})
        target = migrate(self.connection, later, self.base)
        self.assertEqual(target, revision(later))
        self.assertEqual(self.store.get(first["id"]), first | {"score": 7})
        self.assertEqual(self.store.create({"name": "New", "state": "paused"})["id"], last["id"] + 1)
        self.assertEqual(migrate(self.connection, later, target), target)
        self.assert_code("conflict", migrate, self.connection, later, self.base)
        self.assertEqual(run_spec_tests(later)["passed"], 3)

    def test_incompatible_or_failed_migration_preserves_original_data_and_revision(self):
        record = self.store.create({"name": "Existing", "state": "open"})
        dropped = deepcopy(self.spec)
        dropped["fields"].pop()
        dropped["search"].remove("contact")
        narrowed = deepcopy(self.spec)
        narrowed["fields"][1]["options"].remove("closed")
        changed = deepcopy(self.spec)
        changed["fields"][2]["default"] = 4
        altered_test = deepcopy(self.spec)
        altered_test["tests"][0]["record"]["name"] = "Changed"
        new_required = deepcopy(self.spec)
        new_required["fields"].append({"key": "ref", "label": "Reference", "type": "text", "required": True})
        regrouped = deepcopy(self.spec)
        regrouped["fields"].append({"key": "area", "label": "Area", "type": "choice", "options": ["one"], "required": False})
        regrouped["dashboard_group"] = "area"
        for bad in (dropped, narrowed, changed, altered_test, new_required, regrouped,
                    self.spec | {"resource": "alternative"}, self.spec | {"search": []}, self.spec | {"filters": []}):
            self.assert_code("conflict", migrate, self.connection, bad, self.base)
            self.assertEqual(self.store.spec(), self.spec)
            self.assertEqual(self.store.list()["items"], [record])
        # An existing record plus a valid new default can exceed the aggregate row ceiling.
        wide = deepcopy(self.spec)
        for i in range(4):
            wide["fields"].append({"key": f"wide{i}", "label": "Text", "type": "text", "required": False,
                                   "default": "x" * 1800})
        self.store.update(record["id"], {"name": "x" * 2000})
        self.assert_code("conflict", migrate, self.connection, wide, self.base)
        self.assertEqual(self.store.spec(), self.spec)
        self.assertFalse(self.connection.execute("SELECT 1 FROM sqlite_schema WHERE name='app_records_next'").fetchone())

    def test_separate_connections_observe_one_schema_and_missing_metadata_safe(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.sqlite"
            with closing(sqlite3.connect(path, isolation_level=None)) as a, closing(sqlite3.connect(path)) as b:
                self.assert_code("not_installed", AppStore(a).spec)
                self.assertEqual(migrate(a, self.spec, None), self.base)
                original = AppStore(b).create({"name": "Continue"})
                v2 = self.spec | {"title": "Revision two"}
                b.execute("PRAGMA busy_timeout=0")
                a.execute("BEGIN IMMEDIATE")
                self.assert_code("conflict", migrate, b, v2, self.base)
                a.rollback()
                self.assertEqual(migrate(a, v2, self.base), revision(v2))
                self.assert_code("conflict", migrate, b, self.spec | {"title": "Conflicting"}, self.base)
                self.assertEqual(AppStore(b).get(original["id"]), original)
                self.assertEqual(AppStore(b).spec(), v2)
            with closing(sqlite3.connect(":memory:")) as unrelated:
                unrelated.execute("CREATE TABLE unrelated (value INTEGER)")
                self.assert_code("conflict", migrate, unrelated, self.spec, None)
                self.assertEqual(unrelated.execute("SELECT count(*) FROM unrelated").fetchone(), (0,))

    def test_generated_checks_run_in_disposable_sqlite_and_expose_failed_expectations(self):
        before = self.store.create({"name": "Existing"})
        spec = deepcopy(self.spec)
        spec["tests"][1]["record"] = {"name": "Actually valid"}
        self.assertEqual(run_spec_tests(spec), {"total": 2, "passed": 1, "failed": 1,
                         "cases": [{"name": "Minimal item", "passed": True}, {"name": "Empty item", "passed": False}]})
        self.assertEqual(self.store.list()["items"], [before])
        self.assertEqual(self.store.spec(), self.spec)
