import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts import check_validation_inputs


class ValidationInputsTests(unittest.TestCase):
    def test_guard_uses_index_and_reports_only_categories(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"PATH": os.environ["PATH"], "HOME": directory, "GIT_CONFIG_NOSYSTEM": "1"}
            subprocess.run(["git", "init", "-q"], cwd=root, env=env, check=True)
            public = (".env.example", "lab/fixtures/evaluation-v1.json", "docs/validation/sample.json")
            private = (".env.test", "private-evaluations/hidden-cohort", "output/private-run.json",
                       "backups/archive.tar", ".data/vault", "local.sqlite-wal", "private.GGUF",
                       "private.safetensors", "operator.key", "client.p12", "archive.pfx")
            for name in (*public, *private):
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("synthetic-private-marker")
            command = [sys.executable, check_validation_inputs.__file__]
            subprocess.run(["git", "add", "--", *public], cwd=root, env=env, check=True)
            subprocess.run(command, cwd=root, env=env, check=True, capture_output=True)
            for name in private:
                with self.subTest(name=name):
                    subprocess.run(["git", "add", "-f", "--", name], cwd=root, env=env, check=True)
                    check = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True)
                    self.assertEqual(check.returncode, 1)
                    self.assertNotIn(name, check.stdout + check.stderr)
                    self.assertNotIn("synthetic-private-marker", check.stdout + check.stderr)
                    subprocess.run(["git", "rm", "--cached", "-q", "--", name], cwd=root, env=env, check=True)
