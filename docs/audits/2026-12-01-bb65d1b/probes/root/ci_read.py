"""Read only SHA, conclusion and URL from GitHub's workflow runs endpoint."""
import json, time, urllib.error, urllib.request
from pathlib import Path
base='https://api.github.com/repos/RABEN-raz-ben/agents-system/actions/runs'
rows=[]
for label,query in [('exact','?head_sha=bb65d1bcbf06a3899ec8a99f1a86d236e667f985&per_page=5'),('implementation','?head_sha=38c079e79d49391978bbee82ef946d15ce5e23c5&per_page=5'),('recent','?per_page=3')]:
 start=time.monotonic()
 req=urllib.request.Request(base+query,headers={'Accept':'application/vnd.github+json','User-Agent':'relay-cloud-audit'})
 try:
  with urllib.request.urlopen(req,timeout=12) as res:
   data=json.load(res)
   rows.append({'query':label,'status':res.status,'total_count':data['total_count'],'runs':[{k:r.get(k) for k in ['id','head_sha','status','conclusion','html_url']} for r in data['workflow_runs']],'seconds':round(time.monotonic()-start,3)})
 except (OSError,ValueError,KeyError) as e:
  rows.append({'query':label,'status':getattr(e,'code',None),'error_type':type(e).__name__,'seconds':round(time.monotonic()-start,3)})
print(json.dumps(rows,indent=2))
