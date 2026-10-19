"""Memory evidence for a local synthetic workload, never a Linux capacity claim."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import psutil

ROOT=Path(__file__).resolve().parents[1]
CHILD=r"""
import asyncio,json,sys,time
import psutil
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import httpx
from qq_pilot.runtime import prepare
from qq_pilot.proxy import ProxyConfig,TextProxy
from qq_pilot.group import GroupChat,Journal
from nonebot.adapters.qq import GroupAtMessageCreateEvent

def reply(req):
    return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'role':'model','parts':[{'text':'a'*900}]}}]})
async def main():
    driver=prepare([])
    await driver._startup()
    assert driver.bots=={} and driver.config.qq_bots==[]
    now=float(int(time.time()))
    proxy=TextProxy(ProxyConfig('gemini','https://synthetic.invalid/v1beta','proxy-model-alias','fake-key'),httpx.MockTransport(reply))
    core=GroupChat('synthetic-app',[f'group-{i}' for i in range(5)],Journal(Path(sys.argv[1])/'events.sqlite3',lambda:now),proxy.answer,lambda:now)
    assert core.activate()
    count=0
    async def send(**kwargs):
        nonlocal count
        assert kwargs['msg_type']==0 and kwargs['msg_seq']==1
        count+=1
        return {'id':'synthetic'}
    bot=SimpleNamespace(self_id='synthetic-app',post_group_messages=send)
    for i in range(300):
        ev=GroupAtMessageCreateEvent(id=f'msg-{i}',group_id='synthetic',group_openid=f'group-{i//60}',content='q'*2000,timestamp=datetime.fromtimestamp(now,timezone.utc).isoformat(),author={'id':str(i),'bot':False,'member_openid':f'member-{i}','member_role':'member'})
        assert (await core.handle(bot,ev))['status']=='submitted'
    assert count==300
    core.pause();await proxy.close();await driver._shutdown()
    info=psutil.Process().memory_info()
    print(json.dumps({'synthetic_messages':count,'real_qq_accounts':0,'real_model_requests':0,'payload_process_peak_working_set_mib':round(info.peak_wset/1048576,2)}))
asyncio.run(main())
"""

def main():
    target=Path(sys.argv[1]);target.mkdir(parents=True,exist_ok=True)
    results=[]
    for index in range(3):
        run_root=target/f'run-{index+1}'
        if run_root.exists():raise RuntimeError('fresh_profile_directory_required')
        run_root.mkdir()
        env={**os.environ,'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1','PYTHONIOENCODING':'utf-8'}
        child=subprocess.Popen([sys.executable,'-B','-c',CHILD,str(run_root)],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
        process=psutil.Process(child.pid);peak_rss=peak_private=0;max_processes=0;start=time.perf_counter()
        while child.poll() is None:
            try:
                processes=[process,*process.children(recursive=True)]
                snapshots=[]
                for item in processes:
                    try:snapshots.append(item.memory_info())
                    except psutil.NoSuchProcess:pass
                max_processes=max(max_processes,len(snapshots))
                peak_rss=max(peak_rss,sum(info.rss for info in snapshots))
                peak_private=max(peak_private,sum(getattr(info,'private',0) for info in snapshots))
            except psutil.NoSuchProcess:pass
            if time.perf_counter()-start>60:child.kill();raise RuntimeError('profile_timeout')
            time.sleep(.02)
        output,error=child.communicate()
        if child.returncode:raise RuntimeError('synthetic_profile_failed:'+error[-1200:])
        result=json.loads(output.strip().splitlines()[-1])
        results.append({'run':index+1,'peak_sampled_tree_working_set_mib':round(peak_rss/1048576,2),'peak_sampled_tree_private_bytes_mib':round(peak_private/1048576,2),'max_sampled_processes':max_processes,'seconds':round(time.perf_counter()-start,2),**result})
    report={'platform':'Windows Python 3.12 x64','kind':'local empty-account NoneBot startup + 300 synthetic group-at messages per run','runs':results,'limitations':['No Linux or Docker measurement','No QQ gateway/token exchange or real TLS/model network load','Short bounded workload, not long-running production peak','Whole process tree sampled every 20ms, including Windows venv launcher; working set differs from Docker cgroup memory']}
    (target/'memory-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()
