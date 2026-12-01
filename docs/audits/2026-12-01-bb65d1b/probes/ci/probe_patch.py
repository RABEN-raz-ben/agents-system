"""Read-only gate. The operator must supply a known image ID to start real engineering."""
import http.client, json, re, shutil, subprocess, os
from lab.local_inventory import installed_identities

name="qwen2.5:7b"; url="http://127.0.0.1:11434/v1"
pins=installed_identities(url,[name])
result={"model":name,"installed_model_pinned":bool(pins),"inference_calls":0,"containers_started":0,"publications":0}
image=os.environ.get("RELAY_TEST_PARSER_IMAGE","")
result["immutable_image_approved"]=bool(re.fullmatch(r"sha256:[a-f0-9]{64}",image))
if shutil.which("docker"):
    p=subprocess.run(["docker","info","--format","{{json .}}"],capture_output=True,text=True,timeout=10)
    result["docker_info_exit"]=p.returncode
    if p.returncode==0:
        row=json.loads(p.stdout); result["cgroup_v2"]=row.get("CgroupVersion")=="2"
        result["cpu_quota"]=row.get("CpuCfsQuota"); result["memory_limit"]=row.get("MemoryLimit")
        result["pids_limit"]=row.get("PidsLimit")
        result["rootless_or_userns"]=any("name=rootless" in o or "name=userns" in o for o in (row.get("SecurityOptions") or []))
        result["seccomp"]=any("name=seccomp" in o for o in (row.get("SecurityOptions") or []))
result["ready"]=all(result.get(k) for k in ("installed_model_pinned","immutable_image_approved","cgroup_v2","cpu_quota","memory_limit","pids_limit","rootless_or_userns","seccomp"))
print(json.dumps(result,sort_keys=True)); raise SystemExit(0 if result["ready"] else 2)
