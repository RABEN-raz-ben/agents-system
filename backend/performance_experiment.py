"""Fixed public microbenchmark of Relay's recent-runs query on disposable SQLite."""

import asyncio
from contextlib import closing
from statistics import median
import sqlite3
from time import monotonic, perf_counter_ns


ROWS, THREADS, SAMPLES, LIMIT = 4096, 37, 6, 12
INDEX = "conversation_runs_by_conversation"
QUERY = "SELECT sequence FROM conversation_runs {} WHERE conversation=? ORDER BY sequence DESC LIMIT ?"


async def compare_recent_runs():
    """Operate on synthetic integers only; project data and caller SQL never enter this process."""
    deadline = monotonic() + 1
    evidence = {"workload": "synthetic-recent-runs-v1", "sqlite": sqlite3.sqlite_version, "rows": ROWS,
                "threads": THREADS, "limit": LIMIT, "pairs": SAMPLES, "concurrency": 1,
                "deadline_ms": 1000, "input": 7, "status": "partial", "samples": []}
    args = (evidence["input"], LIMIT)
    expected = [seq for seq in range(ROWS, 0, -1) if seq % THREADS == args[0]][:LIMIT]
    queries = {"baseline": QUERY.format("NOT INDEXED"), "candidate": QUERY.format("INDEXED BY " + INDEX)}
    with closing(sqlite3.connect(":memory:")) as db:
        # A VM progress deadline also interrupts an individual query or index build.
        db.set_progress_handler(lambda: monotonic() >= deadline, 500)
        try:
            db.execute("CREATE TABLE conversation_runs (sequence INTEGER PRIMARY KEY, conversation INTEGER)")
            db.executemany("INSERT INTO conversation_runs VALUES (?, ?)", ((i, i % THREADS) for i in range(1, ROWS + 1)))
            db.execute(f"CREATE INDEX {INDEX} ON conversation_runs(conversation, sequence DESC)")
            db.commit()
            evidence["plans"] = {arm: [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query, args)]
                                 for arm, query in queries.items()}
            for pair in range(SAMPLES + 1):
                for arm in (list(queries) if pair % 2 == 0 else list(reversed(queries))):
                    await asyncio.sleep(0)
                    if monotonic() >= deadline:
                        return dict(evidence, reason="deadline")
                    start = perf_counter_ns()
                    actual = [row[0] for row in db.execute(queries[arm], args)]
                    elapsed = perf_counter_ns() - start
                    passed = actual == expected
                    evidence["samples"].append({"pair": pair, "phase": "first" if pair == 0 else "warm",
                                                "arm": arm, "elapsed_ns": elapsed, "correct": passed})
                    if not passed:
                        return dict(evidence, status="rejected", reason="wrong_rows")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                return dict(evidence, reason="deadline")
            raise
    return dict(evidence, status="measured", median_warm_ns={
        arm: median(row["elapsed_ns"] for row in evidence["samples"] if row["arm"] == arm and row["phase"] == "warm")
        for arm in queries}, scope="Synthetic indexed lookup and forced table scan on the same in-memory database. "
                                   "First observations share the populated database cache. No production speedup was measured.")
