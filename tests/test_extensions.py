import json
from pathlib import Path
import tempfile
import unittest

from agents import AgentRegistry
from backend.extensions import extension_catalog
from memory.store import Store
from tools.registry import ToolRegistry


class ExtensionTests(unittest.TestCase):
    def test_agent_profile_manifest_versions(self):
        profile = {"id": "reviewer", "label": "Reviewer", "role": "Review text", "tools": ["memory.search"]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agents.json"
            for manifest in ([profile], {"version": 1, "agents": [profile]}):
                path.write_text(json.dumps(manifest))
                self.assertEqual(AgentRegistry.load(path)["reviewer"].tools, ("memory.search",))
            for version in (0, 2, True, "1"):
                path.write_text(json.dumps({"version": version, "agents": [profile]}))
                with self.subTest(version=version), self.assertRaisesRegex(ValueError, "manifest"):
                    AgentRegistry.load(path)
            profile["tools"] = ["files.create"]
            path.write_text(json.dumps({"version": 1, "agents": [profile]}))
            with self.assertRaisesRegex(ValueError, "search permission"):
                AgentRegistry.load(path)

    def test_catalog_only_exposes_reviewed_model_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(":memory:")
            self.addCleanup(store.close)
            manifest = extension_catalog(ToolRegistry(store, directory))
        self.assertEqual(manifest["version"], 1)
        self.assertEqual([tool["name"] for tool in manifest["tools"] if tool["model_callable"]], ["memory.search"])
        self.assertNotIn("key", json.dumps(manifest))
