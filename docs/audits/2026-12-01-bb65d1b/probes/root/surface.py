"""Independent, read-only static graph and synthetic ASGI entry-point checks for a Relay checkout.
Run from the checkout with PYTHONPATH=. External calls, brokers, workers and model weights are unnecessary.
"""
import ast
import json
from pathlib import Path
import re
import secrets
import time
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from backend.app import create_app

def main():
    start = time.monotonic()
    frontend = Path("frontend")
    graph = {}
    for p in sorted(frontend.glob("*.js")):
        graph[p.name] = sorted(set(re.findall(r'''(?:from\s*|import\s*\(\s*)["']\./([\w-]+\.js)["']''', p.read_text())))
    seen, queue = set(), ["app.js"]
    while queue:
        name = queue.pop()
        if name not in seen:
            seen.add(name)
            queue.extend(graph[name])
    assert 'src="/app.js"' in (frontend / "index.html").read_text()
    abstract = []
    roots = ["agents","automation","backend","execution","integrations","lab","memory","models","monitoring","orchestration","security","tools"]
    for root in roots:
        for p in sorted(Path(root).glob("*.py")):
            tree = ast.parse(p.read_text())
            for n in ast.walk(tree):
                if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):
                    body=[v for v in n.body if not(isinstance(v,ast.Expr) and isinstance(v.value,ast.Constant) and isinstance(v.value.value,str))]
                    if len(body)==1 and (isinstance(body[0],ast.Pass) or isinstance(body[0],ast.Expr) and isinstance(body[0].value,ast.Constant) and body[0].value.value is Ellipsis or isinstance(body[0],ast.Raise) and 'NotImplementedError' in ast.unparse(body[0])):
                        abstract.append(f"{p}:{n.lineno} {n.name}")
    with TemporaryDirectory() as work:
        cfg = {r+"_TOKEN":secrets.token_urlsafe(42) for r in ("OPERATOR","ADMIN","VIEWER")}
        app=create_app({**cfg,"DATA_DIR":work,"RELAY_AUTOMATIONS_DISABLED":"1"})
        with TestClient(app,base_url="http://127.0.0.1") as api:
            anon=api.get("/api/schema").status_code
            api.headers["Authorization"]="Bearer "+cfg["OPERATOR_TOKEN"]
            spec=api.get("/api/schema").raise_for_status().json()
            session=api.get("/api/session").raise_for_status().json()
            base="/api/projects/default/conversations"
            thread=api.post(base,json={"title":"Audit synthetic goal"}).raise_for_status().json()["id"]
            path=base+"/"+thread
            job=api.post(path+"/messages",json={"prompt":"List two colors.","mode":"direct"}).raise_for_status().json()["id"]
            for _ in range(100):
                run=api.get(path+"/runs/"+job).raise_for_status().json()
                if run["status"] not in {"queued","running"}:break
                time.sleep(.02)
            unavailable=api.post(path+"/messages",json={"prompt":"Build a responsive website for a cafe."})
            print(json.dumps({"seconds":round(time.monotonic()-start,3),"registered_api_paths":len(spec["paths"]),
                "registered_operations":sum(len([op for op in methods if op in {"get","post","put","patch","delete"}]) for methods in spec["paths"].values()),
                "paths":sorted(spec["paths"]),"module_count":len(graph),"transitive_modules":len(seen),"unreached_js":sorted(graph.keys()-seen),
                "empty_function_bodies":abstract,"anonymous_schema_http":anon,"session_provider":session["models"]["provider"],
                "default_direct_status":run["status"],"default_direct_model_marked_simulated":run.get("result",{}).get("simulated"),
                "without_broker":{key:session["features"].get(key) for key in ("engineering","application","repository")},
                "website_goal_without_broker_http":unavailable.status_code},indent=2))
if __name__=="__main__":main()
