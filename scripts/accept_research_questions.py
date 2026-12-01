"""Evaluate an isolated checkout through Relay's conversation API. Never import a grader in the worker."""

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

# Allow only model configuration needed for the application under test. No operator tokens,
# vault, private store, execution socket, external key, evaluator criteria or reference URLs.
MODEL_KEYS = {
    "MODEL_PROVIDER", "MODEL_ROUTES", "MODEL_FALLBACK", "MODEL_LOCAL_URL", "MODEL_LOCAL_NAME",
    "MODEL_LOCAL_MODELS", "MODEL_LOCAL_CATALOG", "MODEL_LOCAL_REQUIRE_RESPONSE_MODEL",
    "MODEL_LOCAL_MAX_MEMORY_MIB", "MODEL_TIMEOUT_SECONDS", "MODEL_MOCK_DELAY_MS",
}
DIMENSIONS = ("correctness", "mandatory_constraints", "completeness", "freshness",
              "evidence_support", "unknowns")
PROJECT = "/api/projects/default"


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def selected_cases(path, selected, stamp):
    data = json.loads(path.read_text(encoding="utf-8"))
    seen = set()
    cases = []
    for row in data["cases"]:
        key, question = row["id"], row["question"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in seen:
            raise ValueError("Duplicate or invalid case ID")
        if not isinstance(question, str) or not 1 <= len(question) <= 4000:
            raise ValueError("Invalid question")
        seen.add(key)
        if not selected or key in selected:
            for marker in ("{timestamp}", "{as_of}"):
                question = question.replace(marker, stamp)
            cases.append((key, question.replace("{date}", stamp[:10])))
    if not cases or set(selected) - seen:
        raise ValueError("No cases matched or unknown case ID requested")
    return cases


def model_config(path):
    from scripts.config import read_env
    from models.settings import Settings

    values = read_env(path) if path else {}
    env = {key: os.environ.get(key, values.get(key, "")) for key in MODEL_KEYS if key in os.environ or key in values}
    settings = Settings.from_env(env)
    env.setdefault("MODEL_PROVIDER", settings.provider)
    env.setdefault("MODEL_LOCAL_NAME", settings.local_model)
    env.setdefault("MODEL_LOCAL_URL", settings.local_url)
    if "external" in {settings.provider, settings.fallback, *settings.routes.values()}:
        raise ValueError("External inference is outside this evaluator's zero-cost scope")
    if settings.local_url and urlsplit(settings.local_url).hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("Use a loopback model endpoint")
    return env


class ReadTransport:
    """Observe real public HTTPS or consume supplied exact-URL exchanges. Offline misses never use the network."""

    def __init__(self, spec):
        from integrations.net import PublicHTTP
        self.live = PublicHTTP() if spec["mode"] == "LIVE" else None
        self.exchanges = list(spec.get("exchanges", ()))
        self.record = spec["record"]
        self.limit = spec["max_reads"]
        self.attempts = []
        self.capture = []

    async def request(self, method, url, **options):
        from integrations.net import HTTPResponse, NetworkDenied, NetworkUnavailable, host_of

        if (method != "GET" or options.get("body") or host_of(url) not in options["allowed_hosts"]
                or any(k.lower() in {"authorization", "cookie", "x-api-key"} for k in (options.get("headers") or {}))):
            raise NetworkDenied("Evaluator restricted to public credential-free GET")
        if len(self.attempts) >= self.limit:
            raise NetworkUnavailable("Evaluator HTTP budget exhausted")
        call = {"method": method, "host": host_of(url), "utc": utc(),
                "url_sha256": hashlib.sha256(url.encode()).hexdigest()}
        self.attempts.append(call)
        row = {"method": method, "url": url, "utc": call["utc"]}
        try:
            if self.live:
                response = await self.live.request(method, url, **options)
            else:
                idx = next((i for i, x in enumerate(self.exchanges) if (x["method"], x["url"]) == (method, url)), None)
                if idx is None:
                    call["miss"] = True
                    raise NetworkUnavailable("No matching recorded response")
                item = self.exchanges.pop(idx)
                call["capture_utc"] = item["utc"]
                if item.get("error") == "NetworkDenied":
                    raise NetworkDenied("Recorded denial")
                if item.get("error"):
                    raise NetworkUnavailable("Recorded failed read")
                body = base64.b64decode(item["body_b64"], validate=True)
                if len(body) > options.get("max_bytes", 262144) or hashlib.sha256(body).hexdigest() != item["sha256"]:
                    raise NetworkUnavailable("Invalid or oversized recorded body")
                response = HTTPResponse(item["status"], item["headers"], body, url)
            digest = hashlib.sha256(response.body).hexdigest()
            call.update(status=response.status, bytes=len(response.body), sha256=digest)
            if self.record:
                headers = {k: v for k, v in response.headers.items()
                           if k in {"location", "content-length", "content-type", "retry-after"}}
                row.update(headers=headers, status=response.status, sha256=digest,
                           body_b64=base64.b64encode(response.body).decode())
            return response
        except (NetworkDenied, NetworkUnavailable) as exc:
            call["error"] = row["error"] = type(exc).__name__
            raise
        finally:
            if self.record:
                self.capture.append(row)


def source_observations(sources, attempts):
    """Match the adapter's source body digest to an actual transport response, including API extractions."""
    observations = []
    for source in sources:
        digest = source.get("sha256")
        if not digest:
            continue
        match = next((row for row in attempts if row.get("sha256") == digest
                      and 200 <= row.get("status", 0) < 300), None)
        if match:
            observations.append({"source": source["id"], "body_sha256": digest, "host": match["host"],
                                 "source_acquired_utc": match.get("capture_utc", match["utc"]),
                                 "candidate_retrieved_at": source.get("retrieved_at")})
    return observations


# The starting cohort is operator-reviewed for public research. A proposed reduction
# must select an entire question verbatim, without private fields or URL payloads.
_QUESTION_START = re.compile(r"^(?:what|which|when|where|who|how|is|are|does|do|can|will|"
                             r"מה|מהו|מהי|מתי|איפה|מי|כיצד|איך|כמה|איזה|אילו|האם)\b", re.I)
_SENSITIVE_SENTENCE = re.compile(
    r"@|://|[=:/\\{}\x60]|\S{48,}|\d{6,}|"
    r"\b(?:i|me|my|mine|our|we|us|private|internal|personal|address|email|phone|ssn|"
    r"password|token|secret|credentials?|apikey|api[ _-]?key|iban|birthdate|"
    r"אני|אנחנו|אנו|לי|לנו|שלי|שלנו|אצלי|אצלנו|אישי|אישית|פרטי|פרטית|סיסמ[הא]|"
    r"כתובת|טלפון|דוא[״\"׳']?ל|אסימון|סודי|רגיש|תעודת זהות|חשבון בנק)\b", re.I)


def approval_scope(question, query):
    if query == question:
        return "full_question"
    if (not isinstance(query, str) or not 5 <= len(query) <= 360 or not query.endswith("?") or query.count("?") != 1
            or not query.isprintable() or not _QUESTION_START.match(query) or _SENSITIVE_SENTENCE.search(query)
            or query not in re.split(r"(?<=[.!?])\s+", question)):
        return None
    return "minimized_public_sentence"


def run_chat(spec):
    # Only this worker imports the candidate; it receives one question, tool configuration
    # and (for offline runs) HTTP data. Its working directory is the candidate checkout.
    from backend.app import create_app
    from fastapi.testclient import TestClient

    transport = ReadTransport(spec)
    admin, operator, viewer = (secrets.token_urlsafe(32) for _ in range(3))
    with tempfile.TemporaryDirectory() as data:
        app = create_app({**spec["model"], "DATA_DIR": data, "ADMIN_TOKEN": admin, "OPERATOR_TOKEN": operator,
                          "VIEWER_TOKEN": viewer, "RELAY_AUTOMATIONS_DISABLED": "1"},
                         integration_transport=transport)
        with TestClient(app) as api:
            def call(method, path, body=None, *, manage=False):
                reply = api.request(method, PROJECT + path, json=body,
                                    headers={"Authorization": "Bearer " + (admin if manage else operator)})
                reply.raise_for_status()
                return reply.json()

            gateway = app.state.integrations.gateway
            generation = gateway.generate
            calls = []

            async def observe(**kwargs):
                row = {"agent": kwargs["agent"]}
                calls.append(row)
                try:
                    result = await generation(**kwargs)
                except Exception as error:
                    row["error"] = type(error).__name__
                    raise
                for key in ("provider", "model", "input_tokens", "output_tokens", "simulated", "estimated", "cost_usd"):
                    row[key] = getattr(result, key)
                return result

            gateway.generate = observe
            call("POST", "/integrations/chat-search/policy", {"enabled": True, "expanded_discovery": True,
                                                               "follow_links": True}, manage=True)
            chat = "/conversations/" + call("POST", "/conversations", {"title": "Research"})["id"]
            started = time.monotonic()
            run = call("POST", chat + "/messages", {"prompt": spec["question"]})
            path = chat + "/runs/" + run["id"]
            decisions = []
            while run["status"] not in {"completed", "failed", "cancelled", "interrupted"}:
                approval = (run.get("plan") or {}).get("approval") or {}
                if approval.get("status") == "pending":
                    arguments = approval["arguments"]
                    scope = approval_scope(spec["question"], arguments.get("query"))
                    if (approval["capability"] != "research.run" or approval["id"] != run["id"] or not scope
                            or scope == "minimized_public_sentence" and arguments.get("sources") != []):
                        raise ValueError("Approval differs from evaluated public question")
                    decisions.append({"scope": scope, "public_query": arguments["query"]})
                    call("POST", "/integrations/approvals/" + approval["id"] + "/decision", {"approve": True}, manage=True)
                if time.monotonic() - started >= spec["timeout"]:
                    call("POST", path + "/cancel")
                    break
                time.sleep(.03)
                run = call("GET", path)
            run = call("GET", path)
            result = run.get("result") or {}
            messages = call("GET", chat)["messages"]
            answer = next((x["content"] for x in reversed(messages)
                           if x["role"] == "assistant" and x["run_id"] == run["id"]), None)
            events = call("GET", path + "/events")
            review = next((x for x in call("GET", "/integrations")["approvals"] if x["id"] == run["id"]), {})
            evidence = review.get("result") or {}
            return {"status": run["status"], "error": run.get("error"), "strategy": run.get("strategy"),
                    "answer": answer, "sources": result.get("sources", []), "research": result.get("research"),
                    "provider_error": review.get("error"), "activity": [e["detail"] for e in events
                    if e["kind"] == "research.activity"], "http_attempts": transport.attempts,
                    "model_calls": calls, "run_usage": run.get("usage"), "wall_seconds": round(time.monotonic() - started, 3),
                    "trace": evidence.get("trace") or (run.get("error") or {}).get("trace"),
                    "review_decisions": decisions, "capture": transport.capture}


def runtime_digest(candidate):
    """Identify runtime files even if a review must use a not-yet-committed checkout."""
    files = subprocess.check_output(["git", "-C", str(candidate), "ls-files", "-co", "--exclude-standard", "-z",
                                     "--", "agents", "automation", "backend", "execution", "integrations", "memory",
                                     "models", "orchestration", "security", "tools"])
    digest = hashlib.sha256()
    for relative in sorted(set(files.split(b"\0")) - {b""}):
        path = candidate / os.fsdecode(relative)
        if path.is_file():
            digest.update(relative + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--candidate", default=Path.cwd(), type=Path)
    parser.add_argument("--model-config", type=Path, help="Operator .env; only zero-cost model settings are selected")
    parser.add_argument("--mode", choices=["LIVE", "REPLAY", "MOCK"], required=True)
    parser.add_argument("--output", required=True, type=Path, help="New private receipt directory outside the candidate")
    parser.add_argument("--as-of", default=utc(), help="Shared reference instant with timezone")
    parser.add_argument("--id", action="append", default=[])
    parser.add_argument("--allow-public-reads", action="store_true", help="Authorize only these public questions for live search")
    parser.add_argument("--cassette", type=Path, help="Exact GET exchange capture, produced by LIVE --record or explicitly MOCK")
    parser.add_argument("--record", action="store_true", help="Retain live HTTP bodies privately for offline replay")
    parser.add_argument("--max-reads", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    if args.mode == "LIVE" and (not args.allow_public_reads or args.cassette):
        parser.error("LIVE needs --allow-public-reads and cannot consume a cassette")
    if args.mode != "LIVE" and (args.allow_public_reads or args.record):
        parser.error("Only LIVE may authorize public reads or record bodies")
    if args.mode == "REPLAY" and not args.cassette:
        parser.error("REPLAY needs a recorded LIVE cassette")
    if not 1 <= args.max_reads <= 16 or not 1 <= args.timeout <= 180:
        parser.error("Use 1–16 reads and 1–180 seconds per case")
    candidate = args.candidate.resolve(strict=True)
    if args.output.resolve().is_relative_to(candidate) or args.cases.resolve().is_relative_to(candidate):
        parser.error("Keep cases and receipts outside the candidate checkout")
    stamp = datetime.fromisoformat(args.as_of)
    if stamp.tzinfo is None:
        parser.error("--as-of requires an explicit timezone")
    stamp = stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    cases = selected_cases(args.cases, args.id, stamp)
    default_config = candidate / ".env"
    config = model_config(args.model_config or (default_config if default_config.is_file() else None))
    tape = {}
    if args.cassette:
        obj = json.loads(args.cassette.read_text(encoding="utf-8"))
        required = "LIVE" if args.mode == "REPLAY" else "MOCK"
        if obj["origin"] != required:
            parser.error(f"{args.mode} requires a cassette with origin {required}")
        tape = obj["cases"]
    def git(*command):
        return subprocess.check_output(["git", "-C", str(candidate), *command], text=True).strip()

    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=False)
    candidate_digest = runtime_digest(candidate)
    write(args.output / "manifest.json", {
        "candidate": str(candidate), "head": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain")),
        "runtime_tree_sha256": candidate_digest, "mode_requested": args.mode, "as_of": stamp, "started_at": utc(), "model_settings": config,
        "suite_sha256": hashlib.sha256(args.cases.read_bytes()).hexdigest(),
        "cassette_sha256": hashlib.sha256(args.cassette.read_bytes()).hexdigest() if args.cassette else None,
        "case_count": len(cases), "max_reads_per_question": args.max_reads, "timeout_seconds": args.timeout,
        "parallelism": 1, "state": "fresh per case", "web_policy": "credential-free DDG/expanded/links",
        "scoring": "Independent evidence review required. Unknown metrics are null."})
    capture = {}
    for key, question in cases:
        spec = {"question": question, "model": config, "mode": args.mode, "record": args.record,
                "max_reads": args.max_reads, "timeout": args.timeout, "exchanges": tape.get(key, [])}
        start = time.monotonic()
        try:
            reply = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--worker"],
                                   cwd=candidate, env={"PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"},
                                   input=json.dumps(spec), capture_output=True, text=True,
                                   timeout=args.timeout + 8, check=False)
            if reply.returncode:
                result = {"status": "infrastructure_error", "error": {"code": "worker_failed"}}
            else:
                result = json.loads(reply.stdout)
        except subprocess.TimeoutExpired:
            result = {"status": "infrastructure_error", "error": {"code": "worker_timeout"}}
        capture[key] = result.pop("capture", [])
        calls = result.get("model_calls")
        attempts = result.get("http_attempts")
        observations = source_observations(result.get("sources", []), attempts or [])
        observed = args.mode if observations or args.mode == "MOCK" else "NO_" + args.mode + "_SOURCE"
        result["source_observations"] = observations
        if args.mode == "REPLAY":
            result["freshness_note"] = ("Grade only against the recorded acquisition times; the candidate used "
                                        "its processing clock. Freshness-dependent inference is ungraded.")
        result.update(id=key, question=question, source_evidence_mode=observed, at_utc=utc(), mode_requested=args.mode,
                      elapsed_with_startup_seconds=round(time.monotonic() - start, 3),
                      live_responses=sum("status" in c for c in attempts) if attempts is not None and args.mode == "LIVE" else 0,
                      model_cost_usd=0 if calls is not None else None,
                      scores={k: None for k in DIMENSIONS}, unsupported_claims=None, acceptance=None)
        write(args.output / (key + ".json"), result)
        print(key, result["status"], (result.get("error") or {}).get("code", ""), flush=True)
    if args.record:
        write(args.output / "cassette.json", {"origin": "LIVE", "cases": capture})
    if runtime_digest(candidate) != candidate_digest:
        write(args.output / "invalid.json", {"reason": "Candidate runtime changed during the evaluation"})
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        sys.path.insert(0, os.getcwd())
        try:
            print(json.dumps(run_chat(json.load(sys.stdin)), ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({"status": "infrastructure_error", "error": {"code": "worker_" + type(exc).__name__}}))
    else:
        raise SystemExit(main())
