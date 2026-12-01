"""Install the frozen tree without an index and exercise the documented private launcher."""
import json, os, shutil, signal, socket, subprocess, sys, tarfile, time
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile,is_zipfile

from scripts.config import read_env
import httpx

repo=Path.cwd()
sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
assert sha=='bb65d1bcbf06a3899ec8a99f1a86d236e667f985'
os.umask(0o077)
with TemporaryDirectory(prefix='p15-clean-') as work:
    work=Path(work)
    checkout=work/'release'
    wheels=work/'wheels'
    checkout.mkdir()
    wheels.mkdir()
    subprocess.run(['git','archive','-o',str(work/'release.tar'),sha],check=True)
    with tarfile.open(work/'release.tar') as archive: archive.extractall(checkout,filter='data')
    for f in Path('/tmp/agents-system-pip-cache').rglob('*'):
        if f.is_file() and is_zipfile(f):
            with ZipFile(f) as z:
                meta=next((n for n in z.namelist() if n.endswith('.dist-info/WHEEL')),None)
                if not meta: continue
                name=meta.split('/')[0].removesuffix('.dist-info')
                tag=next(l[5:].strip() for l in z.read(meta).decode().splitlines() if l.startswith('Tag: '))
                os.link(f,wheels/(name+'-'+tag+'.whl'))
    env={'PATH':os.environ['PATH'],'LANG':'C.UTF-8','HOME':str(work),'PIP_CONFIG_FILE':os.devnull,'PIP_NO_INPUT':'1','PIP_NO_INDEX':'1','PIP_FIND_LINKS':str(wheels),'PIP_NO_CACHE_DIR':'1'}
    for i in range(2):
        subprocess.run(['./scripts/setup'],check=True,cwd=checkout,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=180)
        digest=sha256((checkout/'.env').read_bytes()).digest()
        if i==0: before=digest
        else: assert before==digest
    config=read_env(checkout/'.env')
    assert (checkout/'.env').stat().st_mode & 0o777==0o600
    assert len({config[role+'_TOKEN'] for role in ('ADMIN','OPERATOR','VIEWER')})==3
    assert 'No broken requirements found' in subprocess.check_output(['.venv/bin/python','-m','pip','check'],cwd=checkout,env=env,text=True,timeout=30)
    with socket.socket() as port: port.bind(('127.0.0.1',8780))
    p=subprocess.Popen(['./scripts/start'],cwd=checkout,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    try:
        with httpx.Client(base_url='http://127.0.0.1:8780',trust_env=False,timeout=2) as http:
            for i in range(60):
                assert p.poll() is None,'launcher exited before readiness'
                try:
                    if http.get('/healthz').is_success: break
                except httpx.TransportError: pass
                time.sleep(.1)
            else: raise AssertionError('readiness deadline')
            assert http.get('/api/readiness').status_code==401
            http.headers['Authorization']='Bearer '+config['VIEWER_TOKEN']
            assert http.get('/api/session').json()['models']['provider']=='mock'
            assert http.get('/api/readiness').json()['database']=='readable'
            assert http.post('/api/tasks',json={'prompt':'Audit example','workers':['research']}).status_code==403
        subprocess.run(['.venv/bin/python','-m','scripts.check_server','--quiet'],cwd=checkout,env=env,check=True,timeout=10)
    finally:
        if p.poll() is None: os.killpg(p.pid, signal.SIGTERM)
        try: p.wait(15)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL);p.wait();raise
    with socket.socket() as port: assert port.connect_ex(('127.0.0.1',8780))!=0, 'listener persisted after shutdown'
    assert p.returncode in (0,-signal.SIGTERM)
    print(json.dumps({'wheel_count':len(list(wheels.glob('*.whl'))),'no_index':True,'repeated_setup_preserved_keys':True,'pip_check':'passed','config_permissions':'0600','public_health':200,'anonymous_readiness':401,'authenticated_readiness':200,'viewer_write':403,'mock_provider':True,'launcher_stopped':True,'listener_after_shutdown':False,'process_returncode':p.returncode}))
