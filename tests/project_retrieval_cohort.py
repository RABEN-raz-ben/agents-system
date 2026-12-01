"""Grade bilingual retrieval through the authenticated project memory HTTP API."""

import argparse
import asyncio
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import platform
import secrets
from statistics import median
import sys
from tempfile import TemporaryDirectory
import time

import httpx

from backend.app import create_app
from scripts.validation_evidence import revision, write_receipt


FIXTURE = Path(__file__).parent / "fixtures" / "project_bilingual_v1.json"
LOCK = "b417c20c74bb7e69a15629c31d178e1c7c002fc36827135fb6932e0a25d133f8"
MEMORY = "/api/projects/atlas/memory"
FOREIGN = "/api/projects/lima/memory"


async def seed(api, records):
    for name in ("atlas", "lima"):
        (await api.post("/api/projects", json={"id": name, "title": name})).raise_for_status()

    expected = []
    for group, direction, title, content, query in records:
        note = {"title": title, "category": "decision", "content": content, "model_context": True}
        created = (await api.post(MEMORY, json=note)).raise_for_status().json()
        # A different project's document matches the query verbatim. It must never participate.
        foreign = dict(note, title=query, content="private-lima-canary")
        (await api.post(FOREIGN, json=foreign)).raise_for_status()
        expected.append((group, direction, title, content, query, created["id"]))
    return expected


async def evaluate(api, corpus):
    expected = await seed(api, corpus["records"])
    identifiers = {row[-1] for row in expected}
    methods = Counter()
    latency = []

    async def search(query):
        start = time.perf_counter_ns()
        params = {"q": query, "status": "active", "rerank": "true", "limit": 3}
        response = (await api.get(MEMORY, params=params)).raise_for_status()
        latency.append((time.perf_counter_ns() - start) / 1e6)
        payload = response.json()
        methods[payload["method"]] += 1
        if "private-lima-canary" in response.text or any(hit["id"] not in identifiers for hit in payload["items"]):
            raise AssertionError("Cross-project record disclosed")
        return payload["items"]

    directions = {name: {"queries": 0, "top1": 0, "top3": 0} for name in corpus["directions"]}
    topics = Counter()
    same_language = 0
    for group, direction, title, content, query, identifier in expected:
        hits = await search(query)
        ids = [hit["id"] for hit in hits]
        counts = directions[direction]
        counts["queries"] += 1
        if identifier in ids:
            matched = hits[ids.index(identifier)]
            if matched["revision"] != 1 or not matched["excerpt"] or matched["excerpt"] not in content:
                raise AssertionError("Ranked document lacks matching source text and revision")
            counts["top3"] += 1
            counts["top1"] += ids[0] == identifier
            topics[group] += 1
        control = await search(title)
        same_language += bool(control and control[0]["id"] == identifier)

    empty = 0
    for query in corpus["absent"]:
        empty += not await search(query)
    passed = (
        sum(topics.values()) >= len(expected) * corpus["recall_at_3_min"]
        and all(d["top3"] >= d["queries"] * corpus["direction_min"] for d in directions.values())
        and same_language == len(expected)
        and empty == len(corpus["absent"])
    )
    return {
        "workload": corpus["cohort"], "fixture_sha256": LOCK, "queries": len(expected), "directions": directions,
        "top3_by_topic": {key: topics[key] for key in sorted({row[0] for row in expected})},
        "same_language_top1": same_language, "no_answer_correct": empty, "no_answer_cases": len(corpus["absent"]),
        "methods": dict(methods), "p50_ms": round(median(latency), 3),
        "p95_ms": round(sorted(latency)[ceil(0.95 * len(latency)) - 1], 3),
        "status": "VERIFIED" if passed else "FAILED",
    }


async def score(fixture=FIXTURE):
    raw = fixture.read_bytes()
    if sha256(raw).hexdigest() != LOCK:
        raise ValueError("Cross-language fixture changed")
    with TemporaryDirectory() as state:
        keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        app = create_app({**keys, "DATA_DIR": state, "MODEL_PROVIDER": "mock", "RELAY_AUTOMATIONS_DISABLED": "1"})
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://relay.test",
            headers={"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]},
        ) as api:
            return await evaluate(api, json.loads(raw))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("Use a fresh receipt path")
    sha, dirty = revision()
    started = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        result = asyncio.run(score())
    except (AssertionError, ValueError, OSError, KeyError, httpx.HTTPError) as error:
        result = {"status": "FAILED", "reason": type(error).__name__, "fixture_sha256": LOCK}
    end_sha, dirty_after = revision()
    if end_sha != sha or not dirty and dirty_after:
        result.update(status="FAILED", reason="checkout_changed")
    command = ["python", "-m", "tests.project_retrieval_cohort", "--output", str(args.output)]
    if __spec__ is None:
        # Historical checkouts do not contain this assessor. Resolve their APIs via the explicit import path.
        command = ["python", str(Path(sys.argv[0]).resolve()), "--output", str(args.output)]
        if os.environ.get("PYTHONPATH"):
            from scripts.validation_evidence import ROOT
            command = ["env", "PYTHONPATH=" + str(ROOT), *command]
    result.update(
        commit_sha=sha, dirty_before=dirty, dirty_after=dirty_after, started_utc=started,
        environment={"system": platform.system(), "architecture": platform.machine(), "python": platform.python_version()},
        provider="no embeddings or inference",
        command=command,
    )
    write_receipt(args.output, result)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
