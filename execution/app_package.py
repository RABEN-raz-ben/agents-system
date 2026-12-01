"""Build the offline source delivery from a descriptor and fixed, trusted files."""

from hashlib import sha256
from pathlib import Path

from . import app_schema
from .app_launcher import json_bytes, release_manifest


_GUIDE = """# Running your application

This release includes a declarative application, its source, its tests and a private
loopback server. Use Linux with Python 3.12 and its standard SQLite library. All
commands run offline. Run them as your own unprivileged user in a trusted account.

Compare the downloaded ZIP's SHA-256 with the checksum on the private download
receipt before extracting it. Extract into a fresh directory for each release.
Open a terminal in that directory and run

```sh
python3.12 -I -S -B run.py verify
python3.12 -I -S -B test_application.py
python3.12 -I -S -B run.py install --state ../app-state
python3.12 -I -S -B run.py serve --state ../app-state --ttl-seconds 900
```

The install command creates a private state directory, a SQLite database and
separate random passwords in editor.pass and reader.pass. Keep this directory in
a location controlled by your account. Save backups privately. Use verify to
print the release ID, descriptor revision and number of passed descriptor tests.

While serve is running, open the address in the state's open-url.txt in a browser
on the same host. Enter the password for your chosen role. The editor can create,
change and delete records. The reader can search and view them. Protect the
address and passwords, and keep credentials out of logs and shell command lines.

The listener binds only to 127.0.0.1 and selects a free port, unless you give
serve an explicit --port. The worker enforces a lifetime of 1 to 3600 seconds,
Linux no-new-privileges and resource limits. Stop it with Ctrl-C, or wait for
expiry. Run serve again with the same state directory to reopen your records
with the same passwords. Each start creates a fresh private address and sessions.

## Updating and recovering

Keep the previous extracted release. Verify the new download and its tests,
stop the previous server, and record the prior descriptor revision using the
previous release's verify command. From the new extraction run

```sh
python3.12 -I -S -B run.py migrate --state ../app-state --from-revision OLD_SCHEMA_SHA256 --backup ../app-backup
python3.12 -I -S -B run.py serve --state ../app-state
```

Replace OLD_SCHEMA_SHA256 with the full prior descriptor revision. Use a new
backup directory for each migration. Migrate snapshots the database and role
credentials before applying a compatible descriptor change in a SQLite
transaction. An incompatible change leaves the previous database usable. For a
release with the same descriptor revision, use verify and restart directly.

To restore the pre-update snapshot, stop the current worker and run the previous
release's serve command with --state ../app-backup. This reopens the snapshot
with the earlier role credentials. Writes made after the snapshot stay in the
newer state directory. Keep both directories until you confirm the desired data.
"""

_TEST_PROGRAM = '''"""Run the application's declared scenarios against private, disposable SQLite data."""
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from run import read_release


class ApplicationTests(unittest.TestCase):
    def test_declared_scenarios(self):
        schema, spec, manifest = read_release(ROOT)
        self.assertEqual(schema.revision(spec), manifest["schema_revision"])
        result = schema.run_spec_tests(spec)
        self.assertGreaterEqual(result["total"], 2)
        self.assertEqual(result["total"], len(spec["tests"]))
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["passed"], result["total"])


if __name__ == "__main__":
    unittest.main()
'''


def build_release(spec):
    """Return the exact export bytes alongside the identity derived from those bytes."""
    canonical = app_schema.validate_spec(spec)
    directory = Path(__file__).resolve().parent
    files = {
        "app.json": json_bytes(canonical),
        "README.md": _GUIDE.encode(),
        "test_application.py": _TEST_PROGRAM.encode(),
    }
    for name in ("app_schema.py", "app_server.py", "app_ui.py"):
        files[name] = (directory / name).read_bytes()
    files["run.py"] = (directory / "app_launcher.py").read_bytes()
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    manifest = release_manifest(hashes, app_schema.revision(canonical))
    files["release.json"] = json_bytes(manifest)
    return files, manifest["release_id"]


def release_id(spec):
    """Bind the full portable release, including its trusted renderer and schema."""
    return build_release(spec)[1]


def package_files(spec):
    """Return the fixed source inventory for a private DeliveryService publication."""
    return build_release(spec)[0]
