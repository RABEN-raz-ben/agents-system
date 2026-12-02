"""Project-scoped Git source catalog. Only the broker operator supplies bare repositories."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path

from pydantic import Field, StringConstraints
from typing import Annotated, Literal

from .protocol import (ExecutionError, MAX_FILE_BYTES, MAX_FILES, MAX_PROJECT_BYTES, PROJECT, Strict,
                       fingerprint, source_path, validate_tree_paths)
from .sandbox import _bounded_process
from .framework_profile import FrameworkBehavior
from .workspace_git import _GIT_PATH, _trusted_file

Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Alias = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")]
MAX_ENTRIES = 20_000
MAX_TREE_BYTES = 512 * 1024 * 1024
MAX_JOB_FILES = 4096
MAX_JOB_BYTES = 16 * 1024 * 1024
MAX_BLOB = 1024 * 1024
# Files outside the editable projection can join a qualified job only as inert data.
ASSET_EXTENSIONS = {".md", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".gif", ".webp"}


def checkout_path(path):
    # Imported Git trees can contain vendored source; all other protected path rules still apply.
    source_path("/".join("thirdparty" if part.casefold() == "vendor" else part for part in path.split("/")))
    return path


class CheckProfile(Strict):
    commit: Commit
    image: Annotated[str, StringConstraints(pattern=r"^sha256:[a-f0-9]{64}$")]
    command: Literal["python-unittest", "relay-unit", "relay-integration", "node-test"]
    expected_tests: int = Field(ge=1, le=100000)
    behavior: FrameworkBehavior | None = None


class Pin(Strict):
    commit: Commit


class Attach(Pin):
    source: Alias


class Page(Pin):
    cursor: int = Field(0, ge=0, le=MAX_ENTRIES)
    limit: int = Field(40, ge=1, le=100)
    prefix: str = Field("", max_length=180)


class Read(Pin):
    path: str
    offset: int = Field(0, ge=0, le=MAX_BLOB)
    limit: int = Field(4000, ge=1, le=8192)


class Search(Page):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(16, ge=1, le=32)


class Lookup(Pin):
    query: str = Field(min_length=1, max_length=160)
    cursor: int = Field(0, ge=0, le=MAX_ENTRIES)


class Select(Pin):
    paths: list[str] = Field(min_length=1, max_length=MAX_FILES)


class Export(Pin):
    candidate_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    base_revision: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    candidate_revision: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _denied(message):
    return ExecutionError("scope_denied", message)


def _git(directory, args, output_limit, deadline, cancel, *, stdin=None):
    binary = shutil.which("git", path=_GIT_PATH)
    if not binary:
        raise ExecutionError("checks_unavailable", "The broker requires local Git")
    env = {"PATH": _GIT_PATH, "LC_ALL": "C", "HOME": "/nonexistent",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
           "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"}
    argv = (binary, "--no-pager", "--git-dir", str(directory), "-c", "protocol.allow=never", *args)
    code, out, _ = _bounded_process(argv, env, deadline, cancel, stdin, output_limit)
    if code:
        raise ExecutionError("conflict", "The pinned Git object is unavailable in this project catalog")
    return out


class PinnedCheckout:
    def __init__(self, catalog, project, workspace, cancel=None, *, project_root=None):
        self.catalog = catalog
        self.project = project
        self.workspace = workspace
        self.cancel = cancel
        self.database = (workspace.root if project_root is None else project_root) / "checkout.sqlite3"
        self.deadline = time.monotonic() + 45

    @contextmanager
    def _connect(self, *, readonly=False):
        flags = os.O_RDONLY if readonly else os.O_RDWR | os.O_CREAT
        fd = os.open(self.database, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise PermissionError("Invalid checkout index")
        finally:
            os.close(fd)
        target = self.database.absolute().as_uri() + "?mode=ro" if readonly else self.database
        with closing(sqlite3.connect(target, uri=readonly)) as db:
            db.row_factory = sqlite3.Row
            yield db

    def status(self):
        unavailable = {"available": False, "checkout": None}
        if self.catalog is None:
            return unavailable
        root = Path(self.catalog).resolve()
        project_dir = root / self.project
        if not project_dir.is_dir() or project_dir.resolve() != project_dir:
            return unavailable
        pin = None
        if self.database.exists():
            with self._connect(readonly=True) as db:
                if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='pin'").fetchone():
                    pin = db.execute("SELECT * FROM pin").fetchone()
        if pin is not None:
            try:
                self._origin(pin)
            except (OSError, ExecutionError):
                return unavailable
            return {"available": True, "checkout": self._summary(pin)}
        with os.scandir(project_dir) as entries:
            for index, entry in enumerate(entries):
                if index >= 256:
                    raise ExecutionError("limit", "The project source catalog exceeds the discovery limit")
                alias = entry.name.removesuffix(".git")
                if entry.name == alias or not PROJECT.fullmatch(alias) or not entry.is_dir(follow_symlinks=False):
                    continue
                try:
                    mirror = self._directory(alias)
                    bare = _git(mirror, ("rev-parse", "--is-bare-repository"), 128, self.deadline, self.cancel)
                except (ExecutionError, OSError):
                    continue
                if bare.strip() == b"true":
                    return {"available": True, "checkout": None}
        return unavailable

    def _origin(self, pin):
        directory = self._directory(pin["source"])
        if _git(directory, ("cat-file", "-t", pin["commit_id"]), 128, self.deadline, self.cancel).strip() != b"commit":
            raise ExecutionError("conflict", "The restored mirror does not retain the pinned commit")
        return directory

    def _directory(self, name):
        if self.catalog is None:
            raise _denied("This broker has no approved repository catalog")
        root = Path(self.catalog).resolve()
        if not root.is_dir():
            raise ExecutionError("checks_unavailable", "The project catalog directory is unavailable")
        directory = root / self.project / (name + ".git")
        if (not directory.is_dir() or directory.resolve() != directory
                or (directory / "objects/info/alternates").exists()
                or (directory / "objects/info/http-alternates").exists()):
            raise _denied("Select a bare repository approved for this project")
        for parent in (root, directory.parent, directory):
            info = parent.stat()
            if info.st_uid not in {0, os.getuid()} or info.st_mode & 0o022:
                raise _denied("Catalog locations must be writable only by their trusted owner")
        return directory

    def dispatch(self, operation, args):
        schemas = {"checkout.attach": Attach, "checkout.list": Page, "checkout.read": Read,
                   "checkout.search": Search, "checkout.materialize": Select}
        schema = schemas.get(operation)
        if schema is None:
            raise _denied("Unknown checkout operation")
        value = schema.model_validate(args)
        with self.workspace._locked(), self._connect() as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS pin(source TEXT, commit_id TEXT, omitted INTEGER, "
                       "file_count INTEGER, byte_count INTEGER, projection TEXT, base TEXT, ready INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, oid TEXT, mode TEXT, size INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS full_checks(candidate_id TEXT PRIMARY KEY, commit_id TEXT, base TEXT, candidate TEXT, tree TEXT, profile TEXT)")
            pin = db.execute("SELECT * FROM pin").fetchone()
            if operation == "checkout.attach":
                return self._attach(db, value, pin)
            if pin is None or pin["commit_id"] != value.commit:
                raise ExecutionError("conflict", "Inspect the attached commit before continuing")
            directory = self._origin(pin)
            if isinstance(value, Read):
                row = self._row(db, value.path)
                try:
                    data = self._text(directory, row)
                except UnicodeError:
                    raise _denied("Checkout reads require UTF-8 text") from None
                return {"commit": value.commit, "path": value.path, "blob": row["oid"], "size": row["size"],
                        "content": data[value.offset:value.offset + value.limit],
                        "next_offset": value.offset + value.limit if value.offset + value.limit < len(data) else None}
            if isinstance(value, Select):
                return self._materialize(db, directory, pin, value)
            if value.prefix:
                checkout_path(value.prefix)
            prefix = value.prefix + "/"
            rows = db.execute("SELECT * FROM files WHERE path=? OR ?='' OR substr(path,1,?)=? "
                              "ORDER BY path LIMIT ? OFFSET ?", (value.prefix, value.prefix, len(prefix), prefix,
                                                                  value.limit + 1, value.cursor)).fetchall()
            window = rows[:value.limit]
            next_cursor = value.cursor + value.limit if len(rows) > value.limit else None
            if isinstance(value, Search):
                matches = []
                unreadable = 0
                for row in window:
                    if row["size"] > MAX_BLOB:
                        unreadable += 1
                        continue
                    try:
                        content = self._text(directory, row)
                    except UnicodeError:
                        unreadable += 1
                        continue
                    for line, text in enumerate(content.splitlines(), 1):
                        offset = text.find(value.query)
                        if offset >= 0:
                            start = max(0, offset - 48)
                            matches.append({"path": row["path"], "line": line, "preview": text[start:start + 240]})
                            break
                return {"commit": value.commit, "matches": matches, "scanned": len(window),
                        "unreadable": unreadable, "next_cursor": next_cursor}
            return {"commit": value.commit, "files": [dict(row) for row in window], "next_cursor": next_cursor}

    def _attach(self, db, value, pin):
        if pin:
            if (pin["source"], pin["commit_id"]) != (value.source, value.commit):
                raise ExecutionError("conflict", "This project is already pinned to a different source")
            self._origin(pin)
            return self._summary(pin)
        directory = self._directory(value.source)
        if any(self.workspace.tree.iterdir()):
            raise ExecutionError("conflict", "Attach a pinned checkout to a fresh project")
        if (_git(directory, ("rev-parse", "--is-bare-repository"), 128, self.deadline, self.cancel).strip() != b"true"
                or _git(directory, ("cat-file", "-t", value.commit), 128, self.deadline, self.cancel).strip() != b"commit"):
            raise _denied("The catalog entry must be a bare repository and the supplied object an exact commit")
        listing = _git(directory, ("ls-tree", "-rlz", "--full-tree", value.commit), 6 * 1024 * 1024,
                       self.deadline, self.cancel)
        count = omitted = total = 0
        for entry in listing.rstrip(b"\0").split(b"\0") if listing else ():
            count += 1
            if count > MAX_ENTRIES:
                raise ExecutionError("limit", "The checkout exceeds the index entry limit")
            meta, rawpath = entry.split(b"\t", 1)
            mode, kind, oid, size = meta.split()
            if kind == b"blob":
                total += int(size)
                if total > MAX_TREE_BYTES:
                    raise ExecutionError("limit", "The checkout exceeds the indexed source byte limit")
            try:
                path = checkout_path(rawpath.decode())
            except (UnicodeError, ExecutionError):
                omitted += 1
                continue
            if kind != b"blob" or mode not in (b"100644", b"100755"):
                omitted += 1
                continue
            db.execute("INSERT INTO files VALUES(?,?,?,?)", (path, oid.decode(), mode.decode(), int(size)))
        db.execute("INSERT INTO pin VALUES(?,?,?,?,?,NULL,NULL,0)",
                   (value.source, value.commit, omitted, count - omitted, total))
        return self._summary(db.execute("SELECT * FROM pin").fetchone())

    @staticmethod
    def _summary(pin):
        return {"source": pin["source"], "commit": pin["commit_id"], "files": pin["file_count"],
                "bytes": pin["byte_count"], "excluded_entries": pin["omitted"], "materialized": bool(pin["ready"])}

    @staticmethod
    def _row(db, path):
        row = db.execute("SELECT * FROM files WHERE path=?", (checkout_path(path),)).fetchone()
        if row is None:
            raise _denied("The requested path is absent from the approved Git inventory")
        return row

    def _blob(self, directory, row):
        if row["size"] > MAX_BLOB:
            raise ExecutionError("limit", "The selected blob exceeds the read limit")
        data = _git(directory, ("cat-file", "blob", row["oid"]), MAX_BLOB + 1024, self.deadline, self.cancel)
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if len(data) != row["size"] or actual != row["oid"]:
            raise ExecutionError("conflict", "The Git blob differs from its indexed identity")
        return data

    def _text(self, directory, row):
        data = self._blob(directory, row)
        if b"\0" in data:
            raise UnicodeError("Selected blob is binary")
        return data.decode("utf-8")

    def _materialize(self, db, directory, pin, value):
        chosen = sorted(set(value.paths))
        if len(chosen) != len(value.paths):
            raise ValueError("Choose distinct checkout paths")
        validate_tree_paths(chosen)
        if pin["projection"] and json.loads(pin["projection"]) != chosen:
            raise ExecutionError("conflict", "This project already has a different editable projection")
        if pin["ready"]:
            return {**self._summary(pin), "active_files": len(chosen)}
        rows = [self._row(db, path) for path in chosen]
        if sum(row["size"] for row in rows) > MAX_PROJECT_BYTES or any(row["size"] > MAX_FILE_BYTES for row in rows):
            raise ExecutionError("limit", "The active source selection exceeds its byte limit")
        try:
            data = {row["path"]: self._text(directory, row) for row in rows}
        except UnicodeError:
            raise _denied("The editable selection requires UTF-8 source") from None
        expected = fingerprint({path: text.encode() for path, text in data.items()})
        if not pin["projection"]:
            if any(self.workspace.tree.iterdir()):
                raise ExecutionError("conflict", "Materialization requires an empty managed workspace")
            with db:
                db.execute("UPDATE pin SET projection=?,base=?", (json.dumps(chosen), expected))
        if not any(self.workspace.tree.iterdir()):
            self.workspace._import(data)
        if fingerprint(self.workspace._snapshot(self.workspace.tree)) != expected:
            raise ExecutionError("conflict", "The editable source changed during materialization")
        db.execute("UPDATE pin SET ready=1")
        return {**self._summary(pin), "materialized": True, "active_files": len(chosen)}

    def context(self):
        if not self.database.exists():
            return None
        with self._connect() as db:
            pin = db.execute("SELECT * FROM pin").fetchone()
            if not pin:
                return None
            if not pin["ready"]:
                raise ExecutionError("checks_unavailable", "Choose an editable projection of the attached Git commit")
            self._origin(pin)
            return self._summary(pin)

    def registered_profile(self, pin):
        path = self._directory(pin["source"]).with_suffix(".check.json")
        try:
            raw, metadata = _trusted_file(path, 16384, with_stat=True)
        except FileNotFoundError:
            return None
        if metadata.st_mode & 0o022 or metadata.st_uid != os.getuid():
            raise _denied("Full-tree command profiles must be controlled by the broker operator")
        try:
            profile = CheckProfile.model_validate_json(raw)
        except ValueError:
            # Validation errors can include protected case inputs and expected values.
            raise _denied("Invalid operator check profile") from None
        if profile.behavior and metadata.st_mode & 0o077:
            raise _denied("Protected expectations must be readable only by the broker operator")
        if profile.behavior and profile.behavior.node != (profile.command == "node-test"):
            raise _denied("The enrolled function and full-tree checks require the same runtime")
        if profile.commit != pin["commit_id"]:
            raise ExecutionError("conflict", "The full-tree check profile names a different commit")
        return profile

    def framework(self):
        if not self.database.is_file():
            return None
        with self._connect() as db:
            pin = db.execute("SELECT * FROM pin").fetchone()
            if not pin or not pin["ready"]:
                return None
            profile = self.registered_profile(pin)
            if not profile or not profile.behavior:
                return None
            if profile.behavior.path not in json.loads(pin["projection"]):
                raise _denied("Materialize the enrolled framework module before repair")
            return profile.behavior

    def assert_current_review(self, args):
        if not self.database.is_file():
            return
        from .repository_checks import RepositoryProof
        proof = RepositoryProof.model_validate(args).model_dump()
        with self._connect() as db:
            pin = db.execute("SELECT * FROM pin").fetchone()
            if not pin or not pin["ready"]:
                return
            profile = self.registered_profile(pin)
            row = db.execute("SELECT profile FROM full_checks WHERE candidate_id=? AND commit_id=? AND base=? AND candidate=?",
                             (proof["candidate_id"], pin["commit_id"], proof["base_revision"], proof["candidate_revision"])).fetchone()
            if row is None or row["profile"] != self._profile_id(profile):
                raise ExecutionError("conflict", "Fresh candidate checks under the current operator profile are required")

    def registered_check(self, sandbox, commit, *, candidate=None, behavior=None):
        from .repository_checks import _SUMMARY
        with self._connect() as db:
            pin = db.execute("SELECT * FROM pin").fetchone()
            if not pin or pin["commit_id"] != commit:
                raise ExecutionError("conflict", "Select the attached checkout commit")
            profile = self.registered_profile(pin)
            if profile is None or not callable(getattr(sandbox, "run_registered_checkout", None)):
                raise ExecutionError("checks_unavailable", "A broker-registered complete-tree OCI check is required")
            if behavior is not None and (not profile.behavior or behavior != profile.behavior):
                raise ExecutionError("conflict", "The operator check profile changed during this run")
            if getattr(sandbox, "image", None) != profile.image:
                raise ExecutionError("conflict", "The immutable OCI image differs from the registered check profile")
            if (pin["omitted"] or pin["file_count"] > MAX_JOB_FILES or pin["byte_count"] > MAX_JOB_BYTES):
                raise ExecutionError("limit", "This checkout does not fit the complete-tree check profile")
            rows = db.execute("SELECT * FROM files ORDER BY path").fetchall()
            if any(row["size"] > MAX_BLOB for row in rows):
                raise ExecutionError("limit", "A Git blob exceeds the complete-tree check limit")
            directory = self._origin(pin)
            projection = json.loads(pin["projection"]) if pin["projection"] else []
            if candidate is not None and (not pin["ready"] or not set(projection) <= candidate.keys()):
                raise ExecutionError("conflict", "The full candidate must retain the pinned projection")
            candidate = {} if candidate is None else candidate
            indexed = {row["path"]: row for row in rows}
            overlay = {}
            supplemental_cases = 0
            for path, content in candidate.items():
                row = indexed.get(path)
                if row is None or _object_hash("blob", content) != row["oid"]:
                    if row is not None and path not in projection:
                        raise ExecutionError("conflict", "A candidate overlaps an unselected Git path")
                    # Model edits are validated separately; host-controlled checks cannot be
                    # redefined via a mutable projected file, test, config or runner.
                    from .repository_edits import eligible_source_path
                    if profile.behavior and path in profile.behavior.new_tests:
                        if row is not None or profile.command not in {"python-unittest", "node-test"}:
                            raise _denied("Only a newly enrolled test file in standard unittest discovery is permitted")
                        supplemental_cases += profile.behavior.added_cases(path, content, candidate, sandbox, self.cancel)
                    elif not eligible_source_path(path):
                        raise _denied("A candidate cannot modify the complete-tree check inputs")
                    elif profile.behavior:
                        if path != profile.behavior.path or row is None:
                            raise _denied("The change is outside the registered framework scope")
                        before = self._blob(directory, row)
                        profile.behavior.validate(before, content)
                        if profile.behavior.node:
                            validate = getattr(sandbox, "run_development", None)
                            if not callable(validate):
                                raise ExecutionError("checks_unavailable", "The pinned JavaScript policy verifier is required")
                            checked = validate({"original.txt": before, "candidate.txt": content},
                                ("framework-node-policy", path, profile.behavior.symbol), timeout=20, cancel=self.cancel)
                            if checked.exit_code != 0 or checked.stdout.strip() != "validated":
                                raise _denied("The source exceeds the enrolled ES function profile")
                    overlay[path] = content
            tail = [row for row in rows if row["path"] not in overlay]
            if (len(tail) + len(overlay) > MAX_JOB_FILES or
                    sum(row["size"] for row in tail) + sum(map(len, overlay.values())) > MAX_JOB_BYTES):
                raise ExecutionError("limit", "The complete Git candidate exceeds the job limit")
            entries = {p: (row["mode"], row["oid"]) for p, row in indexed.items()}
            for path, content in overlay.items():
                mode = indexed[path]["mode"] if path in indexed else "100644"
                entries[path] = (mode, _object_hash("blob", content))
            tree = _tree_hash(entries)
            loader = CheckoutSandbox(self, sandbox)
            self.deadline = time.monotonic() + 45
            receipt = sandbox.run_registered_checkout(overlay, profile.command,
                batches=loader._batches(directory, tail, validate_modules=False),
                executables={row["path"] for row in rows if row["mode"] == "100755"}, tree=tree, cancel=self.cancel)
            expected = profile.expected_tests + supplemental_cases
            if profile.command == "node-test":
                try:
                    counts = json.loads(receipt.stdout)
                    fields = {"tests", "pass", "fail", "cancelled", "skipped", "todo"}
                    good = (isinstance(counts, dict) and set(counts) == fields
                            and all(type(v) is int and 0 <= v <= 100000 for v in counts.values()))
                    ran = counts["tests"] if good else None
                    passed = (good and receipt.exit_code == 0 and ran == counts["pass"] == expected
                              and all(counts[k] == 0 for k in fields - {"tests", "pass"}))
                except (ValueError, RecursionError):
                    passed, ran = False, None
            else:
                match = _SUMMARY.search(receipt.stderr[-4096:])
                ran = int(match[1]) if match else None
                passed = bool(receipt.exit_code == 0 and match and match[2] == "OK" and not match[3] and ran == expected)
            protected = {}
            if profile.behavior:
                operation = getattr(sandbox, "run_behavior_probe", None)
                if not callable(operation):
                    raise ExecutionError("checks_unavailable", "A separate behavior probe in OCI is required")
                self.deadline = time.monotonic() + 45
                probe = operation(overlay, batches=loader._batches(directory, tail, validate_modules=False),
                                  executables={row["path"] for row in rows if row["mode"] == "100755"}, tree=tree,
                                  path=profile.behavior.path, symbol=profile.behavior.symbol,
                                  inputs=[case.args for case in profile.behavior.cases], cancel=self.cancel)
                behavior_ok = profile.behavior.grade(probe)
                protected = {"protected": {"passed": behavior_ok, "count": len(profile.behavior.cases)},
                             "protected_duration_ms": probe.duration_ms}
                # The trusted evaluator scores returned JSON. No failing value or grader reference reaches the model.
                passed = passed and behavior_ok
            return {"ok": passed, **protected, "commit": commit, "source": pin["source"], "scope": "full_tree",
                    "profile_id": self._profile_id(profile),
                    "command": profile.command, "image": profile.image, "files": len(overlay) + len(tail), "tree": tree,
                    "expected_tests": profile.expected_tests + supplemental_cases, "original_expected_tests": profile.expected_tests,
                    "supplemental_cases": supplemental_cases, "tests_run": ran,
                    "exit_code": receipt.exit_code, "duration_ms": receipt.duration_ms}

    def _model_source(self, db, directory, target):
        from .repository_edits import _inspect, eligible_source_path, node_test_path, visible_sources
        if not eligible_source_path(target):
            raise _denied("The selected source is outside the model-readable profile")
        pending, inputs = [target], {}
        if not target.endswith(".py"):
            # Read the qualified project test marker only inside the broker. No test text
            # travels in the model's selected-source result.
            selected = json.loads(db.execute("SELECT projection FROM pin").fetchone()[0])
            marker = next((path for path in selected if node_test_path(path)), None)
            if marker:
                inputs[marker] = self._blob(directory, self._row(db, marker))
        while pending:
            path = pending.pop()
            if path in inputs:
                continue
            if len(inputs) >= 32:
                raise ExecutionError("limit", "Source lookup exceeds its module context budget")
            row = self._row(db, path)
            if row["size"] + sum(map(len, inputs.values())) > 256 * 1024:
                raise ExecutionError("limit", "Source lookup exceeds its byte budget")
            data = self._blob(directory, row)
            inputs[path] = data
            if path.endswith(".py") and not path.endswith("__init__.py"):
                try:
                    module = _inspect(path, data)
                except (ValueError, SyntaxError, RecursionError, OverflowError):
                    raise _denied("The selected source is outside the model-readable profile") from None
                pending.extend(dependency for dependency, _symbol in module.imports.values())
                for parent in Path(path).parents:
                    marker = (parent / "__init__.py").as_posix()
                    if db.execute("SELECT 1 FROM files WHERE path=?", (marker,)).fetchone():
                        pending.append(marker)
        if target not in visible_sources(inputs):
            raise _denied("The selected source is outside the model-readable profile")
        return inputs[target].decode()

    def model_lookup(self, args):
        """Model context only includes eligible source; operator inventory has a wider scope."""
        from .repository_edits import eligible_source_path
        value = Read.model_validate(args) if "path" in args else Lookup.model_validate(args)
        context = self.context()
        if not context or context["commit"] != value.commit:
            raise _denied("Inspect the active pinned source before exploration")
        with self._connect() as db:
            if isinstance(value, Read):
                text = self._model_source(db, self._directory(context["source"]), value.path)
                end = value.offset + min(4000, value.limit)
                return {"path": value.path, "content": text[value.offset:end], "commit": value.commit,
                        "next_offset": end if end < len(text) else None}
            rows = db.execute("SELECT path FROM files WHERE instr(lower(path), lower(?))>0 "
                              "ORDER BY path LIMIT 41 OFFSET ?", (value.query, value.cursor)).fetchall()
            return {"paths": [row["path"] for row in rows[:40] if eligible_source_path(row["path"])],
                    "next_cursor": value.cursor + 40 if len(rows) > 40 else None, "commit": value.commit}

    def remember_full_check(self, proof, receipt):
        with self._connect() as db, db:
            db.execute("INSERT OR REPLACE INTO full_checks VALUES(?,?,?,?,?,?)",
                       (proof["candidate_id"], receipt["commit"], proof["base_revision"], proof["candidate_revision"],
                        receipt["tree"], receipt["profile_id"]))
            db.execute("DELETE FROM full_checks WHERE rowid IN "
                       "(SELECT rowid FROM full_checks ORDER BY rowid DESC LIMIT -1 OFFSET 128)")

    def export_adopted(self, args, wheels):
        value = Export.model_validate(args)
        proof = value.model_dump(exclude={"commit"})
        if not self.database.is_file():
            raise ExecutionError("conflict", "This project has no pinned Git checkout")
        with self.workspace._locked(), self._connect() as db:
            pin = db.execute("SELECT * FROM pin").fetchone()
            if not pin or not pin["ready"] or pin["commit_id"] != value.commit or pin["omitted"]:
                raise ExecutionError("conflict", "The adopted candidate needs a complete pinned checkout")
            trusted = db.execute("SELECT tree,profile FROM full_checks WHERE candidate_id=? AND commit_id=? "
                                 "AND base=? AND candidate=?", (value.candidate_id, value.commit, value.base_revision,
                                                                value.candidate_revision)).fetchone()
            profile = self.registered_profile(pin)
            if not trusted or trusted["profile"] != self._profile_id(profile):
                raise ExecutionError("conflict", "The candidate needs a complete-tree check under the current profile")
            # Require the proof to be the currently adopted state, with active dependency grants.
            self.workspace.adoptions.handle("export", proof, None, wheels)
            changes = self._approved_chain(db, pin, value.candidate_id)
            files = []
            for path, (before, after) in sorted(changes.items()):
                row = db.execute("SELECT * FROM files WHERE path=?", (path,)).fetchone()
                if before is None and row is not None or before is not None and (
                    row is None or before != self._text(self._directory(pin["source"]), row)
                ):
                    raise ExecutionError("conflict", "The adopted change differs from its pinned Git base")
                files.append({"path": path, "before_blob": row["oid"] if row else None,
                              "mode": row["mode"] if row else "100644", "content": after})
            tree = self.candidate_tree(db, self._directory(pin["source"]), pin, files)
            if tree != trusted["tree"]:
                raise ExecutionError("conflict", "The cumulative approved changes differ from the tested Git tree")
            return {**proof, "commit": value.commit, "source": pin["source"], "tree": tree, "files": files}

    @staticmethod
    def _profile_id(profile):
        return hashlib.sha256(profile.model_dump_json(exclude_none=True).encode()).hexdigest() if profile else "restricted-v1"

    def _approved_chain(self, db, pin, current_id):
        chain = []
        with self.workspace.adoptions._connect() as ledger:
            row = ledger.execute("SELECT rowid,* FROM adoption WHERE id=? AND status='adopted'", (current_id,)).fetchone()
            while row:
                if not db.execute("SELECT 1 FROM full_checks WHERE candidate_id=? AND commit_id=? "
                                  "AND base=? AND candidate=?", (row["id"], pin["commit_id"], row["base"],
                                                                 row["candidate"])).fetchone():
                    break
                chain.append(json.loads(row["changes"]))
                if row["source_before"] == pin["base"]:
                    changes = {}
                    for batch in reversed(chain):
                        for path, before, after, _mode in batch:
                            original, expected = changes.get(path, (before, before))
                            if expected != before:
                                raise ExecutionError("conflict", "The adoption journal contains a discontinuous edit")
                            changes[path] = (original, after)
                    return {path: pair for path, pair in changes.items() if pair[0] != pair[1]}
                row = ledger.execute("SELECT rowid,* FROM adoption WHERE rowid<? AND source_after=? "
                                     "AND status='adopted' ORDER BY rowid DESC LIMIT 1",
                                     (row["rowid"], row["source_before"])).fetchone()
        raise ExecutionError("conflict", "The adoption history does not reach the original Git projection")

    def candidate_tree(self, db, directory, pin, files):
        rows = db.execute("SELECT path, mode, oid FROM files")
        entries = {path: (mode, oid) for path, mode, oid in rows}
        if _tree_hash(entries) != _git(directory, ("rev-parse", pin["commit_id"] + "^{tree}"),
                                      128, self.deadline, self.cancel).decode().strip():
            raise ExecutionError("conflict", "Indexed paths cannot reproduce the original Git tree")
        for item in files:
            entries[item["path"]] = (item["mode"], _object_hash("blob", item["content"].encode()))
        return _tree_hash(entries)


def _object_hash(kind, data):
    return hashlib.sha1(kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).hexdigest()


def _tree_hash(entries):
    directories = {}
    for path, entry in entries.items():
        parts = path.split("/")
        folder = directories
        for name in parts[:-1]:
            folder = folder.setdefault(name, {})
            if not isinstance(folder, dict):
                raise ExecutionError("conflict", "A candidate path conflicts with a Git file")
        if parts[-1] in folder:
            raise ExecutionError("conflict", "A candidate file conflicts with a Git directory")
        folder[parts[-1]] = entry

    def encode_tree(folder):
        objects = []
        for name, value in folder.items():
            encoded = name.encode("utf-8")
            is_directory = isinstance(value, dict)
            mode, oid = ("40000", encode_tree(value)) if is_directory else value
            record = mode.encode() + b" " + encoded + b"\0" + bytes.fromhex(oid)
            objects.append((encoded + (b"/" if is_directory else b""), record))
        return _object_hash("tree", b"".join(record for _, record in sorted(objects)))

    return encode_tree(directories)


class CheckoutSandbox:
    """Supply the entire immutable tree to the project's existing command and result grader."""

    def __init__(self, checkout, sandbox):
        self.checkout = checkout
        self.sandbox = sandbox
        self.receipt = None
        self.candidate = None

    def select_candidate(self, candidate):
        self.candidate = candidate

    def verify_framework(self, behavior, candidate):
        self.receipt = self.checkout.registered_check(self.sandbox, self.checkout.context()["commit"],
                                                      candidate=candidate, behavior=behavior)
        info = self.receipt
        checks = info["protected"]
        count = info["tests_run"] or 0
        ok = info["ok"]
        return {"ok": ok, "source_sha256": fingerprint(candidate),
                "tests": {"run": count, "failures": 0 if ok else 1, "errors": 0, "skipped": 0,
                          "expected_failures": 0, "unexpected_successes": 0},
                "declared_cases": info["expected_tests"], "argv": ["checkout.run", info["command"]],
                "exit_code": 0 if ok else 1, "duration_ms": info["duration_ms"] + info["protected_duration_ms"],
                "failure_tests": [], "failure_details": [], "diagnostic": "passed" if ok else
                "protected_behavior_failed" if not checks["passed"] else "tests_failed"}

    def run(self, files, argv, **kwargs):
        return self._run(files, argv, False, kwargs)

    def run_development(self, files, argv, **kwargs):
        return self._run(files, argv, True, kwargs)

    def _run(self, files, argv, development, kwargs):
        from .repository_edits import eligible_source_path
        files = dict(files)
        adapter = getattr(self.sandbox, "run_checkout", None)
        if adapter is None:
            raise ExecutionError("checks_unavailable", "Pinned checkouts require the complete-tree sandbox adapter")
        with self.checkout._connect() as db:
            pin = db.execute("SELECT * FROM pin").fetchone()
            if (not pin or not pin["ready"] or pin["omitted"] or pin["file_count"] > MAX_JOB_FILES
                    or pin["byte_count"] > MAX_JOB_BYTES):
                raise ExecutionError("checks_unavailable", "This full tree exceeds the qualified checkout job profile")
            if self.checkout.registered_profile(pin) is not None:
                if self.candidate is None:
                    raise ExecutionError("checks_unavailable", "The full checkout check needs the exact candidate")
                # The focused verifier keeps its protected test layout. The separately registered
                # command runs from the pinned full tree before issuing a verification ticket.
                focused = self.sandbox.run_development if development else self.sandbox.run
                result = focused(files, argv, **kwargs)
                if self.receipt is None:
                    self.receipt = self.checkout.registered_check(self.sandbox, pin["commit_id"], candidate=self.candidate)
                complete = self.receipt
                if not complete["ok"]:
                    from .sandbox import SandboxResult
                    return SandboxResult(1, "", "Registered complete-tree check failed", {}, complete["duration_ms"])
                return result
            rows = db.execute("SELECT * FROM files ORDER BY path").fetchall()
            projection = set(json.loads(pin["projection"]))
            baseline = self.checkout.workspace.snapshot()
            if set(baseline) - projection - set(files):
                raise ExecutionError("conflict", "An additional managed file is outside the checked projection")
            directory = self.checkout._directory(pin["source"])
            tail = []
            for row in rows:
                path = row["path"]
                if path in files:
                    if path not in projection:
                        raise ExecutionError("conflict", "A proposed file overlaps an unselected Git path")
                    continue
                # Test discovery, imports and configuration must originate in the reviewed projection.
                # Restoring omitted executable files could shadow the framework or change collected cases.
                passive_python = not development and path.endswith(".py") and path not in projection and eligible_source_path(path)
                if not passive_python and (Path(path).suffix.lower() not in ASSET_EXTENSIONS or row["mode"] != "100644"
                        or path.startswith(("tests/", "test/")) or Path(path).name.startswith("test")):
                    if path not in projection:
                        raise ExecutionError("checks_unavailable", "Include all code, tests and configuration in the projection")
                    if path.endswith((".py", ".js", ".cjs", ".mjs", ".ts", ".tsx", ".jsx")):
                        raise ExecutionError("checks_unavailable", "The selected verifier did not cover all project code")
                if row["size"] > MAX_BLOB:
                    raise ExecutionError("limit", "A full-tree file exceeds the job blob limit")
                # The primary workspace can receive normal operator edits; never substitute stale bytes.
                if path in baseline:
                    files[path] = baseline[path]
                else:
                    tail.append(row)
            if len(files) + len(tail) > MAX_JOB_FILES or (
                    sum(map(len, files.values())) + sum(row["size"] for row in tail) > MAX_JOB_BYTES):
                raise ExecutionError("limit", "The full candidate exceeds the job limit")
            result = adapter(files, argv, batches=self._batches(directory, tail), development=development, **kwargs)
            entries = {row["path"]: (row["mode"], row["oid"]) for row in rows}
            for path, data in (self.candidate or {}).items():
                mode = entries[path][0] if path in entries else "100644"
                entries[path] = (mode, _object_hash("blob", data))
            self.receipt = {"commit": pin["commit_id"], "scope": "full_tree", "tree": _tree_hash(entries),
                            "profile_id": self.checkout._profile_id(None),
                            "files": len(files) + len(tail), "source": pin["source"]}
            return result

    def _batches(self, directory, rows, *, validate_modules=True):
        pending = []
        size = 0
        for row in rows:
            if pending and (len(pending) >= 160 or size + row["size"] > MAX_BLOB):
                yield self._read_batch(directory, pending, validate_modules)
                pending, size = [], 0
            pending.append(row)
            size += row["size"]
        if pending:
            yield self._read_batch(directory, pending, validate_modules)

    def _read_batch(self, directory, rows, validate_modules):
        from io import BytesIO
        identities = b"".join(row["oid"].encode() + b"\n" for row in rows)
        data = _git(directory, ("cat-file", "--batch"), MAX_BLOB + 32_768, self.checkout.deadline,
                    self.checkout.cancel, stdin=identities)
        with BytesIO(data) as stream:
            files = {}
            for row in rows:
                header = stream.readline(128).split()
                content = stream.read(row["size"])
                if (header != [row["oid"].encode(), b"blob", str(row["size"]).encode()]
                        or _object_hash("blob", content) != row["oid"] or stream.read(1) != b"\n"):
                    raise ExecutionError("conflict", "The full-tree batch differs from its Git manifest")
                if validate_modules and row["path"].endswith(".py"):
                    # A cold source module may contain only ordinary, statically checked
                    # leaf functions/constants. Unsupported imports or side effects block the job.
                    from .repository_edits import visible_sources
                    if row["path"] not in visible_sources({row["path"]: content}):
                        raise ExecutionError("checks_unavailable", "An unselected Python module requires a reviewed projection")
                files[row["path"]] = content
            if stream.read(1):
                raise ExecutionError("conflict", "Unexpected data in the Git batch")
            return files
