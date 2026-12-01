"""Export only scored, completed review summaries from the protected lab ledger."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from automation.lab_reviews import MAX_BYTES, MAX_REVIEWS, read_reviews, validate_reviews

from .state import encoded


def export_reviews(ledger, path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Use an absolute regular path for the lab review export")
    if path.exists():
        read_reviews(path)
    items = []
    for run in ledger.history(limit=100):
        if run["kind"] != "improvement" or run["status"] != "completed":
            continue
        detail = ledger.inspect(run["id"])
        outcome = detail["result"]
        evidence = next(step["evidence"] for step in detail["checkpoints"] if step["step"] == "hypothesis")
        items.append({
            "experiment": run["id"], "created_at": run["created_at"], "recipe": evidence["proposal"]["recipe"],
            "state": "review" if outcome["verdict"] == "qualified_for_review" else "rejected",
            "baseline": outcome["baseline"]["correct"], "candidate": outcome["candidate"]["correct"],
            "cohort": outcome["baseline"]["cases"], "regressions": len(outcome["comparison"]["regressions"]),
        })
        if len(items) == MAX_REVIEWS:
            break
    raw = (encoded(validate_reviews({"version": 1, "items": items})) + "\n").encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Lab review export exceeds its byte limit")
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".relay-review-", delete=False) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), 0o640)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"items": len(items)}
