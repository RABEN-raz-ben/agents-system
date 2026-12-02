"""Operator metadata, strict JSON, and all-or-nothing report publication."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ops.run_inspector.__main__ import inside_relay_state, publish, sha, timestamp
from ops.run_inspector.common import InspectorError, open_directory, parse_json


class CLITests(unittest.TestCase):
    def test_explicit_provenance(self):
        self.assertEqual(timestamp("2026-12-02T16:30:00+02:00"), "2026-12-02T14:30:00+00:00")
        with self.assertRaises(argparse.ArgumentTypeError):
            timestamp("2026-12-02")
        self.assertEqual(sha("A" * 40), "a" * 40)
        with self.assertRaises(argparse.ArgumentTypeError):
            sha("abc123")

    def test_reject_ambiguous_json_before_interpretation(self):
        self.assertEqual(parse_json('{"str":"[[[","n":4.5}'), {"str": "[[[", "n": 4.5})
        for raw in (b"\xff", '{"a":1,"a":2}', '[NaN]', '[1e999]', "[" * 25 + "]" * 25):
            with self.subTest(raw=raw), self.assertRaises(InspectorError):
                parse_json(raw)
        self.assertEqual(parse_json("[" * 24 + "]" * 24)[0][0][0], parse_json("[" * 21 + "]" * 21))

    def test_output_ancestry_and_concurrent_no_replace(self):
        with TemporaryDirectory() as root:
            archive = Path(root, "input")
            child = archive / "workspace"
            child.mkdir(parents=True)
            with open_directory("//" + str(child).lstrip("/")) as parent:
                self.assertTrue(inside_relay_state(parent, archive))
            other_state = Path(root, "disposable-state")
            other_state.mkdir()
            (other_state / "workbench.sqlite3").touch()
            with open_directory(other_state) as parent:
                self.assertTrue(inside_relay_state(parent, archive))
            with open_directory(root) as parent:
                self.assertFalse(inside_relay_state(parent, archive))

                def write(payload):
                    try:
                        publish(parent, "reports", payload, payload)
                        return True
                    except InspectorError:
                        return False

                with ThreadPoolExecutor(max_workers=2) as pool:
                    self.assertEqual(sum(pool.map(write, (b"first", b"second"))), 1)
            report = Path(root, "reports")
            self.assertEqual((report / "report.json").read_bytes(), (report / "report.html").read_bytes())
            self.assertEqual(sorted(os.listdir(root)), ["disposable-state", "input", "reports"])
