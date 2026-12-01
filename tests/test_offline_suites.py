from contextlib import redirect_stderr
from io import StringIO
import os
import unittest
from unittest.mock import patch

from scripts.test_offline import main, partition


class OfflineSuiteTests(unittest.TestCase):
    @staticmethod
    def cases(*names):
        class Case(unittest.TestCase):
            def __init__(self, name):
                super().__init__()
                self.name = name

            def id(self):
                return "tests." + self.name

        return unittest.TestSuite(Case(name) for name in names)

    def test_specific_class_and_method_override_module_without_duplicate_execution(self):
        suite = self.cases("test_api.Logic.test_a", "test_api.API.test_b", "test_api.API.test_oci")
        lanes = partition(suite, {
            "unit": {"test_api.Logic"}, "integration": {"test_api"},
            "container": {"test_api.API.test_oci"},
        })
        self.assertEqual({lane: [case.id() for case in cases] for lane, cases in lanes.items()}, {
            "unit": ["tests.test_api.Logic.test_a"],
            "integration": ["tests.test_api.API.test_b"],
            "container": ["tests.test_api.API.test_oci"],
        })

    def test_unclassified_stale_duplicate_and_empty_lanes_stop_collection(self):
        name = "test_one.Group.test_case"
        for names, selectors, reason in (
            ([name], {"unit": {"test_other"}}, "Unclassified"),
            ([name], {"unit": {"test_one", "test_removed"}}, "matched no tests"),
            ([name, name], {"unit": {"test_one"}}, "Duplicate discovered"),
            ([name], {"unit": {"test_one"}, "integration": {"test_one"}}, "Duplicate lane"),
            ([name], {"unit": {"test_one"}, "integration": set()}, "empty test lane"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                partition(self.cases(*names), selectors)

    def test_offline_all_excludes_oci_and_rejects_unexpected_skips(self):
        called = []

        def skip():
            raise unittest.SkipTest("missing dependency")

        lanes = {
            "unit": unittest.TestSuite([unittest.FunctionTestCase(lambda: called.append("unit"))]),
            "integration": unittest.TestSuite([unittest.FunctionTestCase(skip)]),
            "container": unittest.TestSuite([unittest.FunctionTestCase(lambda: called.append("oci"))]),
        }
        with patch("scripts.test_offline.discover_lanes", return_value=lanes), redirect_stderr(StringIO()):
            self.assertEqual(main(["all"]), 1)
        self.assertEqual(called, ["unit"])

    def test_container_rejects_missing_or_mutable_image_before_discovery(self):
        for tag in ("", "relay:latest"):
            with self.subTest(tag=tag), patch.dict(os.environ, {
                "RELAY_LAB_TEST_IMAGE": "sha256:" + "f" * 64, "RELAY_TEST_PARSER_IMAGE": tag,
            }), patch("scripts.test_offline.discover_lanes") as discover, redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as failure:
                    main(["container"])
                self.assertEqual(failure.exception.code, 2)
                discover.assert_not_called()
