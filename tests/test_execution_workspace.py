from pathlib import Path
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from execution.protocol import ExecutionError
from execution.workspace import MAX_FILE_BYTES, ProjectWorkspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="relay-source-tests-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = ProjectWorkspace(self.root / "one")

    def write(self, path, text, expected=None, **more):
        return self.workspace.invoke("files.write", {
            "path": path, "content": text, "expected_sha256": expected, **more,
        })

    def test_digest_bound_edit_exact_patch_and_diff(self):
        first = self.write("src/app.py", "print('first')\nprint('last')\n")
        with self.assertRaises(FileExistsError):
            self.write("src/app.py", "Overwrite")
        result = self.workspace.invoke("files.read", {"path": "src/app.py", "start": 2, "limit": 1})
        self.assertEqual((result["content"], result["sha256"]), ("print('last')\n", first["sha256"]))
        diff = self.workspace.invoke("files.diff", {"path": "src/app.py", "content": "new", "expected_sha256": first["sha256"]})
        self.assertIn("+new", diff["diff"])
        self.assertEqual(self.workspace.snapshot()["src/app.py"], b"print('first')\nprint('last')\n")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.workspace.invoke("files.patch", {"path": "src/app.py", "find": "print", "replace": "emit",
                                                 "expected_sha256": first["sha256"]})
        patched = self.workspace.invoke("files.patch", {"path": "src/app.py", "find": "first", "replace": "new",
                                                       "expected_sha256": first["sha256"]})
        self.assertNotEqual(first["sha256"], patched["sha256"])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.write("src/app.py", "Stale edit", first["sha256"])
        self.assertEqual(self.workspace.snapshot()["src/app.py"], b"print('new')\nprint('last')\n")
        self.assertEqual(ProjectWorkspace(self.root / "two").snapshot(), {})

    def test_refuses_escaping_paths_metadata_and_links(self):
        secret = self.root / "sibling-secret"
        secret.write_text("confined")
        (self.workspace.tree / "linked.txt").symlink_to(secret)
        (self.workspace.tree / "linked-dir").symlink_to(self.root, target_is_directory=True)
        os.link(secret, self.workspace.tree / "hard-linked.txt")
        (self.workspace.tree / ".env").write_text("private")
        self.write("App.py", "pass")
        self.write(".github/workflows/ci.yml", "name: Local checks")
        self.assertEqual(set(self.workspace.snapshot()), {"App.py", ".github/workflows/ci.yml"})
        for path in ("../sibling-secret", "/usr/local", "src//x", ".git/config", ".env", "node_modules/pkg/file", "app.pem",
                     "linked.txt", "linked-dir/sibling-secret", "hard-linked.txt", "app.py", "x:secret"):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError, ExecutionError)):
                self.workspace.invoke("files.read", {"path": path})
        for path in ("linked.txt", "linked-dir/new.txt", "hard-linked.txt", "app.py"):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                self.write(path, "Would escape or overwrite")
        self.assertEqual(secret.read_text(), "confined")

    def test_patch_and_directory_quota_fail_without_partial_writes(self):
        first = self.write("base.txt", "x" * MAX_FILE_BYTES)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.workspace.invoke("files.patch", {"path": "base.txt", "find": "x", "replace": "x" * 2,
                                                 "expected_sha256": first["sha256"]})
        with self.assertRaisesRegex(ValueError, "byte limit"):
            self.workspace.invoke("files.patch", {"path": "base.txt", "find": "x" * (MAX_FILE_BYTES - 1),
                                                 "replace": "x" * MAX_FILE_BYTES, "expected_sha256": first["sha256"]})
        with patch("execution.workspace.MAX_TREE_ENTRIES", 4), self.assertRaisesRegex(ValueError, "size limit"):
            self.write("deep/needs/parents/new.txt", "new")
        self.assertFalse((self.workspace.tree / "deep").exists())
        self.assertEqual(len(self.workspace.snapshot()["base.txt"]), MAX_FILE_BYTES)

    def test_symbol_text_and_manifest_queries_are_bounded_and_do_not_execute_source(self):
        self.write("core.py", "def configure():\n    raise RuntimeError('never execute')\n")
        self.write("ui.ts", "export const configureUi = 1;\n")
        self.write("package.json", '{"dependencies":{"vue":"^3"}}')
        self.write("pyproject.toml", '[project]\ndependencies = ["fastapi==0.165.0"]\n')
        self.write("requirements-dev.txt", "ruff==0.17.0\n--find-links http://example.invalid\n")
        symbols = self.workspace.invoke("code.search", {"query": "CONFIGURE", "kind": "symbol"})["matches"]
        self.assertEqual([(row["symbol"], row["approximate"]) for row in symbols],
                         [("configure", False), ("configureUi", True)])
        literal = self.workspace.invoke("code.search", {"query": "never execute"})["matches"]
        self.assertEqual((literal[0]["path"], literal[0]["line"]), ("core.py", 2))
        result = self.workspace.invoke("code.dependencies", {})["manifests"]
        self.assertEqual([row["dependencies"][0]["name"] for row in result], ["vue", "fastapi", "ruff"])
        self.assertEqual(len(result[-1]["dependencies"]), 1)

    def test_pyproject_extra_named_dependencies_preserves_required_entries(self):
        self.write("pyproject.toml", '[project]\nname = "sample"\ndependencies = ["httpx>=0.28"]\n'
                   '[project.optional-dependencies]\ndependencies = ["rich"]\ntest = ["pytest"]\n')
        manifest, = self.workspace.invoke("code.dependencies", {})["manifests"]
        self.assertEqual([(item["name"], item["group"]) for item in manifest["dependencies"]],
                         [("httpx", "dependencies"), ("rich", "optional:dependencies"), ("pytest", "test")])

    def test_import_validates_every_file_before_publishing_to_a_fresh_tree(self):
        for paths in ({"index.html": "safe", "../sibling": "outside"},
                      {"Path/readme.md": "upper", "path/setup.py": "lower"},
                      {"readme.md": "file", "readme.md/test.py": "bad dir"},
                      {".git/config": "invalid", "app.js": "valid"}):
            with self.subTest(paths=paths), self.assertRaises(ExecutionError):
                self.workspace.invoke("files.import", {"files": paths})
            self.assertEqual(self.workspace.snapshot(), {})
        source = {"src/app.py": "def render():\n    return 5\n", ".gitignore": "build/\n"}
        result = self.workspace.invoke("files.import", {"files": source})
        self.assertEqual(result, {"files": 2, "bytes": sum(len(text) for text in source.values())})
        with self.assertRaises(FileExistsError):
            self.workspace.invoke("files.import", {"files": {"src/app.py": "overwrite"}})
        self.assertEqual(self.workspace.snapshot(), {path: text.encode() for path, text in source.items()})

    @unittest.skipUnless(shutil.which("git"), "requires local Git")
    def test_real_git_keeps_dirty_main_and_secondary_worktree_independent(self):
        self.assertIn("main", self.workspace.invoke("git.status", {})["stdout"])
        root = self.write("index.html", "first\n")
        self.assertEqual(len(self.workspace.invoke("git.commit", {"message": "Starting point"})["commit"]), 40)
        self.workspace.invoke("git.branch", {"name": "draft"})
        self.write("index.html", "uncommitted main\n", root["sha256"])
        self.workspace.invoke("git.worktree", {"name": "draft"})
        self.assertEqual(self.workspace.snapshot(worktree="draft")["index.html"], b"first\n")
        self.write("index.html", "isolated edit\n", root["sha256"], worktree="draft")
        self.assertIn("+isolated edit", self.workspace.invoke("git.diff", {"worktree": "draft"})["stdout"])
        self.assertIn("+uncommitted main", self.workspace.invoke("git.diff", {})["stdout"])
        self.assertEqual(self.workspace.invoke("git.commit", {"message": "Draft result", "worktree": "draft"})["files"], ["index.html"])
        self.assertEqual(self.workspace.snapshot()["index.html"], b"uncommitted main\n")
        self.assertNotIn(".git", self.workspace.snapshot(worktree="draft"))
        with self.assertRaises(ValueError):
            self.workspace.invoke("git.worktree", {"name": "../escape"})

    @unittest.skipUnless(shutil.which("git"), "requires local Git")
    def test_git_rejects_unmanaged_configuration_and_disables_hooks_and_host_environment(self):
        self.workspace.invoke("git.status", {})
        marker = self.root / "should-not-run"
        config = self.root / "host.gitconfig"
        user_hook = self.workspace.git.directory / "hooks" / "pre-commit"
        user_hook.parent.mkdir(exist_ok=True)
        user_hook.write_text(f'#!/bin/sh\nprintf ran > "{marker}"\n')
        user_hook.chmod(0o700)
        config.write_text('[user]\n    name = Untrusted\n    email = untrusted@example.invalid\n')
        self.write("app.py", "pass\n")
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config), "GIT_DIR": str(self.root)}):
            self.assertEqual(self.workspace.invoke("git.commit", {"message": "Hooks are disabled"})["files"], ["app.py"])
        self.assertFalse(marker.exists())
        with (self.workspace.git.directory / "config").open("a") as handle:
            handle.write("[include]\n    path = ../host.gitconfig\n")
        with self.assertRaisesRegex(PermissionError, "Custom repository"):
            self.workspace.invoke("git.status", {})
