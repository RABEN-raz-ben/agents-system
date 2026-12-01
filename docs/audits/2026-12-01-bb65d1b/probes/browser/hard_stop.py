"""Disposable hard-process-loss challenge through the HTTP project and conversation APIs."""
import json, os, secrets, signal, socket, subprocess, sys, tempfile, time
from pathlib import Path
import httpx

def wait(check, deadline=20):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(.025)
    raise RuntimeError('condition_timeout')

def main():
    with tempfile.TemporaryDirectory(prefix="relay-audit-b-process-") as name, socket.socket() as sock:
        root = Path(name)
        cfg = {"DATA_DIR":str(root/"state"),"MODEL_PROVIDER":"mock","MODEL_ROUTES":"{}","MODEL_FALLBACK":"",
               "MODEL_MOCK_DELAY_MS":"550","TASK_TOKENS":"56000","TASK_TIMEOUT_SECONDS":"100",
               "RELAY_AUTOMATIONS_DISABLED":"1","WORKBENCH_AGENT_PROFILES":"",
               **{role+"_TOKEN":secrets.token_urlsafe(30) for role in ("ADMIN","OPERATOR","VIEWER")}}
        (root/"audit_factory.py").write_text("from backend.app import create_app\ndef factory():\n    return create_app("+repr(cfg)+")\n")
        sock.bind(("127.0.0.1",0));sock.listen()
        procs=[]
        with httpx.Client(base_url="http://127.0.0.1:"+str(sock.getsockname()[1]),timeout=1,
                          trust_env=False, headers={"Authorization":"Bearer "+cfg["OPERATOR_TOKEN"]}) as client:
            def start():
                proc=subprocess.Popen([sys.executable,"-m","uvicorn","--app-dir",str(root),"--factory","audit_factory:factory",
                                      "--fd",str(sock.fileno()),"--no-access-log","--log-level","error"],pass_fds=(sock.fileno(),),
                                      env={k:v for k,v in os.environ.items() if k in {"PATH","TZ","LANG","LC_ALL"}},
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                procs.append(proc)
                def ready():
                    if proc.poll() is not None: raise RuntimeError("server_start")
                    try: return client.get("/healthz", timeout=.2).status_code==200
                    except httpx.TransportError: return False
                wait(ready)
                return proc
            def get(path):return client.get(path).raise_for_status().json()
            def post(path,data):return client.post(path,json=data).raise_for_status().json()
            try:
                proc=start()
                prefix="/api/projects/recovery-lane"
                post("/api/projects",{"id":"recovery-lane","title":"Hard stop rehearsal"})
                thread=post(prefix+"/conversations",{"title":"Stored graph"})
                path=prefix+"/conversations/"+thread["id"]
                run=post(path+"/messages",{"mode":"workflow","prompt":"First examine requirements for a delivery schedule. Then review the schedule and summarize both findings."})
                run_path=path+"/runs/"+run["id"]
                def boundary():
                    r=get(run_path)
                    if r["status"] in {"failed","completed","cancelled","interrupted"}:
                        raise RuntimeError("no_between_steps_boundary")
                    done={key: item for key,item in r["steps"].items() if item.get("checkpoint") is not None}
                    pending={key for key,item in r["steps"].items() if item.get("attempts",0)>0 and item.get("checkpoint") is None}
                    return done if done and pending else None
                before=wait(boundary,35)
                proc.kill();proc.wait(timeout=6)
                assert proc.returncode==-signal.SIGKILL
                start()
                stored=get(run_path)
                assert stored["status"]=="interrupted" and stored["resumable"]
                restarted=post(run_path+"/resume",{})
                assert restarted["id"]==run["id"]
                def final():
                    r=get(run_path)
                    return r if r["status"] not in {"running","queued"} else None
                after=wait(final,40)
                assert after["status"]=="completed"
                assert all(after["steps"][key]==item for key,item in before.items())
                assert len(after["steps"])>len(before)
                assert [row["role"] for row in get(path)["messages"]]==["user","assistant"]
                assert client.get(path.replace("/recovery-lane/","/default/")).status_code==404
                print("AUDIT_PROCESS_STOP=SIGKILL")
                print("AUDIT_STATE=interrupted,resumed,completed")
                print("AUDIT_UNCHANGED_CHECKPOINTS="+str(len(before)))
                print("AUDIT_FINAL_NODES="+str(len(after["steps"])))
                print("AUDIT_MESSAGES=1_user,1_assistant")
                print("AUDIT_OTHER_PROJECT_HTTP=404")
            finally:
                for proc in procs:
                    if proc.poll() is None:
                        proc.terminate()
                        try:proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=2)

if __name__=="__main__":main()
