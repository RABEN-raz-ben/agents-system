"""Read the status of one disposable Mock Compose project using an existing image by ID."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from unittest.mock import patch
import json, os, shutil, socket, subprocess
import httpx
from scripts import server_host as host, config, check_server
image='sha256:dcebfe64e83e9b1ed811867af3ab8a72cc3e6c3587034d056c7f658abfb191e3'
repo=Path.cwd()
os.umask(0o077)
with TemporaryDirectory(prefix='relay-p15-livestatus-') as directory:
    root=Path(directory)
    base=(repo/'compose.yaml').read_text()
    build='    build:\n      context: .\n      dockerfile: infrastructure/Dockerfile\n'
    assert base.count(build)==1
    (root/'compose.yaml').write_text(base.replace(build, '    image: '+image+'\n'))
    shutil.copy2(repo/'.env.example', root/'.env.example')
    config.initialize(root)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    project='relay-hostcheck-'+uuid4().hex[:12]
    config.update_env(root/'.env', {'COMPOSE_PROJECT_NAME':project,'RELAY_PORT':str(port),'RELAY_AUTOMATIONS_DISABLED':'1'})
    env={'PATH':os.environ['PATH'],'HOME':str(root),'DOCKER_HOST':'unix:///var/run/docker.sock','COMPOSE_DISABLE_ENV_FILE':'1'}
    docker=shutil.which('docker')
    def cmd(args, **kwargs):
        return subprocess.run(args,cwd=root,env=env,text=True,capture_output=True,check=True,**kwargs)
    assert cmd([docker,'image','inspect','--format','{{.Id}}',image]).stdout.strip()==image
    prefix=[docker,'compose','-f',str(root/'compose.yaml'),'--env-file',str(root/'.env'),'-p',project]
    def cloud_run(args, **options):
        options['env']={**options['env'],'HOME':str(root),'DOCKER_HOST':'unix:///var/run/docker.sock'}
        return subprocess.run(args,**options)
    try:
        result=cmd([*prefix,'up','--no-build','--pull','never','-d','--wait','--wait-timeout','55','app'],timeout=70)
        with patch.object(host,'DOCKER',docker):
            current=host.lifecycle('status',root=root,run=cloud_run)
        public={k:v for k,v in current.items() if k not in {'project','configured_loopback_port'}}
        print('Live status:',json.dumps(public,sort_keys=True))
        assert current['ready'] and current['configured_loopback_port']==port
        keys=config.read_env(root/'.env')
        with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False) as client:
            assert client.get('/api/readiness').status_code==401
            client.headers['Authorization']='Bearer '+keys['VIEWER_TOKEN']
            assert check_server.check(client)['database']=='readable'
            assert client.get('/api/session').json()['models']['provider']=='mock'
        print('Authenticated HTTP readiness; anonymous denial; Mock; exact locally cached app image '+image)
    finally:
        cmd([*prefix,'down','--volumes','--timeout','12'],timeout=35)
