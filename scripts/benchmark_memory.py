"""Evaluate exact and hybrid retrieval on labeled English, Hebrew and cross-language cases."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from memory.hybrid import Hybrid

FIXTURE = Path(__file__).with_name("fixtures") / "knowledge_retrieval.json"


class FixtureCache:
    """Disposable benchmark cache containing only the public synthetic corpus."""

    def __init__(self):
        self.by_model = {}

    def load_embeddings(self, model_key, fingerprints):
        stored = self.by_model.get(model_key, {})
        return {key: stored[key] for key in fingerprints if key in stored}

    def save_embeddings(self, model_key, entries):
        self.by_model.setdefault(model_key, {}).update(entries)


def metrics(cases):
    count = len(cases)
    return {"cases": count, "top1": sum(row["rank"] == 1 for row in cases),
            "recall_at_3": sum(row["rank"] is not None for row in cases),
            "misses_with_results": sum(row["rank"] is None and bool(row["top3"]) for row in cases),
            "mrr_at_3": round(sum(1 / row["rank"] for row in cases if row["rank"]) / count, 3),
            "median_ms": round(median(row["elapsed_ms"] for row in cases), 2)}


async def measure(engine, dataset, *, rerank):
    docs = [{**row, "project": "public-fixture", "embedding_fingerprint": sha256(row["id"].encode()).hexdigest()}
            for row in dataset["documents"]]
    rows = []
    for query in dataset["queries"]:
        started = perf_counter()
        result = await engine.search(query["query"], docs, limit=3, rerank=rerank)
        elapsed = round((perf_counter() - started) * 1000, 2)
        actual = [hit["id"] for hit in result["items"]]
        rows.append({"id": query["id"], "group": query["group"], "expected": query["expected"],
                     "top3": actual, "rank": actual.index(query["expected"]) + 1 if query["expected"] in actual else None,
                     "method": result["method"], "embedded": result["embedded"], "degraded": result["degraded"],
                     "elapsed_ms": elapsed})
    groups = {group: metrics([case for case in rows if case["group"] == group])
              for group in sorted({case["group"] for case in rows})}
    return {"overall": metrics(rows), "groups": groups,
            "methods": dict(Counter(row["method"] for row in rows)), "queries": rows}


async def run(args):
    dataset = json.loads(args.fixture.read_text(encoding="utf-8"))
    if dataset.get("version") != 1:
        raise ValueError("Unsupported retrieval benchmark format")
    lexical = await measure(Hybrid(), dataset, rerank=False)
    result = {"fixture_version": dataset["version"], "documents": len(dataset["documents"]),
              "scores_are_fixture_specific": True, "lexical": lexical,
              "lexical_reranked": await measure(Hybrid(), dataset, rerank=True)}
    if args.model:
        semantic = Hybrid.from_env({"MEMORY_EMBED_MODEL": args.model, "MEMORY_EMBED_URL": args.url,
                                    "MEMORY_EMBED_TIMEOUT_SECONDS": str(args.timeout)}, cache=FixtureCache())
        result["embedding_model"] = args.model
        result["hybrid"] = await measure(semantic, dataset, rerank=False)
        result["hybrid_reranked"] = await measure(semantic, dataset, rerank=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    if args.require_hybrid and any(section["methods"] != {"hybrid": len(dataset["queries"])}
                                   for section in (result["hybrid"], result["hybrid_reranked"])):
        raise SystemExit("A requested local embedding benchmark fell back to lexical scoring")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--model", help="Already installed local Ollama model")
    parser.add_argument("--url", default="http://127.0.0.1:11434/api/embed")
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--require-hybrid", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.require_hybrid and not args.model:
        parser.error("--require-hybrid requires --model")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
