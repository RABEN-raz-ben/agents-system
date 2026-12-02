"""ASGI with Mock inference → stopped Relay archive → the installed CLI interface."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from ops.run_inspector.demo import generate_demo, OTHER_MARKER, PROMPT_MARKER


ROOT = Path(__file__).resolve().parents[3]


class RelayArchiveIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.root = Path(scratch.name)
        cls.proof = generate_demo(cls.root / "example")

    def cli(self, command, *args):
        # Deliberately start the reader without application role keys, DATA_DIR,
        # model settings, or user configuration inherited from the producer.
        return subprocess.run(
            [sys.executable, "-B", "-m", "ops.run_inspector", command,
             "--archive", self.proof["archive"], "--project", self.proof["project"], *map(str, args)],
            cwd=ROOT, env={"PATH": os.defpath, "HOME": str(self.root), "TMPDIR": str(self.root),
                           "LC_ALL": "C.UTF-8"},
            text=True, capture_output=True, timeout=15, check=False,
        )

    def test_cli_index_and_wrong_project(self):
        result = self.cli("runs")
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        runs = document["runs"] if isinstance(document, dict) else document
        self.assertEqual([r["id"] for r in runs], [self.proof["run_id"]])
        self.assertNotIn(self.proof["other_run_id"], result.stdout)
        out = self.root / "wrong-run"
        result = self.cli("inspect", "--run", self.proof["other_run_id"], "--out", out)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())

    def test_demo_refuses_existing_destinations_and_linked_parents(self):
        with self.assertRaises(FileExistsError):
            generate_demo(self.root / "example")
        link = self.root / "linked-example"
        link.symlink_to(self.root / "example", target_is_directory=True)
        with self.assertRaises(OSError):
            generate_demo(link / "nested")
        self.assertFalse((self.root / "example" / "nested").exists())

    def test_report_matches_independently_observed_api_fields_in_both_languages(self):
        source = self.proof
        self.assertEqual(source["status"], "completed")
        self.assertEqual(source["verification_status"], "simulated")
        self.assertIn("answer_delta", source["event_kinds"])
        self.assertIn("model.call", source["event_kinds"])
        for lang, direction in (("he", "rtl"), ("en", "ltr")):
            with self.subTest(lang=lang):
                out = self.root / lang
                result = self.cli("inspect", "--run", source["run_id"], "--out", out, "--lang", lang)
                self.assertEqual(result.returncode, 0, result.stderr)
                raw = (out / "report.json").read_text(encoding="utf-8")
                html = (out / "report.html").read_text(encoding="utf-8")
                report = json.loads(raw)
                self.assertEqual(report["version"], 1)
                self.assertIs(report["snapshot"], True)
                self.assertEqual(report["provenance"]["project"], source["project"])
                self.assertEqual(report["provenance"]["run_id"], source["run_id"])
                self.assertEqual(report["provenance"]["conversation"], source["conversation_id"])
                self.assertEqual(report["status"], source["status"])
                self.assertEqual(report["verification"]["status"], source["verification_status"])
                self.assertIsNone(report["provenance"]["run_code_sha"])
                self.assertIsNone(report["provenance"]["captured_at"])
                self.assertEqual([e["id"] for e in report["timeline"]], source["event_ids"])
                self.assertEqual([e["kind"] for e in report["timeline"]], source["event_kinds"])
                for metric in ("calls", "input_tokens", "output_tokens", "total_tokens", "cost_usd"):
                    self.assertEqual(report["metrics"][metric]["value"], source["usage"][metric], metric)
                self.assertIn(f'<html lang="{lang}" dir="{direction}">', html)
                self.assertIn('<bdi dir="ltr">', html)
                self.assertIn("צילום מצב" if lang == "he" else "Snapshot", html)
                self.assertIn(f'id="e-{source["event_ids"][-1]}"', html)
                for sensitive in (PROMPT_MARKER, OTHER_MARKER, source["other_project"], source["other_run_id"]):
                    self.assertNotIn(sensitive, raw)
                    self.assertNotIn(sensitive, html)
