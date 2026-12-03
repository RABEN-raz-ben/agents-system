import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts import commit_checks, validation_evidence


class LocalCommitChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "work tree"
        self.root.mkdir()
        self.env = {**validation_evidence.gate_environment(), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull, "HOME": temporary.name}
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@localhost")
        scripts = self.root / "scripts"
        scripts.mkdir()
        for module in (commit_checks, validation_evidence):
            shutil.copy(module.__file__, scripts)
        (scripts / "__init__.py").touch()
        (scripts / "test_offline.py").write_text(
            "from pathlib import Path\nimport os, subprocess, sys, unittest\n"
            "class Snapshot(unittest.TestCase):\n"
            "    def test_committed_tree(self):\n"
            "        assert sys.argv[1:] in (['unit'], ['integration', '--with-postgres'])\n"
            "        assert 'ADMIN_TOKEN' not in os.environ\n"
            "        assert not Path('untracked').exists()\n"
            "        assert Path('content').read_text() == 'committed'\n"
            # A hard-linked clone depends on a shared filesystem. Check the loose
            # fixture blob even on hosts where the two temp dirs use one device.
            "        blob = subprocess.check_output(['git', 'rev-parse', 'HEAD:content'], text=True).strip()\n"
            "        obj = Path('.git/objects') / blob[:2] / blob[2:]\n"
            f"        assert not obj.exists() or not obj.samefile(Path({str(self.root)!r}) / obj)\n"
            "unittest.main(argv=['fixture'])\n"
        )
        (self.root / "content").write_text("committed")
        (self.root / "message").touch()
        self.git("add", "scripts", "content", "message")
        self.git("commit", "-qm", "initial")
        bin_dir = self.root / ".venv/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "python").symlink_to(sys.executable)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True).stdout

    def install(self):
        return subprocess.check_output([sys.executable, "-m", "scripts.commit_checks", "--install"],
                                       cwd=self.root, env=self.env, text=True)

    def test_partial_commit_checks_exact_tree_and_reports_a_broken_revision(self):
        self.install()
        self.install()
        # git commit --only supplies a temporary index. Also leave a different
        # staged version, an untracked file and a service credential in the caller.
        self.env["ADMIN_TOKEN"] = "synthetic-fixture"
        (self.root / "scripts/commit_checks.py").unlink()
        (self.root / "scripts/validation_evidence.py").write_text("raise RuntimeError()")
        (self.root / "content").write_text("broken")
        self.git("add", "content")
        (self.root / "untracked").touch()
        (self.root / "message").write_text("selected")
        output = self.git("commit", "-qm", "selected", "--only", "message")
        self.assertIn(self.git("rev-parse", "HEAD").strip(), output)
        self.assertIn("unit VERIFIED", output)
        if sys.platform.startswith("linux"):
            self.assertIn("integration VERIFIED", output)
        self.assertEqual(self.git("diff", "--cached", "--name-only").strip(), "content")
        self.assertTrue((self.root / "untracked").exists())
        output = self.git("commit", "-qm", "include the broken change")
        self.assertIn("FAILED for " + self.git("rev-parse", "HEAD").strip(), output)
        self.assertNotIn("VERIFIED", output)

    def test_merge_commit_also_runs_checks(self):
        self.git("switch", "-qc", "topic")
        (self.root / "message").write_text("topic")
        self.git("commit", "-qam", "topic")
        self.git("switch", "-q", "-")
        self.install()
        output = self.git("merge", "--no-ff", "-m", "merge topic", "topic")
        self.assertIn("unit VERIFIED for " + self.git("rev-parse", "HEAD").strip(), output)

    def test_install_preserves_existing_hook_and_custom_directory(self):
        hook = self.root / ".git/hooks/post-commit"
        hook.write_text("# operator hook\n")
        self.assertIn("Existing post-commit hook preserved", self.install())
        self.assertEqual(hook.read_text(), "# operator hook\n")
        hook.unlink()
        self.git("config", "core.hooksPath", "team-hooks")
        self.assertIn("Custom Git hooks directory", self.install())
        self.assertFalse(hook.exists())
        self.assertFalse((self.root / "team-hooks").exists())
