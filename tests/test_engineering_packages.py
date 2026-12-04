import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.strategy_routing import broker_strategy, continues_project_work
from tools.engineering_skills import PackageError, skill_catalog, skill_instructions, skill_pin, skill_reference


class EngineeringPackagesTests(unittest.TestCase):
    def test_catalog_contains_metadata_only_and_exact_revisions(self):
        catalog = skill_catalog()
        self.assertEqual(len(catalog), 13)
        for row in catalog:
            self.assertEqual(set(row), {"slug", "description", "version", "digest"})
            self.assertTrue(skill_instructions(skill_pin(row["slug"])))
        pin = skill_pin("performance-engineering")
        self.assertIn("elapsed time", skill_reference(pin, "project-insights.md"))
        with self.assertRaises(PackageError):
            skill_reference(pin, "../SKILL.md")
        with patch.dict(os.environ, RELAY_DISABLED_ENGINEERING_SKILLS=pin["slug"]):
            self.assertRaises(PackageError, skill_instructions, pin)
            self.assertNotIn(pin["slug"], {r["slug"] for r in skill_catalog()})

    def test_package_and_reference_substitution_denied(self):
        with TemporaryDirectory() as temp, patch("tools.engineering_skills.ROOT", Path(temp)):
            root = Path(temp)
            directory = root / "example"
            directory.mkdir()
            doc = directory / "SKILL.md"
            doc.write_text("# example\nVersion: 1\nDescription: summary\n\nInstructions.")
            refs = directory / "references"
            refs.mkdir()
            ref = refs / "sample.md"
            ref.write_text("revision A")
            pin = skill_pin("example")
            ref.write_text("revision B")
            self.assertRaises(PackageError, skill_instructions, pin)
            ref.unlink()
            ref.symlink_to(doc)
            self.assertRaises(PackageError, skill_pin, "example")
            ref.unlink()
            doc.write_text("truncated")
            self.assertEqual(skill_catalog(), [])
            self.assertRaises(PackageError, skill_pin, "../example")

    def test_automatic_writes_abstain_on_negation_and_quotes(self):
        for text in ("תקן את התקלה בקוד הפרויקט אבל רק תסביר, אל תשנה קוד",
                     'Fix "update in this repo"', "Add a field\nread-only review",
                     "Create a website with this text: ‘edit it’"):
            self.assertIsNone(broker_strategy(text))
            self.assertFalse(continues_project_work(text))
