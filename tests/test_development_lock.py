"""Offline tests for the Python development manifest and trusted wheel catalog."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from execution import development_lock
from execution.development_lock import resolve
from execution.protocol import ExecutionError


VERSION = "0.13.4"
SHA = "045684fbd2764eac9cdeb824861d1551d113e8b683d8d26e296898d3dd99a12e"
FILENAME = "bottle-0.13.4-py2.py3-none-any.whl"
URL = "https://files.pythonhosted.org/packages/83/f6/b55ec74cfe68c6584163faa311503c20b0da4c09883a41e8e00d6726c954/" + FILENAME
PIN = "bottle==0.13.4"
LOCK = PIN + " --hash=sha256:" + SHA


def manifests(requirements=PIN, locked=LOCK):
    return {"requirements.txt": requirements.encode(), "requirements.lock": locked.encode()}


class DevelopmentLockTests(unittest.TestCase):
    def denied(self, files, code):
        with self.assertRaises(ExecutionError) as error:
            resolve(files)
        self.assertEqual(error.exception.code, code)
        self.assertNotIn("private.invalid", str(error.exception))

    def test_reviewed_root_pin_and_fixed_artifact_identity(self):
        files = manifests("# public fixture\r\nBottle==0.13.4\r\n", "BOTTLE==0.13.4\t--hash=sha256:" + SHA)
        expected = {"name": "bottle", "version": VERSION, "filename": FILENAME, "url": URL, "sha256": SHA, "size": 103807}
        self.assertEqual(resolve(files), [expected])
        resolve(files)[0]["url"] = "changed by caller"
        self.assertEqual(resolve(files), [expected])

    def test_stdlib_and_metadata_only_projects_request_no_packages(self):
        for files in ({}, {"src/run.py": b"print('ok')"}, {"requirements.txt": b"# use stdlib\n"},
                      manifests("", "# empty lock"), {"pyproject.toml": b'[project]\nname="notes"\nversion="1"\ndependencies=[]\n'}):
            with self.subTest(paths=list(files)):
                self.assertEqual(resolve(files), [])

    def test_rejects_unpaired_inconsistent_or_duplicated_pins(self):
        for files in ({"requirements.txt": PIN.encode()}, {"requirements.lock": LOCK.encode()},
                      {"requirements.lock": b""}, manifests("", LOCK), manifests(PIN, ""),
                      manifests(PIN, LOCK.replace("0.13.4", "0.13.5")),
                      manifests(PIN + "\nBOTTLE==0.13.4"), manifests(PIN, LOCK + "\n" + LOCK),
                      manifests("my.pkg==1\nmy_pkg==1", "my-pkg==1 --hash=sha256:" + SHA)):
            with self.subTest(paths=list(files)):
                self.denied(files, "invalid_lock")

    def test_only_exact_plain_pins_and_one_sha256_are_accepted(self):
        for declaration in ("-e .", "bottle>=0.13", "bottle==0.13.*", "--extra-index-url https://private.invalid",
                            "bottle @ https://private.invalid/w.whl", "-r other.txt", "bottle[extra]==0.13.4",
                            PIN + " ; python_version=='3.12'", PIN + " \\", PIN + " # trailing", PIN + "\x00"):
            with self.subTest(declaration=declaration):
                self.denied(manifests(declaration), "invalid_lock")
        for entry in (PIN, LOCK + " --hash=sha256:" + SHA, LOCK.replace("sha256:", "sha512:"), LOCK[:-1],
                      LOCK.replace("--hash=sha256:", "--index-url https://private.invalid/")):
            with self.subTest(entry=entry):
                self.denied(manifests(PIN, entry), "invalid_lock")

    def test_unknown_package_version_and_artifact_digest_denied(self):
        self.denied(manifests(PIN.replace("bottle", "flask"), LOCK.replace("bottle", "flask")), "unapproved_dependency")
        self.denied(manifests(PIN.replace(VERSION, "1.0"), LOCK.replace(VERSION, "1.0")), "unapproved_dependency")
        self.denied(manifests(PIN, LOCK.replace(SHA, "a" * 64)), "digest_mismatch")

    def test_rejects_alternate_nested_and_dynamic_manifests(self):
        for path in ("Pipfile", "uv.lock", "poetry.lock", "setup.py", "setup.cfg", "pkg/requirements.txt",
                     "requirements-dev.txt", "requirements/base.in", "constraints.txt", "PYPROJECT.TOML", "pylock.other.toml"):
            with self.subTest(path=path):
                self.denied({**manifests(), path: b""}, "unsupported_manifest")
        for content in (b"[build-system]\nrequires=['setuptools']", b"[project]\ndependencies=['bottle']",
                        b"[project.optional-dependencies]\ndev=['tool']", b"[project]\ndynamic=['dependencies']",
                        b"[tool.poetry.dependencies]\nbottle='*'", b"[dependency-groups]\ndev=['tool']",
                        b"[tool.pytest.ini_options]\nrequired_plugins=['tool']", b"[malformed"):
            with self.subTest(content=content):
                self.denied({**manifests(), "pyproject.toml": content}, "unsupported_manifest")

    def test_parse_resource_limits_and_encoding(self):
        self.denied({"requirements.txt": b"x" * 17000}, "limit")
        self.denied({"requirements.txt": b"#" * 513}, "limit")
        self.denied({"requirements.txt": b"\n" * 256}, "limit")
        self.denied({"requirements.txt": b"\xff"}, "invalid_lock")
        self.denied({"requirements.txt": b"# wrapped\r--index-url https://private.invalid"}, "invalid_lock")
        self.denied({"requirements.txt": b"a==1\nb==1\nc==1\nd==1\ne==1"}, "limit")

    def test_complete_reviewed_transitive_closure_and_canonical_names(self):
        bottle = development_lock.CATALOG[("bottle", VERSION)]
        dep = replace(bottle, name="helper-lib", version="1", filename="helper_lib-1-py3-none-any.whl",
                      url=URL.replace(FILENAME, "helper_lib-1-py3-none-any.whl"), sha256="1" * 64)
        catalog = {(bottle.name, VERSION): replace(bottle, requires=(("helper-lib", "1"),)), ("helper-lib", "1"): dep}
        with patch.object(development_lock, "CATALOG", catalog):
            self.denied(manifests(), "invalid_lock")
            self.denied(manifests(PIN + "\nhelper-lib==2", LOCK + "\nhelper-lib==2 --hash=sha256:" + dep.sha256),
                        "invalid_lock")
            result = resolve(manifests("HELPER_Lib==1\n" + PIN, LOCK + "\nhelper.lib==1 --hash=sha256:" + dep.sha256))
            self.assertEqual([(row["name"], row["version"]) for row in result], [("bottle", VERSION), ("helper-lib", "1")])
            del catalog[("helper-lib", "1")]
            self.denied(manifests(), "unapproved_dependency")

    def test_catalog_entries_must_identify_the_right_wheel_host_digest_and_size(self):
        bottle = development_lock.CATALOG[("bottle", VERSION)]
        for changes in ({"url": URL.replace("files.pythonhosted.org", "private.invalid")},
                        {"url": URL + "?token=private.invalid"}, {"filename": FILENAME.replace("bottle", "flask")},
                        {"sha256": "short"}, {"size": -1}, {"size": True}, {"size": 1024 * 1024 + 1}):
            with self.subTest(changes=changes), patch.object(development_lock, "CATALOG", {("bottle", VERSION): replace(bottle, **changes)}):
                self.denied(manifests(), "unapproved_dependency")
