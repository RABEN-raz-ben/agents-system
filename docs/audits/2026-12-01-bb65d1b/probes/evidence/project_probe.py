"""Phase 15 independent synthetic probes. Run in the frozen checkout. No live I/O."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path.cwd()))
import httpx
from integrations.net import HTTPResponse
from models.gateway import Gateway
from scripts.accept_project_readiness import Installation, PROJECT, OTHER, projects

FACT = "The survey found exactly seventeen herons."
SOURCE = "https://example.com/herons"
MODEL = "semantic-audit-fixture"


class Source:
    calls = 0

    async def request(self, method, url, **kwargs):
        assert method == "GET" and url == SOURCE and not kwargs.get("body")
        assert not ({"authorization", "cookie"} & {k.lower() for k in kwargs.get("headers", {})})
        self.calls += 1
        return HTTPResponse(200, {"content-type": "text/plain"}, FACT.encode(), SOURCE)


async def semantics(root):
    outcomes = []
    for case, animal_count, quoted in [("supported", "seventeen", FACT), ("contradiction", "eighteen", FACT),
                                       ("fabricated_quote", "eighteen", "The survey found exactly eighteen herons.")]:
        claim = f"The survey found exactly {animal_count} herons."
        model_calls = []
        def fixture(request):
            assert request.url.path == "/v1/chat/completions" and request.method == "POST"
            model_calls.append(request.url.path)
            content = json.dumps({"claims": [{"text": claim, "source": "S1", "quote": quoted}]})
            return httpx.Response(200, json={"model": MODEL, "choices": [{"message": {"content": content}}],
                                                   "usage": {"prompt_tokens": 24, "completion_tokens": 20}})
        source = Source()
        install = Installation(root / case, source)
        env = dict(install.env, MODEL_PROVIDER="local", MODEL_FALLBACK="", MODEL_LOCAL_NAME=MODEL,
                   MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1", MODEL_LOCAL_URL="http://127.0.0.1:11434/v1")
        gateway = Gateway.from_env(env, transport=httpx.MockTransport(fixture))
        with patch("backend.app.Gateway.from_env", return_value=gateway):
            async with install.boot(**env) as api:
                await projects(api)
                route = PROJECT + "/integrations"
                await api("POST", route, {"id": "fixture", "kind":"web", "config":{
                          "allowed_hosts": ["example.com"], "search_provider": "wikimedia"}}, role="ADMIN", status=201)
                await api("POST", route + "/fixture/state", {"enabled": True}, role="ADMIN")
                pending = await api("POST", route + "/research", {"integration":"fixture",
                    "query":"How many herons did the survey find?", "sources":[SOURCE]}, status=202)
                decision = await api("POST", route + "/approvals/" + pending["id"] + "/decision",
                                     {"approve": True}, role="ADMIN")
                result = decision["result"]
                assert decision["status"] == "completed" and len(result["sources"]) == 1 and source.calls == len(model_calls) == 1
                assert result["sources"][0]["sha256"] == hashlib.sha256(FACT.encode()).hexdigest()
                persisted = (await api("GET", PROJECT + "/knowledge"))[0]["content"]
                assert persisted == result["report"]
                accepted = f"- {claim} [S1]\n  Evidence: {quoted}" in persisted
                outcomes.append({"case":case,"method":result["method"],"source_fact":FACT,"model_claim":claim,"quote":quoted,
                    "quote_in_source":quoted in FACT,"claim_supported":animal_count=="seventeen",
                    "claim_emitted_as_interpretation":accepted,"persisted_report":True})
    print(json.dumps({"checks":outcomes,"fixture_model_calls":len(outcomes),"real_model_calls":0,"live_http_calls":0}))
    return 0 if [item["claim_emitted_as_interpretation"] for item in outcomes] == [True, False, False] else 1


async def bilingual(root):
    install = Installation(root)
    docs = [("he", "נוהל שחזור", "שומרים גיבוי של הרשומות לשם שחזור הנתונים אחרי אובדן הדיסק."),
            ("en", "Project budget", "The monthly cost ceiling funds the project and limits overall expenditure."),
            ("other", "צבע התצוגה", "הכותרת הכחולה נראית במסך הראשי."),
            ("other2", "Publication", "The second edition retains the previously published title.")]
    async with install.boot() as api:
        await projects(api)
        labels = {}
        for key, title, content in docs:
            note = await api("POST", PROJECT + "/memory", {"category": "decision", "title":title,"content":content}, status=201)
            labels[note["id"]] = key
        foreign = await api("POST", OTHER+"/memory", {"category":"decision","title":"backup cost","content":"private note"},status=201)
        tests = []
        for query, target in [("What is the backup recovery procedure?", "he"), ("מהי תקרת התקציב בפרויקט?", "en")]:
            answer = await api("GET", PROJECT+"/memory?"+urlencode({"q":query,"rerank":"true","limit":3}))
            assert all(i["id"] != foreign["id"] for i in answer["items"])
            ids = [labels[i["id"]] for i in answer["items"]]
            tests.append({"query":query,"target_language":target,"rank":ids.index(target)+1 if target in ids else None,
                          "method":answer["method"],"hits":len(ids)})
        overview = await api("GET", PROJECT+"/integrations")
        assert not overview["integrations"]
    print(json.dumps({"queries":tests,"source_documents":len(docs),"foreign_hits":0,"embedding_requests":0,
                      "new_installation_profiles":0,"live_mcp_authorization_supplied":False,
                      "live_github_write_authorization_supplied":False},ensure_ascii=False))
    return 0 if all(x["rank"] == 1 for x in tests) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("probe", choices=["semantics","bilingual"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        raise SystemExit(asyncio.run({"semantics":semantics,"bilingual":bilingual}[args.probe](Path(root))))
