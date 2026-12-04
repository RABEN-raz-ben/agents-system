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

    def test_delivery_review_commits_only_pinned_paths_preserving_parallel_work(self):
        self.write("baseline.txt", "initial")
        self.workspace.invoke("git.commit", {"message": "Baseline"})
        self.write("other.txt", "parallel")
        self.write("feature.py", "print(42)\n")
        result = self.workspace.invoke("git.prepare", {"paths": ["feature.py"]})
        self.assertEqual(result["review"]["branch"], "main")
        self.assertEqual(result["review"]["skill"]["slug"], "git-delivery")
        self.assertIn("+print(42)", result["changes"][0]["diff"])
        args = {"message": "Add feature", "review": result["review"]}
        self.workspace.git._run(("add", "--", "other.txt"))
        digest = result["review"]["digests"]["feature.py"]
        self.write("feature.py", "print(43)\n", digest)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.workspace.invoke("git.commit", args)
        args["review"] = self.workspace.invoke("git.prepare", {"paths": ["feature.py"]})["review"]
        receipt = self.workspace.invoke("git.commit", args)
        self.assertEqual(receipt["files"], ["feature.py"])
        self.assertEqual(self.workspace.git._run(("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))["stdout"], "feature.py\n")
        self.assertEqual(self.workspace.git._run(("diff", "--cached", "--name-only"))["stdout"], "other.txt\n")

    def test_git_delivery_rejects_secret_and_unreviewable_paths(self):
        self.workspace.invoke("git.status", {})
        self.write("keys.txt", "-----BEGIN " + "PRIVATE KEY-----")
        self.write("debug.tmp", "transient")
        for path in ("keys.txt", "debug.tmp", "../foreign"):
            with self.subTest(path=path), self.assertRaises((ValueError, ExecutionError)):
                self.workspace.invoke("git.prepare", {"paths": [path]})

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


@unittest.skipUnless(shutil.which("git"), "requires local Git")
class PinnedCheckoutTests(unittest.TestCase):
    """Real Git objects and host execution of a fixed synthetic suite through a sandbox adapter fixture."""

    def setUp(self):
        import subprocess
        from types import SimpleNamespace
        from execution.broker import Broker

        temp = tempfile.TemporaryDirectory(prefix="relay-pinned-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.origin = self.root / "origin"
        self.origin.mkdir()
        self.catalog = self.root / "catalog"
        mirror = self.catalog / "demo/main.git"
        mirror.parent.mkdir(parents=True)
        self.git = lambda *args: subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@invalid", *args],
            cwd=self.origin, stderr=subprocess.DEVNULL).decode().strip()
        self.git("init", "--quiet", "--initial-branch=main")
        self.files = {"price.py": "def price():\n    return 1\n",
                      "test_price.py": "import unittest\nfrom price import price\n"
                                       "class TestPrice(unittest.TestCase):\n"
                                       "    def test_price(self):\n        self.assertEqual(price(), 2)\n"}
        for name, data in self.files.items():
            (self.origin / name).write_text(data)
        for n in range(300):
            (self.origin / f"module{n}.py").write_text(f"def scale(value):\n    return value * {n}\n")
            (self.origin / f"asset-{n:03d}.txt").write_text("padding " * 2000 + f" asset number {n}")
        self.git("add", "--all")
        self.git("commit", "-qm", "pinned input")
        self.commit = self.git("rev-parse", "HEAD")
        self.git("clone", "--quiet", "--bare", "--no-local", ".", str(mirror))
        self.calls = []

        def command(files, argv, *, batches, development, **kwargs):
            import sys
            self.assertEqual(argv, ("python", "-m", "unittest", "discover"))
            with tempfile.TemporaryDirectory(dir=self.root) as directory:
                job = Path(directory)
                seen = set()
                def stage(batch):
                    self.assertFalse(seen & batch.keys())
                    seen.update(batch)
                    for path, content in batch.items():
                        dest = job / path
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(content)
                stage(files)
                for batch in batches:
                    self.assertLessEqual(sum(map(len, batch.values())), 1024 * 1024)
                    stage(batch)
                self.calls.append((len(seen), seen))
                result = subprocess.run([sys.executable, "-B", *argv[1:]], cwd=job, capture_output=True,
                                        text=True, timeout=15, env={"PATH": os.defpath, "HOME": directory})
            return SimpleNamespace(exit_code=result.returncode, duration_ms=1, stdout=result.stdout,
                                   stderr=result.stderr, artifacts={}, failure_stage=None)

        self.command = command
        self.broker = Broker(self.root / "broker", SimpleNamespace(run_checkout=command), None,
                             repository_catalog=self.catalog)
        self.request = {"source": "main", "commit": self.commit}

    def action(self, operation, args):
        return self.broker.dispatch("demo", operation, args)

    def test_real_commit_bounded_search_full_tree_verification_and_git_export(self):
        pin = self.action("checkout.attach", self.request)
        self.assertEqual(pin["files"], 602)
        self.assertGreater(pin["bytes"], 4 * 1024 * 1024)
        page = self.action("checkout.list", {"commit": self.commit, "limit": 5})
        self.assertEqual((len(page["files"]), page["next_cursor"]), (5, 5))
        found = self.action("checkout.search", {"commit": self.commit, "prefix": "asset-299.txt",
                                                "query": "asset number 299"})
        self.assertEqual((found["scanned"], found["matches"][0]["line"]), (1, 1))
        self.assertEqual(self.action("checkout.read", {"commit": self.commit, "path": "price.py",
                                                      "limit": 3})["content"], "def")
        active = self.action("checkout.materialize", {"commit": self.commit, "paths": list(self.files)})
        self.assertEqual(active["active_files"], 2)
        base = self.action("repository.inspect", {})["base"]
        before = self.action("repository.verify", {"base": base, "editable_paths": ["price.py"], "edits": []})
        self.assertFalse(before["ok"])
        self.assertEqual(before["tests"]["failures"], 1)
        verified = self.action("repository.verify", {"base": base, "editable_paths": ["price.py"],
            "edits": [{"path": "price.py", "search": "return 1", "replacement": "return 2"}]})
        self.assertTrue(verified["ok"])
        self.assertEqual(verified["checkout"]["scope"], "full_tree")
        self.assertEqual(self.calls[0][0], 602)
        proof = verified["adoption"]
        with self.assertRaises(ExecutionError):
            self.action("checkout.export_adopted", {"commit": self.commit, **proof})
        self.action("repository.adopt", proof)
        exported = self.action("checkout.export_adopted", {"commit": self.commit, **proof})
        self.assertEqual(len(exported["files"]), 1)
        expected = self.files["price.py"].replace("return 1", "return 2")
        self.assertEqual(exported["files"][0]["content"], expected)
        (self.origin / "price.py").write_text(expected)
        self.git("add", "price.py")
        self.assertEqual(exported["tree"], self.git("write-tree"))
        self.assertEqual(exported["files"][0]["before_blob"], self.git("rev-parse", "HEAD:price.py"))
        next_base = self.action("repository.inspect", {})["base"]
        feature = self.action("repository.verify", {"base": next_base, "editable_paths": ["price.py"],
            "edits": [{"path": "price.py", "search": "return 2", "replacement": "return 2 + 0"}]})
        followup = feature["adoption"]
        self.action("repository.adopt", followup)
        cumulative = self.action("checkout.export_adopted", {"commit": self.commit, **followup})
        self.assertEqual(cumulative["files"][0]["before_blob"], exported["files"][0]["before_blob"])
        (self.origin / "price.py").write_text(expected.replace("return 2", "return 2 + 0"))
        self.git("add", "price.py")
        self.assertEqual(cumulative["tree"], self.git("write-tree"))
        self.action("repository.rollback", followup)
        self.action("repository.rollback", proof)
        with self.assertRaises(ExecutionError):
            self.action("checkout.export_adopted", {"commit": self.commit, **proof})

    def test_interrupted_full_tree_receipt_blocks_review_and_adoption_until_reverification(self):
        from contextlib import closing
        import json
        import sqlite3
        from execution.protocol import digest

        self.action("checkout.attach", self.request)
        self.action("checkout.materialize", {"commit": self.commit, "paths": list(self.files)})
        base = self.action("repository.inspect", {})["base"]
        change = {"base": base, "editable_paths": ["price.py"], "edits": [
            {"path": "price.py", "search": "return 1", "replacement": "return 2"}]}
        with patch("execution.pinned_checkout.PinnedCheckout.remember_full_check",
                   side_effect=OSError("interrupted receipt write")), self.assertRaises(OSError):
            self.action("repository.verify", change)
        journal = self.broker.root / "projects" / digest(b"demo") / "repository-adoption.sqlite3"
        with closing(sqlite3.connect(journal)) as db:
            candidate_id, base_revision, candidate_revision = db.execute(
                "SELECT id,base,candidate FROM verification").fetchone()
        proof = {"candidate_id": candidate_id, "base_revision": base_revision,
                 "candidate_revision": candidate_revision}

        profile = self.catalog / "demo/main.check.json"
        for registered in (False, True):
            with self.subTest(registered=registered):
                if registered:
                    profile.write_text(json.dumps({"commit": self.commit, "image": "sha256:" + "a" * 64,
                                                   "command": "python-unittest", "expected_tests": 1}))
                for action in ("repository.review", "repository.adopt"):
                    with self.assertRaises(ExecutionError) as stopped:
                        self.action(action, proof)
                    self.assertEqual(stopped.exception.code, "conflict")
        self.assertEqual(self.action("files.read", {"path": "price.py"})["content"], self.files["price.py"])
        profile.unlink()
        recovered = self.action("repository.verify", change)
        self.assertEqual(recovered["adoption"], proof)
        self.assertEqual(self.action("repository.review", proof)["status"], "verified")
        self.assertEqual(self.action("repository.adopt", proof)["status"], "adopted")

    def test_registered_complete_tree_requires_target_image_and_independent_test_count(self):
        import json
        from types import SimpleNamespace
        tooling = self.origin / "scripts"
        tooling.mkdir()
        (tooling / "probe.py").write_text("class ProjectSpecificType:\n    pass\n")
        self.git("add", "--all")
        self.git("commit", "-qm", "include unrelated framework code")
        self.commit = self.git("rev-parse", "HEAD")
        self.git("push", str(self.catalog / "demo/main.git"), "HEAD:refs/heads/main")
        self.action("checkout.attach", dict(self.request, commit=self.commit))
        self.action("checkout.materialize", {"commit": self.commit, "paths": list(self.files)})
        lookup = self.action("repository.pinned_lookup", {"commit": self.commit, "query": "module299"})
        self.assertEqual(lookup["paths"], ["module299.py"])
        answer = self.action("repository.pinned_lookup", {"commit": self.commit, "path": "module299.py"})
        self.assertIn("return value * 299", answer["content"])
        with self.assertRaises(ExecutionError):
            self.action("repository.pinned_lookup", {"commit": self.commit, "path": "test_price.py"})
        profile = self.catalog / "demo/main.check.json"
        image = "sha256:" + "a" * 64
        spec = {"commit": self.commit, "image": image, "command": "python-unittest", "expected_tests": 2}
        profile.write_text(json.dumps(spec))
        def full(overlay, name, *, batches, executables, tree, cancel):
            self.assertEqual(name, "python-unittest")
            return self.command(overlay, ("python", "-m", "unittest", "discover"), batches=batches, development=False)
        def focused(files, argv, **kwargs):
            return self.command(files, argv, batches=[], development=False)
        self.broker.sandbox = SimpleNamespace(image="sha256:" + "b" * 64, run_registered_checkout=full,
                                              run=focused, run_checkout=self.command)
        with self.assertRaisesRegex(ExecutionError, "image"):
            self.action("checkout.run", {"commit": self.commit})
        self.broker.sandbox.image = image
        baseline = self.action("checkout.run", {"commit": self.commit})
        self.assertFalse(baseline["ok"])
        self.assertEqual(baseline["tests_run"], 1)
        self.assertIn("scripts/probe.py", self.calls[-1][1])
        base = self.action("repository.inspect", {})["base"]
        change = {"base": base, "editable_paths": ["price.py"],
                  "edits": [{"path": "price.py", "search": "return 1", "replacement": "return 2"}]}
        rejected = self.action("repository.verify", change)
        self.assertFalse(rejected["ok"])
        self.assertNotIn("adoption", rejected)
        self.assertEqual(rejected["checkout"]["tests_run"], 1)
        profile.write_text(json.dumps(dict(spec, expected_tests=1)))
        accepted = self.action("repository.verify", change)
        self.assertTrue(accepted["ok"])
        self.assertTrue(accepted["checkout"]["ok"])
        self.assertEqual(accepted["checkout"]["files"], 603)
        self.assertIn("scripts/probe.py", self.calls[-1][1])

    def test_excluded_blobs_consume_index_quota_and_block_complete_verification(self):
        import json
        (self.origin / ".env").write_bytes(b"x" * 2000)
        os.symlink("../outside", self.origin / "linked")
        self.git("add", "-f", ".env", "linked")
        self.git("commit", "-qm", "unreadable entries")
        self.git("push", str(self.catalog / "demo/main.git"), "HEAD:refs/heads/main")
        head = self.git("rev-parse", "HEAD")
        with patch("execution.pinned_checkout.MAX_TREE_BYTES", 1000), self.assertRaisesRegex(ExecutionError, "byte limit"):
            self.action("checkout.attach", {"commit": head, "source": "main"})
        receipt = self.action("checkout.attach", {"commit": head, "source": "main"})
        self.assertEqual(receipt["excluded_entries"], 2)
        for path in (".env", "linked"):
            with self.assertRaises(ExecutionError):
                self.action("checkout.read", {"commit": head, "path": path})
        self.assertEqual(self.action("checkout.list", {"commit": head, "prefix": "linked"})["files"], [])
        image = "sha256:" + "a" * 64
        (self.catalog / "demo/main.check.json").write_text(json.dumps(
            {"commit": head, "image": image, "expected_tests": 1, "command": "python-unittest"}))
        self.broker.sandbox.image = image
        self.broker.sandbox.run_registered_checkout = self.fail
        with self.assertRaisesRegex(ExecutionError, "does not fit"):
            self.action("checkout.run", {"commit": head})

    def test_projects_paths_discovery_and_resource_limits_fail_closed(self):
        from pydantic import ValidationError
        self.assertEqual(self.broker.dispatch("other", "checkout.status", {}), {"available": False, "checkout": None})
        self.assertFalse((self.broker.root / "projects").exists())
        with self.assertRaises(ExecutionError):
            self.broker.dispatch("other", "checkout.status", {"source": "main"})
        with self.assertRaises(ExecutionError):
            self.broker.dispatch("other", "checkout.attach", self.request)
        with self.assertRaises(ValidationError):
            self.action("checkout.attach", dict(self.request, source="../other"))
        with self.assertRaises(ExecutionError):
            self.action("checkout.attach", dict(self.request, commit="1" * 40))
        self.action("checkout.attach", self.request)
        for path in ("../price.py", ".git/config", "not-here"):
            with self.assertRaises(ExecutionError):
                self.action("checkout.read", {"commit": self.commit, "path": path})
        with self.assertRaises(ValidationError):
            self.action("checkout.list", {"commit": self.commit, "limit": 10000})
        with self.assertRaises(ExecutionError):
            self.action("checkout.read", {"commit": "2" * 40, "path": "price.py"})
        self.action("checkout.materialize", {"commit": self.commit, "paths": ["price.py"]})
        # Simulate a language verifier that accidentally omits an executable original file.
        from execution.pinned_checkout import CheckoutSandbox, PinnedCheckout
        from execution.protocol import digest
        workspace = ProjectWorkspace(self.broker.root / "projects" / digest(b"demo"))
        full = CheckoutSandbox(PinnedCheckout(self.catalog, "demo", workspace), self.broker.sandbox)
        with self.assertRaisesRegex(ExecutionError, "Include all code"):
            full.run({"price.py": self.files["price.py"].encode()}, ("python",), artifacts=())
        self.assertEqual(self.calls, [])
