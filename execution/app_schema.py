"""Trusted interpreter for a single data-described application in a dedicated SQLite database."""

from contextlib import contextmanager
import hashlib
import json
import re
import sqlite3


MAX_FIELDS = 16
MAX_OPTIONS = 32
MAX_CASES = 24
MAX_SPEC_BYTES = 32 * 1024
MAX_VALUE_BYTES = 2048
MAX_RECORD_BYTES = 8192
MAX_RECORDS = 2000
MAX_INTEGER = (1 << 53) - 1
IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,31}")
EMAIL = re.compile(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+")
TOP_KEYS = {"title", "locale", "resource", "singular", "plural", "fields", "search", "filters",
            "dashboard_group", "tests"}
MISSING = object()


class AppError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _bounded_json(value, limit, code):
    try:
        text = _json(value)
        if len(text.encode("utf-8")) <= limit:
            return text
    except (TypeError, ValueError, OverflowError, RecursionError):
        pass
    raise AppError(code, "Data exceeds the permitted JSON shape or byte limit")


def _bad_spec():
    raise AppError("invalid_spec", "Invalid application descriptor")


def _label(value):
    if (type(value) is not str or not value.strip() or value.strip() != value or len(value) > 100
            or not value.isprintable()):
        _bad_spec()
    return value


def _key(value):
    return type(value) is str and IDENTIFIER.fullmatch(value) and value != "id"


def _value(field, value):
    if value is None and not field["required"]:
        return None
    if field["type"] == "integer":
        if type(value) is int and abs(value) <= MAX_INTEGER:
            return value
    elif type(value) is str:
        try:
            size = len(value.encode("utf-8"))
        except UnicodeError:
            size = MAX_VALUE_BYTES + 1
        if size <= MAX_VALUE_BYTES and "\x00" not in value and value.strip():
            if field["type"] == "text":
                return value
            if field["type"] == "email" and EMAIL.fullmatch(value):
                return value
            if field["type"] == "choice" and value in field["options"]:
                return value
    raise AppError("invalid_record", "Field value fails its declared type or requirement")


def _field(field):
    if type(field) is not dict or not {"key", "label", "type", "required"} <= field.keys():
        _bad_spec()
    if (field.keys() - {"key", "label", "type", "required", "default", "options"} or not _key(field["key"])
            or type(field["required"]) is not bool or field["type"] not in ("text", "email", "integer", "choice")):
        _bad_spec()
    normalized = {"key": field["key"], "label": _label(field["label"]), "type": field["type"],
                  "required": field["required"]}
    if field["type"] == "choice":
        options = field.get("options")
        if type(options) is not list or not 1 <= len(options) <= MAX_OPTIONS:
            _bad_spec()
        normalized["options"] = [_label(option) for option in options]
        if len(set(options)) != len(options):
            _bad_spec()
    elif "options" in field:
        _bad_spec()
    if "default" in field:
        try:
            normalized["default"] = _value(normalized, field["default"])
        except AppError:
            _bad_spec()
    return normalized


def validate_spec(value):
    """Return an independent canonical v1 descriptor, suitable for storage or hashing."""
    if type(value) is not dict or value.keys() != TOP_KEYS:
        _bad_spec()
    _bounded_json(value, MAX_SPEC_BYTES, "invalid_spec")
    if value["locale"] not in ("en", "he") or not _key(value["resource"]):
        _bad_spec()
    spec = {name: _label(value[name]) for name in ("title", "singular", "plural")}
    spec.update(locale=value["locale"], resource=value["resource"])
    if type(value["fields"]) is not list or not 1 <= len(value["fields"]) <= MAX_FIELDS:
        _bad_spec()
    spec["fields"] = [_field(field) for field in value["fields"]]
    fields = {field["key"]: field for field in spec["fields"]}
    if len(fields) != len(spec["fields"]):
        _bad_spec()
    for projection in ("search", "filters"):
        keys = value[projection]
        if (type(keys) is not list or len(keys) > MAX_FIELDS or not all(_key(k) and k in fields for k in keys)
                or len(set(keys)) != len(keys)):
            _bad_spec()
        if projection == "search" and any(fields[k]["type"] == "integer" for k in keys):
            _bad_spec()
        spec[projection] = list(keys)
    group = value["dashboard_group"]
    if not _key(group) or group not in fields or fields[group]["type"] != "choice":
        _bad_spec()
    spec["dashboard_group"] = group
    tests = value["tests"]
    if type(tests) is not list or not 2 <= len(tests) <= MAX_CASES:
        _bad_spec()
    spec["tests"] = []
    names = set()
    for test in tests:
        if type(test) is not dict or test.keys() != {"name", "record", "valid"}:
            _bad_spec()
        name = _label(test["name"])
        record = test["record"]
        if (name in names or type(test["valid"]) is not bool or type(record) is not dict
                or len(record) > MAX_FIELDS + 1 or not all(type(key) is str and len(key) <= 40 for key in record)):
            _bad_spec()
        names.add(name)
        # Negative tests may intentionally specify invalid fields or types.
        cleaned = json.loads(_bounded_json(record, MAX_RECORD_BYTES, "invalid_spec"))
        spec["tests"].append({"name": name, "record": cleaned, "valid": test["valid"]})
    if {test["valid"] for test in tests} != {True, False}:
        _bad_spec()
    return spec


def _digest(spec):
    return hashlib.sha256(_json(spec).encode("utf-8")).hexdigest()


def revision(spec):
    return _digest(validate_spec(spec))


def _record(fields, record):
    if type(record) is not dict or record.keys() - {field["key"] for field in fields}:
        raise AppError("invalid_record", "Expected an object using only declared record fields")
    row = {f["key"]: _value(f, record.get(f["key"], f.get("default"))) for f in fields}
    _bounded_json(row, MAX_RECORD_BYTES, "invalid_record")
    return row


def _column(field):
    # Called only with validated lower-case identifiers. Prefixing reserves the primary key.
    return '"f_' + field["key"] + '"'


def _columns(fields):
    return ", ".join(_column(field) for field in fields)


@contextmanager
def _transaction(db, *, write=False):
    if db.in_transaction:
        raise AppError("conflict", "Application operations require an idle database connection")
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            db.commit()
        except BaseException:
            db.rollback()
            raise
    except sqlite3.OperationalError as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 255
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise AppError("conflict", "Application storage is busy") from None
        if code == sqlite3.SQLITE_FULL:
            raise AppError("limit", "Application storage is full") from None
        raise


def _installed(db):
    exists = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='app_definition'").fetchone()
    if exists is None:
        raise AppError("not_installed", "No application is installed in this database")
    row = db.execute("SELECT revision, spec FROM app_definition WHERE slot=1").fetchone()
    if row is None:
        raise AppError("conflict", "Application metadata is incomplete")
    try:
        spec = validate_spec(json.loads(row[1]))
    except (ValueError, TypeError, RecursionError):
        raise AppError("conflict", "Stored application metadata is invalid") from None
    if row[0] != _digest(spec):
        raise AppError("conflict", "Stored application revision does not match its descriptor")
    return row[0], spec


def _compatible(old, new):
    if (old["resource"] != new["resource"] or old["dashboard_group"] != new["dashboard_group"]
            or not set(old["search"]).issubset(new["search"]) or not set(old["filters"]).issubset(new["filters"])):
        return False
    updated = {field["key"]: field for field in new["fields"]}
    for previous in old["fields"]:
        field = updated.get(previous["key"])
        if (not field or previous["type"] != field["type"] or previous["required"] != field["required"]
                or previous.get("default", MISSING) != field.get("default", MISSING)
                or not set(previous.get("options", ())) <= set(field.get("options", ()))):
            return False
    tests = {test["name"]: _json(test) for test in new["tests"]}
    for test in old["tests"]:
        if tests.get(test["name"]) != _json(test):
            return False
        try:
            _record(new["fields"], test["record"])
        except AppError:
            valid = False
        else:
            valid = True
        if valid != test["valid"]:
            return False
    return True


def _create_table(db, table, fields):
    # Table names are two internal constants. Schema data supplies no SQL fragments.
    declarations = ["id INTEGER PRIMARY KEY AUTOINCREMENT"]
    for field in fields:
        kind = "INTEGER" if field["type"] == "integer" else "TEXT"
        nullability = " NOT NULL" if field["required"] else ""
        declarations.append(f"{_column(field)} {kind}{nullability}")
    db.execute(f"CREATE TABLE {table} ({', '.join(declarations)}) STRICT")


def _extend(db, old, new):
    previous = old["fields"]
    fields = new["fields"]
    if {f["key"] for f in previous} == {f["key"] for f in fields}:
        return
    highwater = db.execute("SELECT seq FROM sqlite_sequence WHERE name='app_records'").fetchone()
    _create_table(db, "app_records_next", fields)
    source = db.execute(f"SELECT id, {_columns(previous)} FROM app_records ORDER BY id")
    placeholders = ", ".join("?" for _ in range(len(fields) + 1))
    insert = f"INSERT INTO app_records_next(id, {_columns(fields)}) VALUES ({placeholders})"
    for row in source:
        preserved = {field["key"]: val for field, val in zip(previous, row[1:])}
        try:
            expanded = _record(fields, preserved)
        except AppError:
            raise AppError("conflict", "An existing record cannot satisfy the additive migration") from None
        db.execute(insert, (row[0], *expanded.values()))
    db.execute("DROP TABLE app_records")
    db.execute("ALTER TABLE app_records_next RENAME TO app_records")
    if highwater is not None:
        # Preserve the highest ID ever issued even if the last records were deleted.
        db.execute("DELETE FROM sqlite_sequence WHERE name='app_records'")
        db.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('app_records', ?)", (highwater[0],))


def migrate(connection, spec, expected_previous):
    """Compare and replace the descriptor and extend storage in one write transaction."""
    normalized = validate_spec(spec)
    target = _digest(normalized)
    if expected_previous is not None and (type(expected_previous) is not str
                                         or not re.fullmatch(r"[a-f0-9]{64}", expected_previous)):
        raise AppError("conflict", "Expected a full previous revision")
    with _transaction(connection, write=True):
        try:
            current, old = _installed(connection)
        except AppError as exc:
            if exc.code != "not_installed":
                raise
            current, old = None, None
        if current != expected_previous:
            raise AppError("conflict", "The installed application revision changed")
        if current == target:
            return target
        if old is None:
            if connection.execute("SELECT 1 FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' LIMIT 1").fetchone():
                raise AppError("conflict", "Installation requires an empty dedicated database")
            connection.execute("CREATE TABLE app_definition (slot INTEGER PRIMARY KEY CHECK(slot=1), "
                               "revision TEXT NOT NULL, spec TEXT NOT NULL) STRICT")
            _create_table(connection, "app_records", normalized["fields"])
            connection.execute("INSERT INTO app_definition VALUES (1, ?, ?)", (target, _json(normalized)))
        else:
            if not _compatible(old, normalized):
                raise AppError("conflict", "The migration would replace existing fields, choices or regression tests")
            _extend(connection, old, normalized)
            connection.execute("UPDATE app_definition SET revision=?, spec=? WHERE slot=1", (target, _json(normalized)))
    return target


def _identifier(value):
    if type(value) is not int or not 1 <= value <= MAX_INTEGER:
        raise AppError("invalid_record", "Expected a positive integer record ID")
    return value


def _read(db, fields, record_id):
    row = db.execute(f"SELECT id, {_columns(fields)} FROM app_records WHERE id=?", (_identifier(record_id),)).fetchone()
    if row is None:
        raise AppError("not_found", "No record has that ID")
    return {"id": row[0], **{field["key"]: val for field, val in zip(fields, row[1:])}}


class AppStore:
    """CRUD for the current installed revision. Every operation uses one database snapshot."""

    def __init__(self, connection):
        self.db = connection

    def spec(self):
        with _transaction(self.db):
            return _installed(self.db)[1]

    def create(self, record):
        with _transaction(self.db, write=True):
            fields = _installed(self.db)[1]["fields"]
            row = _record(fields, record)
            if self.db.execute("SELECT count(*) FROM app_records").fetchone()[0] >= MAX_RECORDS:
                raise AppError("limit", "Application record limit reached")
            sql = f"INSERT INTO app_records ({_columns(fields)}) VALUES ({', '.join('?' for _ in fields)})"
            record_id = self.db.execute(sql, tuple(row.values())).lastrowid
            return {"id": _identifier(record_id), **row}

    def get(self, record_id):
        with _transaction(self.db):
            return _read(self.db, _installed(self.db)[1]["fields"], record_id)

    def update(self, record_id, partial):
        with _transaction(self.db, write=True):
            fields = _installed(self.db)[1]["fields"]
            old = _read(self.db, fields, record_id)
            if type(partial) is not dict or not partial or "id" in partial:
                raise AppError("invalid_record", "Expected one or more editable fields")
            merged = dict(old)
            del merged["id"]
            row = _record(fields, merged | partial)
            assignments = ", ".join(f"{_column(f)}=?" for f in fields)
            self.db.execute(f"UPDATE app_records SET {assignments} WHERE id=?", (*row.values(), record_id))
            return {"id": record_id, **row}

    def delete(self, record_id):
        with _transaction(self.db, write=True):
            old = _read(self.db, _installed(self.db)[1]["fields"], record_id)
            self.db.execute("DELETE FROM app_records WHERE id=?", (record_id,))
            return old

    def list(self, search="", filters=None, limit=50, offset=0):
        if (type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= MAX_RECORDS
                or type(search) is not str or len(search) > 256 or "\x00" in search):
            raise AppError("invalid_record", "Invalid search or pagination")
        try:
            search.encode("utf-8")
        except UnicodeError:
            raise AppError("invalid_record", "Invalid search text") from None
        with _transaction(self.db):
            spec = _installed(self.db)[1]
            fields = {field["key"]: field for field in spec["fields"]}
            filters = {} if filters is None else filters
            if type(filters) is not dict or filters.keys() - set(spec["filters"]):
                raise AppError("invalid_record", "Filter is outside the application's declared fields")
            where, params = [], []
            if search:
                if not spec["search"]:
                    raise AppError("invalid_record", "Search is not configured")
                where.append("(" + " OR ".join(f"instr(lower({_column(fields[k])}), lower(?)) > 0"
                                               for k in spec["search"]) + ")")
                params.extend([search] * len(spec["search"]))
            for key, value in filters.items():
                field = fields[key]
                if field["type"] == "integer" and type(value) is str and re.fullmatch(r"-?(0|[1-9][0-9]{0,15})", value):
                    value = int(value)
                params.append(_value(field, value))
                where.append(_column(field) + " IS ?")
            suffix = " WHERE " + " AND ".join(where) if where else ""
            total = self.db.execute("SELECT count(*) FROM app_records" + suffix, params).fetchone()[0]
            query = f"SELECT id, {_columns(spec['fields'])} FROM app_records{suffix} ORDER BY id DESC LIMIT ? OFFSET ?"
            rows = self.db.execute(query, (*params, limit, offset))
            items = [dict(zip(("id", *fields), row)) for row in rows]
            return {"total": total, "items": items}

    def dashboard(self):
        with _transaction(self.db):
            spec = _installed(self.db)[1]
            field = next(f for f in spec["fields"] if f["key"] == spec["dashboard_group"])
            col = _column(field)
            counts = dict(self.db.execute(f"SELECT {col}, count(*) FROM app_records GROUP BY {col}"))
            values = [*field["options"]] if field["required"] else [*field["options"], None]
            return {"total": sum(counts.values()), "groups": [{"value": v, "count": counts.get(v, 0)} for v in values]}


def run_spec_tests(spec):
    """Execute the declared data cases against fresh, disposable SQLite storage."""
    normalized = validate_spec(spec)
    db = sqlite3.connect(":memory:")
    try:
        migrate(db, normalized, None)
        store = AppStore(db)
        cases = []
        for test in normalized["tests"]:
            try:
                row = store.create(test["record"])
            except AppError as exc:
                if exc.code != "invalid_record":
                    raise
                valid = False
            else:
                valid = True
                store.delete(row["id"])
            cases.append({"name": test["name"], "passed": valid == test["valid"]})
        passed = sum(case["passed"] for case in cases)
        return {"total": len(cases), "passed": passed, "failed": len(cases) - passed, "cases": cases}
    finally:
        db.close()
