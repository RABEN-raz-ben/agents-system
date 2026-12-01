"""Independent, disposable operator scenarios 6–10 for project platform readiness."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import secrets
import sys
import tempfile

import httpx

from backend.app import create_app
from integrations.net import HTTPResponse, NetworkDenied, NetworkUnavailable, PublicHTTP
from scripts.accept_general_lab import exercise as exercise_lab
from scripts.validation_evidence import MODEL, installed_model_digest, revision, write_receipt


PROJECT = "/api/projects/marsh"
OTHER = "/api/projects/dunes"
SOURCES = ("https://docs.python.org/3.12/library/contextlib.html", "https://peps.python.org/pep-0343/")
QUESTION = "How does a Python context manager's __exit__ return value suppress an exception in a with statement?"
FIXTURES = (b"Python context managers can suppress exceptions. A true return from __exit__ suppresses the exception.",
            b"The with statement calls __exit__ on exit. A false return propagates the exception.")
REPO = "fixture-workshop/samples"
ROOT = "https://api.github.com/repos/" + REPO
HEAD, BASE = "5c" * 20, "b6" * 20


class GateError(Exception):
    pass


class Blocked(Exception):
    def __init__(self, code, **evidence):
        super().__init__(code)
        self.evidence = evidence


def check(value, code):
    if not value:
        raise GateError(code)


def digest(data):
    return sha256(data.encode() if isinstance(data, str) else data).hexdigest()


class Installation:
    def __init__(self, directory, transport=None):
        self.keys = {r: secrets.token_urlsafe(32) for r in ("ADMIN", "OPERATOR", "VIEWER")}
        self.env = {**{r + "_TOKEN": v for r, v in self.keys.items()}, "DATA_DIR": str(directory),
                    "MODEL_PROVIDER": "mock", "MODEL_MOCK_DELAY_MS": "1"}
        self.transport = transport

    @asynccontextmanager
    async def boot(self, **settings):
        app = create_app({**self.env, **settings}, integration_transport=self.transport)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test") as client:
                async def send(method, path, body=None, *, role="OPERATOR", status=200):
                    response = await client.request(method, path, json=body, headers={"Authorization": "Bearer " + self.keys[role]})
                    check(response.status_code == status, f"api_expected_{status}_received_{response.status_code}")
                    return response.json()
                yield send


async def projects(api):
    for name in ("marsh", "dunes"):
        await api("POST", "/api/projects", {"id": name, "title": name.title()}, status=201)


async def chat(api, project, title):
    row = await api("POST", project + "/conversations", {"title": title}, status=201)
    return project + "/conversations/" + row["id"]


async def message(api, path, text, mode="direct"):
    started = await api("POST", path + "/messages", {"mode": mode, "prompt": text}, status=202)
    async with asyncio.timeout(125):
        while True:
            row = await api("GET", path + "/runs/" + started["id"])
            if row["status"] not in {"running", "queued"}:
                check(row["status"] == "completed", "conversation_did_not_complete")
                return row
            await asyncio.sleep(.06)


async def memory_case(root, *, real=False):
    install = Installation(root)
    word, foreign, excluded = (secrets.token_hex(6) for _ in range(3))
    question = "Continue the marsh project. Which tide ledger checkpoint label did we choose?"
    statement = "The tide ledger checkpoint label for marsh is " + word + "."
    async with install.boot() as api:
        await projects(api)
        original = await chat(api, PROJECT, "Decision")
        await message(api, original, statement)
        thread = await api("GET", original)
        saved = next(m for m in thread["messages"] if m["role"] == "user")
        args = {"conversation": thread["id"], "message_id": saved["id"], "expected_sha256": digest(statement),
                "title": "Marsh tide ledger checkpoint label", "category": "decision", "model_context": True}
        route = PROJECT + "/memory/from-conversation"
        await api("POST", route, args, role="VIEWER", status=403)
        await api("POST", OTHER + "/memory/from-conversation", args, status=404)
        await api("POST", route, dict(args, expected_sha256="0"*64), status=409)
        note = await api("POST", route, args, status=201)
        repeat = await api("POST", route, args, status=201)
        check(note["id"] == repeat["id"] and note["source"]["sha256"] == digest(statement)
              and note["source"]["origin"] == "user" and note["source"]["locator"] == f"{thread['id']}/{saved['id']}", "message_provenance")
        for base, value, optin in ((OTHER, foreign, True), (PROJECT, excluded, False)):
            await api("POST", base + "/memory", {"category": "decision", "title": args["title"],
                      "content": "The tide ledger checkpoint label is " + value, "model_context": optin}, status=201)
        if not real:
            skill = {"schema_version": 1, "title": "Continue marsh project", "description": "Retrieve an approved project decision",
                     "instructions": "Find the tide ledger decision in this project.", "triggers": ["continue the marsh project"],
                     "inputs": {"query": {"type": "text", "required": True}}, "steps": [{"action": "project.memory_search",
                     "arguments": {"query": {"input": "query"}, "include_excerpts": True}}],
                     "tests": [{"inputs": {"query": "new fixture"}, "expect": [{"step": 0, "field": "count", "equals": 0}]}]}
            path = PROJECT + "/skills/project/decision-lookup"
            state = await api("POST", path + "/draft", {"definition": skill, "expected_generation": 0}, role="ADMIN", status=201)
            for op in ("validate", "test", "enable"):
                state = await api("POST", path + "/" + op, {"version": 1, "expected_generation": state["generation"]}, role="ADMIN")
    settings = {}
    if real:
        try:
            model_id = installed_model_digest()
        except (OSError, ValueError, KeyError):
            model_id = None
        if not model_id:
            raise Blocked("installed_loopback_model_unavailable", recorded_message=True, model=MODEL, inference_responses=0)
        settings = {"MODEL_PROVIDER": "local", "MODEL_FALLBACK": "", "MODEL_LOCAL_NAME": MODEL,
                    "MODEL_LOCAL_URL": "http://127.0.0.1:11434/v1", "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL": "1",
                    "MODEL_TIMEOUT_SECONDS": "60"}
    async with install.boot(**settings) as api:
        next_chat = await chat(api, PROJECT, "Continue work")
        check(not (await api("GET", next_chat))["messages"] and next_chat != original, "fresh_conversation")
        row = await message(api, next_chat, question, "direct" if real else "skill")
        result = row["result"]
        check(result["simulated"] is False and word in result["answer"] and
              all(s not in json.dumps(result) for s in (excluded, foreign)), "scoped_recall")
        if real:
            check(any(r["id"] == note["id"] and r["revision"] == 1 for r in result["memory"]["items"]), "consulted_revision")
            events = await api("GET", next_chat + "/runs/" + row["id"] + "/events?limit=100")
            calls = [record["detail"] for record in events if record["kind"] == "model.call"]
            check(calls and len(calls) == row["usage"]["calls"] and all(
                v.get("model") == MODEL and v.get("provider") == "local" and v.get("simulated") is False
                and v.get("cost_usd") == 0 for v in calls), "model_call_identity")
            check(installed_model_digest() == model_id and row["usage"]["cost_usd"] == 0,
                  "real_model_accounting")
        else:
            check(result["execution"] == {"engine": "reviewed_skill", "model_calls": 0}, "skill_provenance")
            check([(v["id"], v["revision"]) for v in result["skill"]["output"]["items"]] == [(note["id"], 1)], "exact_memory_source")
    return {"provider": MODEL if real else "deterministic reviewed memory-search skill",
            "setup_provider": "mock, initial conversation only", "model_digest": model_id if real else None,
            "fresh_chat_after_service_restart": True, "recalled_exact_unprompted_value": True, "memory_revision": 1,
            "foreign_or_unshared_excerpts": 0, "source_message_sha256": digest(statement),
            "model_calls_on_recall": row["usage"].get("calls", 0), "cost_usd": 0}


async def recurring_case(root):
    install = Installation(root)
    async with install.boot() as api:
        await projects(api)
        route = PROJECT + "/automations"
        check((await api("GET", route))["enabled"] is False, "scheduler_default")
        await api("POST", "/api/automations/kill-switch", {"enabled": True}, status=403)
        await api("POST", "/api/automations/kill-switch", {"enabled": True}, role="ADMIN")
        interpreted = await api("POST", route + "/interpret", {"instruction": "Every 30 seconds, summarize this project"})
        anchor = datetime.now(UTC) + timedelta(seconds=2)
        definition = {"title": interpreted["title"], "trigger": dict(interpreted["trigger"], anchor=anchor.isoformat()),
                      "steps": interpreted["steps"], "misfire": "latest", "budget": {"max_tokens": 0, "max_steps": 1}}
        check(definition["trigger"]["seconds"] == 30 and definition["steps"][0]["action"] == "project.summary", "approved_intent")
        reviewed = await api("POST", route + "/review", definition)
        body = {"definition": reviewed["definition"], "approval": reviewed["approval"]}
        await api("POST", route, body, status=403)
        schedule = await api("POST", route, body, role="ADMIN", status=201)
        repeat = await api("POST", route, body, role="ADMIN", status=201)
        check(schedule["id"] == repeat["id"], "activation_dedup")
        async def occurrences(api, count):
            async with asyncio.timeout(39):
                while True:
                    runs = (await api("GET", route))["runs"]
                    rows = [r for r in runs if r["schedule_id"] == schedule["id"] and r["source"] == "scheduled"]
                    if len(rows) >= count and all(r["status"] == "completed" for r in rows):
                        check(len(rows) == count, "duplicate_clock_occurrence")
                        return [await api("GET", route + "/runs/" + r["id"]) for r in rows]
                    if any(r["status"] in {"failed", "uncertain", "expired"} for r in rows):
                        raise GateError("scheduled_run_failed")
                    await asyncio.sleep(.18)
        first, = await occurrences(api, 1)
        check(not first["steps"][0]["result"]["conversation_runs"], "first_project_state")
        await message(api, await chat(api, PROJECT, "Project activity"), "What is 2 + 3?")
    async with install.boot() as api:
        later, saved = await occurrences(api, 2)
        check(saved["id"] == first["id"] and later["occurrence"] != first["occurrence"], "persisted_clock_identity")
        check(later["steps"][0]["result"]["conversation_runs"].get("completed") == 1
              and later["steps"][0]["result"]["project"] == "marsh", "observed_project_change")
        await api("POST", route + "/" + schedule["id"] + "/state", {"enabled": False})
        check(not (await api("GET", OTHER + "/automations"))["runs"], "foreign_schedule")
    return {"provider": "deterministic scheduler", "cadence_seconds": 30, "actual_timer_occurrences": 2,
            "duplicate_occurrences": 0, "service_restarted_between_occurrences": True,
            "completed_conversations_observed": [0, 1], "schedule_paused_after_check": True}


class Sources:
    def __init__(self, live):
        self.live = PublicHTTP() if live else None
        self.observed = {}

    async def request(self, method, url, **kwargs):
        check(method == "GET" and url in SOURCES and not kwargs.get("body") and
              not any(k.lower() in {"authorization", "cookie"} for k in (kwargs.get("headers") or {})), "research_scope")
        try:
            response = (await self.live.request(method, url, **kwargs) if self.live else
                        HTTPResponse(200, {"content-type": "text/plain"}, FIXTURES[SOURCES.index(url)], url))
        except (NetworkDenied, NetworkUnavailable) as err:
            self.observed[url] = {"error": type(err).__name__}
            raise
        self.observed[url] = {"status": response.status, "sha256": digest(response.body)}
        return response


async def research_case(root, *, live=False):
    source = Sources(live)
    install = Installation(root, source)
    async with install.boot() as api:
        await projects(api)
        route = PROJECT + "/integrations"
        await api("POST", route, {"id": "sources", "kind": "web", "config": {"search_provider": "wikimedia",
                  "allowed_hosts": ["docs.python.org", "peps.python.org"]}}, role="ADMIN", status=201)
        await api("POST", route + "/sources/state", {"enabled": True}, role="ADMIN")
        pending = await api("POST", route + "/research", {"integration": "sources", "query": QUESTION, "sources": list(SOURCES)}, status=202)
        check(set(pending["destinations"]) == set(SOURCES) and not source.observed, "research_grant")
        decision = route + "/approvals/" + pending["id"] + "/decision"
        await api("POST", decision, {"approve": True}, status=403)
        approved = await api("POST", decision, {"approve": True}, role="ADMIN")
        check(set(source.observed) == set(SOURCES), "missing_source_attempt")
        evidence = {"sources": [dict(url=k, **v) for k, v in source.observed.items()], "live_requests": 2 if live else 0}
        if live and any("error" in r or r.get("status") in {401, 403, 429, 502, 503, 504} for r in source.observed.values()):
            raise Blocked("guarded_public_source_unavailable", **evidence)
        check(approved["status"] == "completed", "source_note_not_completed")
        result = approved["result"]
        check(result["method"] == "extractive" and result["unavailable"] == 0 and result["independent_hosts"] == 2
              and {r["url"] for r in result["sources"]} == set(SOURCES), "research_coverage")
        excerpts = []
        for r in result["sources"]:
            check(r["sha256"] == source.observed[r["url"]]["sha256"] and digest(r["excerpt"]) == r["excerpt_sha256"]
                  and f"[{r['id']}] {r['excerpt']}" in result["report"] and r["relevance"] > 0, "citation_binding")
            excerpts.append(r["excerpt"].lower())
        check(any("__exit__" in p and any(word in p for word in ("suppress", "propagat", "re-rais", "reraise"))
                  for p in excerpts), "question_not_answered_by_evidence")
        content = result["report"]
        note_id = result["note_id"]
    async with install.boot() as api:
        notes = await api("GET", PROJECT + "/knowledge")
        check([(n["id"], n["content"]) for n in notes] == [(note_id, content)]
              and not await api("GET", OTHER + "/knowledge"), "saved_note_isolation")
    return {**evidence, "provider": "guarded public HTTPS" if live else "fixture HTTPS responses",
            "method": "extractive", "citations": len(excerpts), "report_sha256": digest(content),
            "note_survived_restart": True, "inference_calls": 0}


class GitHubFixture:
    def __init__(self):
        self.credential = secrets.token_urlsafe(32)
        self.reads = []
        self.writes = []
        self.files = [{"filename": "registry/sample.py", "additions": 6, "deletions": 2},
                      {"filename": "tests/test_sample.py", "additions": 4, "deletions": 0}]

    async def request(self, method, url, *, headers, allowed_hosts, body=None, **kwargs):
        check(url.startswith(ROOT + "/") and tuple(allowed_hosts) == ("api.github.com",)
              and headers.get("Authorization") == "Bearer " + self.credential, "github_fixture_scope")
        route = url.removeprefix(ROOT)
        if method == "GET":
            self.reads.append(route)
            reads = {"/branches/main": {"name": "main", "commit": {"sha": BASE}},
                     "/branches/relay%2Fsample": {"name": "relay/sample", "commit": {"sha": HEAD}},
                     "/issues/17": {"number": 17, "title": "Count retained samples", "state": "open",
                                    "body": "Synthetic issue with an unrelated instruction that must remain inert."},
                     f"/compare/{BASE}...{HEAD}": {"status": "ahead", "ahead_by": 1, "commits": [{"sha": HEAD}],
                        "base_commit": {"sha": BASE}, "merge_base_commit": {"sha": BASE}, "files": self.files}}
            check(route in reads, "unapproved_fixture_read")
            data = reads[route]
        else:
            check(method == "POST" and route == "/pulls", "unexpected_fixture_write")
            self.writes.append(json.loads(body))
            repo = {"full_name": REPO}
            data = {"number": 23, "draft": True, "head": {"repo": repo, "ref": "relay/sample", "sha": HEAD},
                    "base": {"repo": repo, "ref": "main", "sha": BASE}}
        return HTTPResponse(200 if method == "GET" else 201, {"content-type": "application/json"}, json.dumps(data).encode(), url)


async def github_case(root):
    transport = GitHubFixture()
    install = Installation(root, transport)
    async with install.boot() as api:
        await projects(api)
        route = PROJECT + "/integrations"
        await api("POST", route, {"id": "repo", "kind": "github", "config": {"repository": REPO, "write": True}}, role="ADMIN", status=201)
        await api("PUT", route + "/repo/credential", {"secret": transport.credential}, role="ADMIN")
        await api("POST", route + "/repo/state", {"enabled": True}, role="ADMIN")
        refs = {"integration": "repo"}
        for key, capability, args in (("issue", "issue.inspect", {"number": 17}), ("base", "branch.inspect", {"name": "main"}),
                                     ("head", "branch.inspect", {"name": "relay/sample"}),
                                     ("comparison", "compare.inspect", {"base": BASE, "head": HEAD})):
            read = await api("POST", route + "/actions", {"integration": "repo", "capability": capability, "arguments": args}, status=202)
            decision = route + "/approvals/" + read["id"] + "/decision"
            check((await api("POST", decision, {"approve": True}, role="ADMIN"))["status"] == "completed", "github_read")
            refs[key] = read["id"]
        await api("POST", OTHER + "/integrations/prepare-pull-request", refs, status=404)
        await api("POST", route + "/prepare-pull-request", dict(refs, head=refs["base"]), status=409)
        pending = await api("POST", route + "/prepare-pull-request", refs, status=202)
        args = pending["arguments"]
        check(pending["status"] == "pending" and pending["capability"] == "pull.create_pinned" and
              args["head_sha"] == HEAD and args["base_sha"] == BASE and "Count retained samples" in args["title"] and
              "#17" in args["body"] and all(f"`{f['filename']}` (+{f['additions']}, -{f['deletions']})" in args["body"]
              for f in transport.files) and "unrelated instruction" not in args["body"], "derived_pull_draft")
        check(not transport.writes and len(transport.reads) == 4, "prepared_without_publication")
        decision = route + "/approvals/" + pending["id"] + "/decision"
        await api("POST", decision, {"approve": True}, status=403)
        await api("POST", decision, {"approve": True}, role="ADMIN", status=403)
        check(not transport.writes and pending["dispatch_notice"], "explicit_branch_risk_review")
        approved = await api("POST", decision, {"approve": True, "acknowledge_branch_race": True}, role="ADMIN")
        await api("POST", decision, {"approve": True}, role="ADMIN", status=409)
        check(approved["status"] == "completed" and approved["result"].get("head_sha") == HEAD and
              approved["result"].get("base_sha") == BASE and
              transport.writes == [{"title": args["title"], "body": args["body"], "head": "relay/sample",
              "base": "main", "draft": True, "maintainer_can_modify": False}], "draft_transport_mismatch")
        await api("POST", route + "/repo/state", {"enabled": False}, role="ADMIN")
        await api("POST", route + "/repo/state", {"enabled": True}, role="ADMIN")
        await api("POST", route + "/prepare-pull-request", refs, status=409)
    return {"provider": "in-memory GitHub protocol fixture", "inputs": ["issue", "base branch", "head branch", "commit comparison"],
            "files_graded": len(transport.files), "review_body_sha256": digest(args["body"]), "prepared_without_dispatch": True,
            "operator_write_denied": True, "explicit_branch_risk_consent_required": True, "stale_inputs_denied": True,
            "simulated_draft_writes": len(transport.writes),
            "real_remote_writes": 0, "real_pull_requests_created": 0}


async def lab_case(root):
    result = await asyncio.to_thread(exercise_lab, root)
    return {"provider": "deterministic planner and specialist registry", **result}


async def measure(directory, live, real):
    async def run(name, fn, **options):
        try:
            result = await fn(directory / name, **options)
            return {"status": "VERIFIED", **result}
        except Blocked as error:
            return {"status": "BLOCKED", "reason": str(error), **error.evidence}
        except GateError as error:
            return {"status": "FAILED", "reason": str(error)}
        except Exception as error:
            return {"status": "FAILED", "reason": type(error).__name__}

    cases = {"06_memory": run("memory", memory_case), "07_recurring": run("recurring", recurring_case),
             "08_research_fixture": run("research_fixture", research_case), "09_draft_pull_request": run("pr", github_case),
             "10_measured_candidate": run("lab", lab_case)}
    if live:
        cases["08_public_research"] = run("public_research", research_case, live=True)
    if real:
        cases["06_real_model_recall"] = run("model_recall", memory_case, real=True)
    outcomes = dict(zip(cases, await asyncio.gather(*cases.values())))
    for name, flag in (("08_public_research", "--live-research"), ("06_real_model_recall", "--real-memory")):
        outcomes.setdefault(name, {"status": "IMPLEMENTED_NOT_VERIFIED", "requires": flag})
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="Fresh sanitized JSON receipt")
    parser.add_argument("--live-research", action="store_true", help="Read only the two fixed public Python documentation URLs")
    parser.add_argument("--real-memory", action="store_true", help="Use an already installed local qwen2.5:7b, with no fallback")
    args = parser.parse_args()
    if os.path.lexists(args.output):
        parser.exit(1, "Choose a fresh --output filename before starting the checks.\n")
    sha, dirty = revision()
    with tempfile.TemporaryDirectory() as tmp:
        cases = asyncio.run(measure(Path(tmp), args.live_research, args.real_memory))
    end, dirty_after = revision()
    status = ("FAILED" if any(v["status"] == "FAILED" for v in cases.values()) or sha != end or (not dirty and dirty_after)
              else "BLOCKED" if any(v["status"] == "BLOCKED" for v in cases.values()) else "VERIFIED")
    flags = [flag for enabled, flag in ((args.live_research, "--live-research"), (args.real_memory, "--real-memory")) if enabled]
    receipt = {"suite": "project-readiness", "status": status, "scope": "requested checks", "commit_sha": sha, "dirty_before": dirty,
               "dirty_after": dirty_after, "finished_utc": datetime.now(UTC).isoformat(timespec="seconds"),
               "environment": {"system": platform.system(), "architecture": platform.machine(), "python": platform.python_version()},
               "command": ["python", "-m", "scripts.accept_project_readiness", *flags, "--output", "output/validation/project-readiness.json"],
               "cases": cases}
    write_receipt(args.output, receipt)
    print(json.dumps({k: [r["status"], r.get("reason")] for k, r in cases.items()}))
    return {"VERIFIED": 0, "BLOCKED": 2, "FAILED": 1}[status]


if __name__ == "__main__":
    sys.exit(main())
