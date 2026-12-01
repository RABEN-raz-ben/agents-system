import tempfile
import unittest
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
from scripts.config import initialize, load_env, ROLES
from security.ingress import Access


class SetupTest(unittest.TestCase):
    def test_setup_rejects_unsupported_python_before_touching_lower_version_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "scripts").mkdir()
            setup = Path(__file__).resolve().parents[1] / "scripts/setup"
            shutil.copy2(setup, root / "scripts/setup")
            old_python = root / "old-python"
            old_python.write_text(
                f"#!{sys.executable}\nimport sys\n"
                "assert sys.argv[1] == '-c'\nsys.version_info = (3, 11, 9)\nexec(sys.argv[2])\n"
            )
            old_python.chmod(0o700)
            result = subprocess.run([root / "scripts/setup"], env={**os.environ, "PYTHON": str(old_python)},
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Python 3.12", result.stderr)
            self.assertFalse((root / ".env").exists())
            self.assertFalse((root / ".venv").exists())

    def test_fresh_and_partially_filled_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / ".env"
            (root / ".env.example").write_text("MODEL_PROVIDER=mock\nADMIN_TOKEN=\n")
            initialize(root)
            settings = dict(
                line.split("=", 1) for line in path.read_text().splitlines()
            )
            Access(settings)
            self.assertEqual([len(settings[role]) for role in ROLES], [32, 32, 32])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            original = path.read_bytes()
            initialize(root)
            self.assertEqual(original, path.read_bytes())
            old_key = settings["ADMIN_TOKEN"]
            path.write_text(
                "ADMIN_TOKEN=" + old_key + "\nOPERATOR_TOKEN=\nMODEL_PROVIDER=local\n"
            )
            initialize(root)
            new = dict(line.split("=", 1) for line in path.read_text().splitlines())
            self.assertEqual(new["ADMIN_TOKEN"], old_key)
            self.assertEqual(new["MODEL_PROVIDER"], "local")
            self.assertTrue(all(key in new for key in ROLES))
            Access(new)

    def test_invalid_keys_and_ambiguous_configuration_fail_before_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / ".env"
            for original in (" ADMIN_TOKEN=\nADMIN_TOKEN=\n", "ADMIN_TOKEN=invalid\n",
                             "ADMIN_TOKEN=" + "a" * 32 + "\nVIEWER_TOKEN=" + "a" * 32 + "\n"):
                path.write_text(original)
                with self.assertRaises(ValueError):
                    initialize(root)
                self.assertEqual(path.read_text(), original)

    def test_private_regular_configuration_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / ".env"
            source = root / "source"
            source.write_text("RELAY_FIXTURE=from-file\n")
            source.chmod(0o640)
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(ValueError, "permissions"):
                    load_env(source)
                for link in ("symbolic", "hard"):
                    if link == "symbolic":
                        path.symlink_to(source)
                    else:
                        os.link(source, path)
                    with self.subTest(link=link):
                        for operation in (lambda: initialize(root), lambda: load_env(path)):
                            with self.assertRaises((ValueError, OSError)):
                                operation()
                    path.unlink()
                self.assertEqual(source.stat().st_mode & 0o777, 0o640)
                os.rename(source, path)
                initialize(root)
                os.environ["ADMIN_TOKEN"] = "owner-override"
                load_env(path)
                self.assertEqual(os.environ["ADMIN_TOKEN"], "owner-override")
                self.assertEqual(os.environ["RELAY_FIXTURE"], "from-file")
