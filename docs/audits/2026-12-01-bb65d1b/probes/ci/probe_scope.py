"""Probe two documented boundaries without an inference server, registry, git or candidate execution."""
import asyncio,json
import httpx
from models import Gateway,RunBudget
from models.routing import RouteRequest
from lab.engineering_candidates import _normalizer

accepted = _normalizer(b"def normalize_search_text(text):\n    return text.casefold().strip()\n")
assert accepted
try:
    _normalizer(b"def normalize_search_text(text):\n    return text.casefold()\n\ndef another_helper(x):\n    return x\n")
except ValueError: multi = "refused"
else: multi = "accepted"
calls = []
def controlled(request):
    calls.append(json.loads(request.content)["model"])
    return httpx.Response(200,json={"model":"fixed-demo","choices":[{"message":{"content":"ok"}}],
                                    "usage":{"prompt_tokens":4,"completion_tokens":1}})
async def main():
    gw=Gateway.from_env({"MODEL_PROVIDER":"local","MODEL_LOCAL_NAME":"fixed-demo",
       "MODEL_LOCAL_URL":"http://127.0.0.1:1/v1","MODEL_FALLBACK":""},transport=httpx.MockTransport(controlled))
    reply=await gw.generate(agent="research",system="Synthetic test.",prompt="Simple confirmation",
        requirements=RouteRequest("structured"),allow_external=False,max_output_tokens=16,budget=RunBudget(max_cost_usd=0))
    assert len(calls)==1 and reply.model=="fixed-demo"
    return {"fixed_route_without_capability_catalog":gw.describe()["local_catalog_version"] is None,
            "structured_request_was_dispatched":True,"fixture_responses":len(calls),"live_inference":0,
            "normalized_single_function":"accepted","additional_benign_helper":multi}
print(json.dumps(asyncio.run(main()),sort_keys=True))
