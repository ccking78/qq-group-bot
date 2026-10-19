"""Build and verify containers using synthetic credentials and no network at runtime."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
IMAGE='qq-group-bot-pilot:batch5'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--work-directory',type=Path,required=True)
    args=parser.parse_args()
    args.work_directory.mkdir(parents=True,exist_ok=True)
    environment={key:value for key,value in os.environ.items() if not key.startswith('QQ_') and key!='MODEL_API_KEY'}
    environment['QQ_ENABLE_LIVE']='0'
    def run(command,capture=False):
        return subprocess.run(command,cwd=ROOT,env=environment,check=True,text=True,capture_output=capture)
    run(['docker','build','--platform','linux/amd64','-f','deploy/Dockerfile','-t',IMAGE,'.'])
    run(['docker','build','--platform','linux/amd64','-f','deploy/Dockerfile.test','-t','qq-pilot-checks:batch5','.'])
    run(['docker','run','--rm','--network','none','--read-only','--tmpfs','/tmp:size=64m,mode=1777','--memory','512m','--memory-swap','512m','--pids-limit','64','--cap-drop','ALL','--security-opt','no-new-privileges:true','qq-pilot-checks:batch5'])
    project='qq-container-check-'+secrets.token_hex(6)
    with TemporaryDirectory(prefix=project+'-',dir=args.work_directory) as temporary:
        fixture=Path(temporary)
        private=fixture/'private';private.mkdir()
        config=fixture/'compose.yaml'
        body=(ROOT/'deploy/compose.yaml').read_text(encoding='utf-8')
        body=body.replace('\n    read_only: true\n','\n    network_mode: none\n    read_only: true\n',1)
        config.write_text(body,encoding='utf-8')
        empty=fixture/'empty.env';empty.write_text('')
        credentials={'QQ_APP_ID':'1900000000','QQ_APP_SECRET':'synthetic_qq_secret_12345','MODEL_API_KEY':'synthetic_not_live'}
        settings={'protocol':'openai','base_url':'https://synthetic.proxy.test/v1','model':'synthetic-model','groups':['synthetic-group'],'state_directory':'/var/lib/qq-pilot'}
        (private/'credentials.json').write_text(json.dumps(credentials),encoding='utf-8')
        (private/'settings.json').write_text(json.dumps(settings),encoding='utf-8')
        compose=['docker','compose','--project-name',project,'--env-file',str(empty),'-f',str(config),'--profile','manual']
        try:
            run(compose+['config','--quiet'])
            smoke="import json,os; from qq_pilot.credentials import read_runtime_credentials; from qq_pilot.group import Journal; assert os.getuid()==10001; c=read_runtime_credentials(os.environ); assert c['MODEL_API_KEY']=='synthetic_not_live'; assert json.load(open(os.environ['QQ_SETTINGS_FILE']))['groups']==['synthetic-group']; assert not os.access('/app',os.W_OK); j=Journal('/var/lib/qq-pilot/events.sqlite3'); assert not j.uncertain(); print('Non-root mounted-file credentials and writable state volume verified.')"
            run(compose+['run','--rm','--no-deps','--pull','never','-T','--entrypoint','python','qq-pilot','-B','-c',smoke])
            run(compose+['create','--no-build','--pull','never','qq-pilot'])
            container=run(compose+['ps','--all','--quiet','qq-pilot'],capture=True).stdout.strip()
            detail=json.loads(run(['docker','inspect',container],capture=True).stdout)[0]
            host=detail['HostConfig']
            assert host['Memory']==host['MemorySwap']==256*1024*1024
            assert host['NanoCpus']==500000000 and host['PidsLimit']==64
            assert host['ReadonlyRootfs'] and host['CapDrop']==['ALL']
            assert 'no-new-privileges:true' in host['SecurityOpt']
            assert not host['PortBindings'] and host['NetworkMode']=='none'
            assert detail['Config']['User']=='10001:10001'
            assert host['RestartPolicy']['Name']=='no'
            run(compose+['run','--rm','--no-deps','--pull','never','-T','qq-pilot'])
            print('Default offline gate, Compose limits, non-root, no published ports and restart=no verified.')
        finally:
            # This random, disposable CI project contains synthetic data only.
            run(compose+['down','--volumes','--remove-orphans'])


if __name__=='__main__':
    main()
