"""Exercise approved public research and optional isolated Chromium on a disposable Relay project."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

import httpx

from backend.app import create_app
from execution.client import BrokerClient
from integrations import browsing
from integrations.net import HTTPResponse
from integrations.providers import build_provider
from scripts.accept_engineering import stop, wait_ready

QUESTION = "How does a Python context manager's __exit__ method handle exceptions in a with statement?"
SOURCES = [
    "https://docs.python.org/3.12/library/contextlib.html",
    "https://peps.python.org/pep-0343/",
]
SEARCH_QUESTION = "Python programming language"


async def exercise_form(root):
    origin = "https://example.com"
    pages = {
        origin + "/form": '<form action="/send"><label for="note">Note</label><input id="note">'
                          '<button id="submit">Submit</button></form><a id="next" href="/next">Next</a>',
        origin + "/next": '<h1>Local next page</h1>',
    }

    class PageFixture:
        async def request(self, method, url, **limits):
            assert method == "GET" and url in pages
            return HTTPResponse(200, {"content-type": "text/html"}, pages[url].encode(), url)

    provider = build_provider("web", {"search_provider": "wikimedia", "allowed_hosts": ["example.com"]})
    result = await browsing.run(provider, {
        "url": origin + "/form", "additional_urls": [origin + "/next"],
        "actions": [{"type": "fill", "selector": "#note", "text": "Local input only"},
                    {"type": "click", "selector": "#submit"}, {"type": "click", "selector": "#next"},
                    {"type": "expect_text", "selector": "h1", "text": "Local next page"}],
    }, transport=PageFixture(), broker=BrokerClient(str(root / "relay.sock")), project="research-acceptance")
    assert result["observation"]["passed"] and result["screenshot"], result["observation"]
    return result["observation"]


def result(response, status=200):
    if response.status_code != status:
        raise RuntimeError(f"Expected {status}, received {response.status_code}: {response.text[:500]}")
    return response.json()


async def run(args, root):
    keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
    config = {**keys, "DATA_DIR": str(root / "state")}
    if args.model:
        config.update(MODEL_PROVIDER="local", MODEL_LOCAL_URL=args.model_url, MODEL_LOCAL_NAME=args.model)
    if args.image:
        config["RELAY_EXECUTION_SOCKET"] = str(root / "relay.sock")
    app = create_app(config)
    admin = {"Authorization": "Bearer " + keys["ADMIN_TOKEN"]}
    operator = {"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}
    base = "/api/projects/research-acceptance"
    scope = base + "/integrations"
    report = {"public_research": None, "public_search": None, "public_github": None, "isolated_browser": None,
              "isolated_browser_form_fixture": None, "model": args.model, "transport": "production public HTTPS"}
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)

    def save():
        (args.output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test") as client:
            for project in ("research-acceptance", "other-project"):
                result(await client.post("/api/projects", json={"id": project, "title": project}, headers=operator), 201)
            profile = result(await client.post(scope, json={"id": "public", "kind": "web", "config": {
                "search_provider": "wikimedia", "allowed_hosts": ["docs.python.org", "peps.python.org"],
            }}, headers=admin), 201)
            assert not profile["enabled"]
            result(await client.post(scope + "/public/state", json={"enabled": True}, headers=admin))

            async def approve(path, body):
                pending = result(await client.post(scope + path, json=body, headers=operator), 202)
                assert pending["status"] == "pending" and pending["result"] is None
                decision = scope + f"/approvals/{pending['id']}/decision"
                denied = await client.post(decision, json={"approve": True}, headers=operator)
                assert denied.status_code == 403
                return result(await client.post(decision, json={"approve": True}, headers=admin))

            research = await approve("/research", {"integration": "public", "query": QUESTION, "sources": SOURCES})
            report["public_research"] = {key: research[key] for key in ("status", "effect", "destinations", "result", "error")}
            save()
            assert research["status"] == "completed", research["error"]
            document = research["result"]
            assert {row["url"] for row in document["sources"]} == set(SOURCES)
            assert document["independent_hosts"] == 2 and document["unavailable"] == 0
            for source in document["sources"]:
                assert f"[{source['id']}]" in document["report"]
                assert source["excerpt_sha256"] == hashlib.sha256(source["excerpt"].encode()).hexdigest()
            vault = result(await client.get(base + "/knowledge", headers=operator))
            other = result(await client.get("/api/projects/other-project/knowledge", headers=operator))
            assert [(row["id"], row["content"]) for row in vault] == [(document["note_id"], document["report"])]
            assert not other
            (args.output / "research.txt").write_text(document["report"] + "\n")
            report["private_note_verified"] = True
            save()

            if args.search:
                result(await client.post(scope, json={"id": "search", "kind": "web", "config": {
                    "search_provider": "wikimedia", "allowed_hosts": ["en.wikipedia.org"],
                }}, headers=admin), 201)
                result(await client.post(scope + "/search/state", json={"enabled": True}, headers=admin))
                search = await approve("/actions", {"integration": "search", "capability": "search",
                    "arguments": {"query": SEARCH_QUESTION, "limit": 3}})
                report["public_search"] = {key: search[key] for key in ("status", "effect", "destinations", "result", "error")}
                save()
                assert search["status"] == "completed" and search["result"]["items"], search["error"]

            if args.github:
                result(await client.post(scope, json={"id": "github", "kind": "github", "config": {
                    "repository": "python/cpython", "base_branch": "main", "write": False,
                }}, headers=admin), 201)
                result(await client.post(scope + "/github/state", json={"enabled": True}, headers=admin))
                repo = await approve("/actions", {"integration": "github", "capability": "repo.info"})
                report["public_github"] = {key: repo[key] for key in ("status", "destinations", "result", "error")}
                save()
                assert repo["status"] == "completed" and repo["result"]["repository"] == "python/cpython", repo["error"]

            if args.image:
                receipt = await approve("/actions", {"integration": "public", "capability": "browser.snapshot",
                    "arguments": {"url": SOURCES[0], "additional_urls": [SOURCES[1]],
                        "actions": [{"type": "expect_text", "selector": "h1", "text": "contextlib"},
                                    {"type": "navigate", "path": "/page-2.html"},
                                    {"type": "expect_text", "selector": "body", "text": "PEP 343"}]}})
                browser = {key: receipt[key] for key in ("status", "destinations", "result", "error")}
                report["isolated_browser"] = browser
                save()
                assert receipt["status"] == "completed", receipt["error"]
                observation = browser["result"]["observation"]
                assert observation["passed"] and len(observation["viewports"]) == 2, observation
                screenshot = browser["result"].pop("screenshot")
                async with httpx.AsyncClient(trust_env=False, timeout=5) as preview:
                    image = await preview.get(screenshot["screenshot_url"])
                    image.raise_for_status()
                assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
                (args.output / "browser.png").write_bytes(image.content)
                browser["screenshot_sha256"] = hashlib.sha256(image.content).hexdigest()
                save()
                report["isolated_browser_form_fixture"] = await exercise_form(root)
                save()
            if args.require_model:
                assert document["method"] == "local_model", "Research succeeded via extractive fallback"
    print(args.output / "acceptance.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default=None, help="Already installed local Ollama model")
    parser.add_argument("--require-model", action="store_true", help="Require accepted local-model citations")
    parser.add_argument("--model-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--image", help="Existing Relay execution image for optional real Chromium")
    parser.add_argument("--engine", default="docker")
    parser.add_argument("--search", action="store_true", help="Also send the fixed public query to Wikimedia")
    parser.add_argument("--github", action="store_true", help="Also inspect public python/cpython repository metadata")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="relay-research-", dir="/tmp") as directory:
        root = Path(directory)
        broker = None
        try:
            if args.image:
                broker = subprocess.Popen([
                    sys.executable, "-m", "execution.broker", "--socket", str(root / "relay.sock"),
                    "--root", str(root / "broker"), "--image", args.image, "--engine", args.engine,
                ], env=os.environ.copy())
                wait_ready(broker, (root / "relay.sock").is_socket)
            asyncio.run(run(args, root))
        finally:
            stop(broker)


if __name__ == "__main__":
    main()
