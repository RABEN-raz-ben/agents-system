"""Independent D04b fixture. The responder never repeats the early fact."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import json, secrets, tempfile, time
from fastapi.testclient import TestClient
from backend.app import create_app

captured = []
class Responder(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        req=json.loads(self.rfile.read(int(self.headers["content-length"])))
        captured.append(req["messages"][-1]["content"])
        data=json.dumps({"model":"relay-synthetic","choices":[{"message":{"content":"Recorded."}}],
                         "usage":{"prompt_tokens":20,"completion_tokens":2}}).encode()
        self.send_response(200); self.send_header("Content-Length",str(len(data))); self.end_headers()
        self.wfile.write(data)

def send(api, chat, prompt):
    result=api.post(chat+"/messages",json={"prompt":prompt,"mode":"direct"}).raise_for_status().json()
    for _ in range(200):
        row=api.get(chat+"/runs/"+result["id"]).raise_for_status().json()
        if row["status"]=="completed": return row
        assert row["status"] in {"queued","running"}, row["status"]
        time.sleep(.025)
    raise TimeoutError

with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0),Responder) as mock:
    thread=Thread(target=mock.serve_forever,daemon=True); thread.start()
    try:
        env={k+"_TOKEN":secrets.token_urlsafe(32) for k in ("ADMIN","OPERATOR","VIEWER")}
        env.update(DATA_DIR=tmp,MODEL_PROVIDER="local",MODEL_LOCAL_NAME="relay-synthetic",
                   MODEL_LOCAL_URL=f"http://127.0.0.1:{mock.server_port}/v1",MODEL_FALLBACK="",
                   MODEL_LOCAL_REQUIRE_RESPONSE_MODEL="1")
        auth={"Authorization":"Bearer "+env["OPERATOR_TOKEN"]}
        fact="We decided to use PLUM-417 for the August shipment."
        with TestClient(create_app(env),headers=auth) as api:
            url="/api/projects/default/conversations"
            chat=url+"/"+api.post(url,json={"title":"Synthetic compaction audit"}).raise_for_status().json()["id"]
            for text in [fact]+[f"Neutral update {n}." for n in range(9)]: send(api,chat,text)
            prior=api.get(chat).raise_for_status().json()["messages"]
            fact_id=next(m["id"] for m in prior if m["content"]==fact)
        with TestClient(create_app(env),headers=auth) as api:
            send(api,chat,"Which shipping code was previously agreed?")
            source=json.loads(captured[-1])["conversation"]
            compacted=json.loads(next(item["content"] for item in source if item["role"]=="compacted"))
            assert not any("PLUM-417" in row["content"] for row in source if row["role"]!="compacted")
            anchored=[r for r in compacted["excerpts"] if "PLUM-417" in r["text"]]
            assert len(anchored)==1 and anchored[0]["message_id"]==fact_id and anchored[0]["role"]=="user"
            assert all(e["message_id"] < compacted["before_message"] for e in compacted["excerpts"])
            print(json.dumps({"previous_messages":len(prior),"outbound_turns":len(source),"fact_only_in_compaction":True,
                              "original_message_bound":True,"cursor_bounds_all_excerpts":True,
                              "excerpts":len(compacted["excerpts"]),"responder_calls":len(captured),
                              "simulated":True,"actual_inference":0},sort_keys=True))
    finally: mock.shutdown(); thread.join()
