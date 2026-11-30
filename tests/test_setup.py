import tempfile
import unittest
from pathlib import Path
from scripts.config import initialize, ROLES
from security.ingress import Access


class SetupTest(unittest.TestCase):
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
