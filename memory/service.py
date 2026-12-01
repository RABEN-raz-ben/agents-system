"""Project knowledge retrieval, repository synchronization and outcome evidence."""

import asyncio
import json
import logging
import re
import sqlite3

from execution.protocol import ExecutionError
from .hybrid import Hybrid
from .knowledge import Knowledge, clip

logger = logging.getLogger(__name__)
_SHA = re.compile(r"[a-f0-9]{64}")


class MemoryService:
    def __init__(self, store, env, broker):
        self.knowledge = Knowledge(store)
        self.hybrid = Hybrid.from_env(env, cache=self.knowledge)
        self.lexical = Hybrid.from_env({})
        self.broker = broker
        self._locks = tuple(asyncio.Lock() for _ in range(16))

    def capabilities(self):
        return {"embeddings": self.hybrid.available, "broker": self.broker is not None}

    async def find(self, project, query, *, category=None, trust=None, status=None, context=False, rerank=False):
        candidates = self.knowledge.candidates(
            project, query, context=context, category=category, trust=trust, status=status,
        )
        try:
            async with asyncio.timeout(4 if context else 10):
                return await self.hybrid.search(query, candidates, limit=24, rerank=rerank)
        except TimeoutError:
            lexical = await self.lexical.search(query, candidates, limit=24, rerank=rerank)
            return dict(lexical, method="lexical_fallback")

    async def evidence(self, project, goal, allowance):
        if allowance < 450:
            return {"method": "lexical", "items": []}
        search = await self.find(project, goal[:500], context=True, rerank=True)
        remaining = min(allowance, 2200)
        seen, items = set(), []
        for hit in search["items"]:
            if hit["id"] in seen:
                continue
            if len(items) == 4 or remaining < 240:
                break
            seen.add(hit["id"])
            try:
                live = self.knowledge.get(project, hit["id"])
            except KeyError:
                continue
            if (live["revision"] != hit["revision"] or live["status"] != "active"
                    or live["conflict"] or not live["model_context"]):
                continue
            reference = f"memory:{hit['id']}@{hit['revision']}"
            item = {key: hit[key] for key in ("id", "title", "revision", "category", "trust", "source", "score", "label")}
            item.update(reference=reference, excerpt="")
            overhead = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 2
            if remaining - overhead < 80:
                continue
            item["excerpt"] = clip(hit["excerpt"], min(520, (remaining - overhead) // 2))
            size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 2
            if size <= remaining:
                items.append(item)
                remaining -= size
        return {"method": search["method"], "items": items}

    def _lock(self, project):
        return self._locks[hash(project) % len(self._locks)]

    async def refresh_repository(self, project, model_context, actor):
        self.knowledge._project(project)
        async with self._lock(project):
            self.knowledge.mark_repository_dirty(project)
            return await self._scan(project, model_context, actor)

    async def _scan(self, project, model_context, actor, *, broker=None):
        broker = broker or self.broker
        if broker is None:
            raise ExecutionError("broker_unavailable", "The local execution broker is disabled")
        try:
            async with asyncio.timeout(25):
                return await self._read_repository(project, model_context, actor, broker)
        except TimeoutError:
            raise ExecutionError("index_timeout", "Repository indexing exceeded its deadline") from None

    async def _read_repository(self, project, model_context, actor, broker):
        indexed = self.knowledge.repository_rows(project)
        snapshot = await broker.call(project, "knowledge.scan")
        revision = snapshot["revision"]
        excluded = self.knowledge.repository_exclusions(project)
        manifest = {row["path"]: row["sha256"] for row in snapshot["files"] if row["path"] not in excluded}
        paths = [path for path, sha in manifest.items() if indexed.get(path) != sha]
        changed = {}
        for position in range(0, len(paths), 6):
            batch = paths[position:position + 6]
            response = await broker.call(project, "knowledge.scan", {"revision": revision, "paths": batch})
            received = {row["path"]: row for row in response["files"]}
            if response["revision"] != revision or set(received) != set(batch):
                raise ExecutionError("conflict", "The source changed during repository indexing")
            for path, row in received.items():
                if row["sha256"] != manifest[path]:
                    raise ExecutionError("conflict", "The source changed during repository indexing")
                changed[path] = row
        # Revalidate even when every indexed digest was unchanged.
        if (await broker.call(project, "knowledge.scan"))["revision"] != revision:
            raise ExecutionError("conflict", "The source changed during repository indexing")
        return self.knowledge.sync_repository(project, revision, manifest, changed,
                                              model_context=model_context, actor=actor)

    async def manage_source(self, project, operation, args, *, broker):
        async with self._lock(project):
            previous = self.knowledge.repository_state(project)
            if previous:
                self.knowledge.mark_repository_dirty(project)
            result = await broker.call(project, operation, args)
            if previous:
                try:
                    await self._scan(project, bool(previous["model_context"]), "runtime", broker=broker)
                except (ExecutionError, sqlite3.Error, ValueError, KeyError):
                    try:
                        self.knowledge.store.audit("runtime", "memory.repository_refresh_failed", {"project": project})
                    except sqlite3.Error:
                        logger.warning("Could not record failed memory index refresh for %s", project)
            return result

    def record_outcome(self, record, *, result=None, error=None):
        """Learn from verified broker evidence, never from self-reported success."""
        if record.get("strategy") != "engineering":
            return
        project, run_id = record["project"], record["id"]
        if result is not None:
            engineering, delivery = result.get("engineering") or {}, result.get("delivery") or {}
            browser, commands = engineering.get("browser") or {}, engineering.get("commands") or []
            fingerprint = delivery.get("source_sha256") or ""
            if (result.get("simulated") is not False or not _SHA.fullmatch(fingerprint)
                    or browser.get("passed") is not True or any(command.get("exit_code") != 0 for command in commands)):
                return
            checks = ", ".join(clip(" ".join(command["argv"]), 140) for command in commands[:12])
            sizes = ", ".join(str(view["width"]) for view in browser["viewports"][:3])
            self.knowledge.lesson(project, run_id, "solution", "Verified engineering delivery",
                                  f"Candidate {fingerprint} passed its isolated browser plan at widths {sizes}. "
                                  f"Successful commands: {checks or 'none required'}.", fingerprint)
            self.knowledge.lesson(project, run_id, "workflow", "Reusable engineering workflow",
                                  "Inspect the managed source revision. Propose changes on a candidate. "
                                  "Run the registered offline checks and the browser plan. "
                                  "Deliver the verified candidate with its artifact digest and review the evidence.",
                                  fingerprint)
        elif error and error.get("code") == "checks_failed":
            self.knowledge.lesson(project, run_id, "lesson", "Engineering verification blocked delivery",
                                  "The candidate exhausted bounded correction attempts after its sandbox checks failed. "
                                  "Inspect the original command and browser receipts before retrying. "
                                  "Record a smaller reproducible case and keep the same expected behavior.")
