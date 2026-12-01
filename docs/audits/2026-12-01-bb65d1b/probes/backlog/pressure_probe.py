"""Run the repository's workload, timing 24 actual POST responses and reading its returned queue snapshot."""
import asyncio,json, math, os, statistics, sys, time
from pathlib import Path
from tempfile import TemporaryDirectory
import httpx
from scripts import accept_pressure as p
start=time.monotonic()
os.umask(0o077)
times=[]
original=httpx.AsyncClient.send
async def measured(self, request, *args, **kwargs):
    stamp=time.monotonic()
    result=await original(self,request,*args,**kwargs)
    if request.method=='POST' and request.url.path=='/api/tasks':
        times.append((time.monotonic()-stamp)*1000)
    return result
httpx.AsyncClient.send=measured
with TemporaryDirectory(prefix='p15-pressure-') as temp:
    result=asyncio.run(p.exercise_http(Path(temp)))
assert len(times)==24
print(json.dumps({'workload':'Mock, 24 simultaneous HTTP POSTs through in-process ASGI, active=2 queued=4, deadline=1s, mock_delay=1500ms','http':result,'submit_latency_ms':{'n':len(times),'p50':round(statistics.median(times),3),'p95':round(sorted(times)[math.ceil(.95*len(times))-1],3)},'wall_seconds':round(time.monotonic()-start,3)}))
