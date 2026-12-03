"""Inspect a submitted SQLite file in an OCI job containing no candidate code."""

import json
from pathlib import Path
import re
import sqlite3
from time import monotonic


_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,31}")


def quote(identifier):
    if type(identifier) is not str or not _IDENTIFIER.fullmatch(identifier):
        raise ValueError("Invalid evaluator SQLite identifier")
    return '"' + identifier + '"'


def inspect_database(path, selectors):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        started = monotonic()
        db.set_progress_handler(lambda: int(monotonic() - started > .25), 1000)
        observations = {}
        for table, selector in selectors.items():
            schema = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
            if not schema or not schema[0] or not re.match(r"CREATE\s+TABLE\s", schema[0], re.IGNORECASE):
                raise ValueError("A requested physical table is missing")
            names = selector["columns"]
            actual = {row[1] for row in db.execute(f"PRAGMA table_info({quote(table)})")}
            if not set(names) <= actual:
                raise ValueError("A requested column is missing")
            columns = ", ".join(quote(name) for name in names)
            cursor = db.execute(f"SELECT {columns} FROM {quote(table)} ORDER BY 1 LIMIT ?", (selector["limit"],))
            result = {"rows": [list(row) for row in cursor]}
            if selector["foreign_key"]:
                result["foreign_keys"] = [list(row[2:5]) for row in db.execute(f"PRAGMA foreign_key_list({quote(table)})")]
            observations[table] = result
        return observations


def main():
    selectors = json.loads(Path("selectors.json").read_text())
    try:
        observations = inspect_database(Path("state.sqlite"), selectors)
        result = json.dumps(observations, ensure_ascii=False, allow_nan=False)
    except (sqlite3.Error, TypeError, ValueError, UnicodeError):
        raise SystemExit(1) from None
    print(result)


if __name__ == "__main__":
    main()
