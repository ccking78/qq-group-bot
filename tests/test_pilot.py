import asyncio
import json
import sqlite3
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import httpx
import pytest
from nonebot.adapters.qq import GroupAtMessageCreateEvent,GroupMessageCreateEvent,C2CMessageCreateEvent,Bot
from qq_pilot.group import GroupChat,Journal
from qq_pilot.proxy import ProxyConfig,TextProxy,ModelError

NOW=1800000000.0

def event(kind=GroupAtMessageCreateEvent,**changes):
    data=dict(id='synthetic-message',content='合成问题',timestamp=datetime.fromtimestamp(NOW,timezone.utc).isoformat(),group_id='group-platform-id',group_openid='allowed-group',author={'id':'synthetic-author','bot':False,'member_openid':'synthetic-member','member_role':'member'})
    data.update(changes)
    return kind(**data)

@pytest.fixture
def policy(tmp_path):
    now=[NOW];calls=[];sends=[]
    async def answer(text,history):calls.append((text,history));return '合成回答'
    async def send(**kwargs):sends.append(kwargs);return {'id':'synthetic-submitted'}
    bot=SimpleNamespace(self_id='test-app',post_group_messages=send)
    journal=Journal(tmp_path/'events.sqlite3',lambda:now[0])
    core=GroupChat('test-app',['allowed-group'],journal,answer,lambda:now[0]);assert core.activate()
    return core,bot,now,calls,sends

def run(awaitable):return asyncio.run(awaitable)

def test_real_official_group_at_event_and_send_parameters(policy):
    core,bot,_,calls,sends=policy
    ev=event();assert ev.is_tome();assert ev.get_plaintext()=='合成问题'
    assert run(core.handle(bot,ev))=={'status':'submitted'}
    assert calls==[('合成问题',[])]
    assert sends==[{'group_openid':'allowed-group','msg_type':0,'content':'合成回答','msg_id':'synthetic-message','msg_seq':1}]
    assert run(core.handle(bot,ev))['reason']=='duplicate'
    assert len(calls)==len(sends)==1

@pytest.mark.parametrize('change,reason',[
    ({'group_openid':'other-group'},'other_group'),
    ({'content':'   '},'invalid_text'),
    ({'content':'x'*2001},'invalid_text'),
    ({'timestamp':'invalid'},'invalid_time'),
    ({'timestamp':'2027-01-15T08:00:00'},'invalid_time'),
    ({'timestamp':datetime.fromtimestamp(NOW-121,timezone.utc).isoformat()},'stale'),
    ({'timestamp':datetime.fromtimestamp(NOW+6,timezone.utc).isoformat()},'stale'),
    ({'attachments':[{'content_type':'image/png','url':'https://media.invalid/p.png'}]},'non_plain_text'),
    ({'msg_elements':[{'content':'quoted content'}]},'non_plain_text'),
    ({'message_type':103},'non_plain_text'),
    ({'author':{'id':'bot','bot':True,'member_openid':'bot-member','member_role':'member'}},'invalid_sender'),
    ({'to_me':False},'not_group_at'),
])
def test_rejections_never_call_model_or_send(policy,change,reason):
    core,bot,_,calls,sends=policy
    assert run(core.handle(bot,event(**change)))['reason']==reason
    assert calls==sends==[]

@pytest.mark.parametrize('kind',[GroupMessageCreateEvent,C2CMessageCreateEvent])
def test_non_at_or_private_rejected(policy,kind):
    core,bot,_,calls,sends=policy
    ev=event(kind=kind,author={'id':'author','user_openid':'private-user'}) if kind==C2CMessageCreateEvent else event(kind=kind)
    assert run(core.handle(bot,ev))['reason']=='not_group_at'
    assert calls==sends==[]

def test_other_app_and_paused(policy):
    core,bot,_,calls,sends=policy
    bot.self_id='other-app';assert run(core.handle(bot,event()))['reason']=='other_app'
    bot.self_id='test-app';core.pause();assert run(core.handle(bot,event()))['reason']=='paused'
    assert calls==sends==[]

def test_conflict_and_member_rate(policy):
    core,bot,_,calls,sends=policy
    run(core.handle(bot,event()))
    assert run(core.handle(bot,event(content='changed')))['reason']=='identity_conflict'
    assert run(core.handle(bot,event(id='second')))['reason']=='member_rate_limit'
    assert len(calls)==len(sends)==1

def test_group_rate_limit_60(policy):
    core,bot,_,calls,sends=policy
    for i in range(60):
        author={'id':str(i),'bot':False,'member_openid':'member-'+str(i),'member_role':'member'}
        assert run(core.handle(bot,event(id=str(i),author=author)))['status']=='submitted'
    assert run(core.handle(bot,event(id='over-limit',author={'id':'last','bot':False,'member_openid':'last','member_role':'member'})))['reason']=='group_rate_limit'
    assert len(calls)==len(sends)==60

def test_context_isolated_and_expired(policy):
    core,bot,now,calls,sends=policy
    run(core.handle(bot,event()))
    now[0]+=11
    run(core.handle(bot,event(id='second',timestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat())))
    assert calls[-1][1]==[('合成问题','合成回答')]
    run(core.handle(bot,event(id='other-member',author={'id':'other','bot':False,'member_openid':'other','member_role':'member'},timestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat())))
    assert calls[-1][1]==[]
    now[0]+=901
    run(core.handle(bot,event(id='later',timestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat())))
    assert calls[-1][1]==[]
    body=core.journal.path.read_bytes();assert '合成问题'.encode() not in body and '合成回答'.encode() not in body

def test_pause_and_busy_cannot_send_old_result(policy):
    core,bot,_,calls,sends=policy
    async def scenario():
        entered=asyncio.Event();release=asyncio.Event()
        async def slow(text,history):entered.set();await release.wait();return '合成回答'
        core.answer=slow
        pending=asyncio.create_task(core.handle(bot,event()))
        await entered.wait()
        assert (await core.handle(bot,event(id='busy')))['reason']=='busy'
        core.pause();core.activate();release.set()
        assert await pending=={'status':'canceled'}
    run(scenario());assert sends==[]

def test_unknown_send_persists_pause_and_no_replay(policy):
    core,bot,now,calls,sends=policy
    async def broken(**kwargs):sends.append(kwargs);raise TimeoutError('private-error')
    bot.post_group_messages=broken
    assert run(core.handle(bot,event()))=={'status':'uncertain'}
    assert not core.active and not core.activate()
    reopened=Journal(core.journal.path,lambda:now[0]);assert reopened.uncertain()
    fresh=GroupChat('test-app',['allowed-group'],reopened,core.answer,lambda:now[0]);assert not fresh.activate()
    assert len(calls)==len(sends)==1

def test_crash_dispatching_survives_expiry_until_review(policy):
    core,bot,now,_,_=policy
    run(core.handle(bot,event()));
    with core.journal.connect() as db:db.execute("UPDATE events SET status='dispatching'")
    reopened=Journal(core.journal.path,lambda:now[0]);assert reopened.uncertain()
    now[0]+=30*86400+1;reopened.cleanup();assert reopened.uncertain()

def test_model_failure_is_not_retried(policy):
    core,bot,_,calls,sends=policy
    async def failed(text,history):calls.append(text);raise RuntimeError('private-provider-body')
    core.answer=failed
    assert run(core.handle(bot,event()))=={'status':'failed'}
    assert run(core.handle(bot,event()))['reason']=='duplicate'
    assert len(calls)==1 and sends==[]

@pytest.mark.parametrize('reply',['', 'x'*901,'<@123>','@所有人'])
def test_output_validation(policy,reply):
    core,bot,_,_,sends=policy
    async def answer(text,history):return reply
    core.answer=answer
    assert run(core.handle(bot,event()))['status']=='failed';assert sends==[]

@pytest.mark.parametrize('protocol',['openai','gemini'])
def test_both_http_contracts_and_no_tools(protocol):
    calls=[]
    def handler(request):
        calls.append(request);data=json.loads(request.content)
        assert 'tools' not in data and 'tool_choice' not in data
        assert 'test-key' not in str(request.url)
        if protocol=='openai':
            assert request.url.path=='/v1/chat/completions';assert request.headers['authorization']=='Bearer test-key'
            assert data['model']=='proxy-model-alias' and data['stream'] is False
            assert [m['role'] for m in data['messages']]==['system','user','assistant','user']
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'合成回答'}}]})
        assert request.url.path=='/v1beta/models/proxy-model-alias:generateContent';assert request.headers['x-goog-api-key']=='test-key'
        assert [m['role'] for m in data['contents']]==['user','model','user']
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'role':'model','parts':[{'thought':True,'text':'private reasoning'},{'text':'合成回答'}]}}]})
    async def scenario():
        proxy=TextProxy(ProxyConfig(protocol,'https://proxy.example/'+('v1' if protocol=='openai' else 'v1beta'),'proxy-model-alias','test-key'),httpx.MockTransport(handler))
        try:assert await proxy.answer('合成问题',[('previous question','previous answer')])=='合成回答'
        finally:await proxy.close()
    run(scenario());assert len(calls)==1

@pytest.mark.parametrize('protocol',['openai','gemini'])
@pytest.mark.parametrize('status',[302,400,429,503])
def test_http_failure_no_retry_or_redirect(protocol,status):
    calls=[]
    def handler(request):calls.append(request);return httpx.Response(status,headers={'location':'https://other.invalid/'},json={'error':'private-body test-key'})
    async def scenario():
        proxy=TextProxy(ProxyConfig(protocol,'https://proxy.example/v1','proxy-model-alias','test-key'),httpx.MockTransport(handler))
        try:
            with pytest.raises(ModelError,match='^model_request_failed$'):await proxy.answer('合成问题')
        finally:await proxy.close()
    run(scenario());assert len(calls)==1

@pytest.mark.parametrize('protocol',['openai','gemini'])
@pytest.mark.parametrize('failure',['timeout','huge','tool','truncated','empty','json','thought_only'])
def test_invalid_provider_results(protocol,failure):
    calls=[]
    def handler(request):
        calls.append(request)
        if failure=='timeout':raise httpx.ReadTimeout('test-key private-network-error')
        if failure=='huge':return httpx.Response(200,content=b'x'*65537)
        if failure=='json':return httpx.Response(200,content=b'not json')
        if protocol=='openai':
            msg={'role':'assistant','content':'answer'};finish='stop'
            if failure=='tool':msg['tool_calls']=[]
            if failure=='truncated':finish='length'
            if failure in {'empty','thought_only'}:msg['content']=''
            return httpx.Response(200,json={'choices':[{'finish_reason':finish,'message':msg}]})
        parts=[{'text':'answer'}];finish='STOP'
        if failure=='tool':parts=[{'functionCall':{'name':'run'}}]
        if failure=='truncated':finish='MAX_TOKENS'
        if failure=='empty':parts=[]
        if failure=='thought_only':parts=[{'text':'private','thought':True}]
        return httpx.Response(200,json={'candidates':[{'finishReason':finish,'content':{'role':'model','parts':parts}}]})
    async def scenario():
        proxy=TextProxy(ProxyConfig(protocol,'https://proxy.example/v1','alias','test-key'),httpx.MockTransport(handler))
        try:
            with pytest.raises(ModelError,match='^model_request_failed$'):await proxy.answer('question')
        finally:await proxy.close()
    run(scenario());assert len(calls)==1

@pytest.mark.parametrize('base',['http://remote.example/v1','https://user:pass@proxy.example/v1','https://proxy.example/v1?key=abc','https://proxy.example/v1#fragment'])
def test_bad_endpoint_config(base):
    with pytest.raises(ModelError):ProxyConfig('openai',base,'alias','fake-key')

def test_real_nonebot_prepare_empty_accounts_and_no_server():
    from qq_pilot.runtime import prepare
    driver=prepare([])
    from nonebot.internal.driver import ASGIMixin,HTTPClientMixin,WebSocketClientMixin
    assert isinstance(driver,HTTPClientMixin) and isinstance(driver,WebSocketClientMixin)
    assert not isinstance(driver,ASGIMixin)
    assert driver.config.qq_bots==[] and driver.bots=={}

def test_runtime_default_does_not_connect(monkeypatch,capsys):
    from qq_pilot.runtime import main
    monkeypatch.delenv('QQ_ENABLE_LIVE',raising=False)
    main();assert '未连接' in capsys.readouterr().out

def test_official_bot_send_preserves_message_and_group():
    calls=[]
    async def capture(**kwargs):calls.append(kwargs);return {}
    fake=SimpleNamespace(send_to_group=capture)
    run(Bot.send(fake,event(),'合成回答'))
    assert calls[0]['group_openid']=='allowed-group' and calls[0]['msg_id']=='synthetic-message' and calls[0]['msg_seq']==1


def test_state_lease_blocks_second_process_and_releases(tmp_path):
    import os
    import subprocess
    import sys
    from qq_pilot.state import exclusive_state
    script = "from qq_pilot.state import exclusive_state; import sys; c=exclusive_state(sys.argv[1]); c.__enter__()"
    options = dict(cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding='utf-8',
                   env={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1', 'PYTHONIOENCODING':'utf-8'}, timeout=20)
    with exclusive_state(tmp_path):
        locked = subprocess.run([sys.executable, '-B', '-c', script, str(tmp_path)], **options)
        assert locked.returncode != 0 and 'database is locked' in locked.stderr
    released = subprocess.run([sys.executable, '-B', '-c', script, str(tmp_path)], **options)
    assert released.returncode == 0


def test_disconnect_during_send_does_not_restore_context(policy):
    core, bot, _, _, sends = policy
    async def disconnected_send(**kwargs):
        sends.append(kwargs)
        core.pause()
    bot.post_group_messages = disconnected_send
    assert run(core.handle(bot, event())) == {'status':'submitted'}
    assert core.context == {} and not core.active


def test_real_framework_dispatch_uses_runtime_matcher(tmp_path, monkeypatch):
    import nonebot
    from nonebot.adapters.qq import Adapter
    from nonebot.adapters.qq.config import BotInfo
    from nonebot.message import handle_event
    from qq_pilot import runtime
    model_calls, sends = [], []

    class FakeProxy:
        def __init__(self, config): pass
        async def answer(self, text, history):
            model_calls.append((text, history))
            return '合成框架回答'
        async def close(self): pass

    monkeypatch.setattr(runtime, 'build_proxy', lambda *args: FakeProxy(None))
    monkeypatch.setattr(nonebot, 'run', lambda: None)
    runtime.run_live({'groups':['allowed-group'], 'state_directory':str(tmp_path)},
                     'test-app', 'synthetic-secret', None)
    bot = Bot(nonebot.get_adapter(Adapter), 'test-app',
              BotInfo(id='test-app', secret='synthetic-secret'))
    async def send(**kwargs): sends.append(kwargs); return {'id':'synthetic'}
    monkeypatch.setattr(bot, 'post_group_messages', send)

    async def scenario():
        ev = event(timestamp=datetime.now(timezone.utc).isoformat())
        await handle_event(bot, ev)
        await handle_event(bot, ev)
        await handle_event(bot, event(kind=GroupMessageCreateEvent,
                                     timestamp=datetime.now(timezone.utc).isoformat()))
        await handle_event(bot, event(kind=C2CMessageCreateEvent,
                                     author={'id':'private','user_openid':'private-user'},
                                     timestamp=datetime.now(timezone.utc).isoformat()))
    run(scenario())
    assert model_calls == [('合成问题', [])]
    assert len(sends) == 1 and sends[0]['group_openid'] == 'allowed-group'
    assert sends[0]['msg_id'] == 'synthetic-message' and sends[0]['content'] == '合成框架回答'


@pytest.mark.parametrize('completed_status', ['submitted', 'failed', 'canceled'])
def test_completed_journal_records_still_expire_after_30_days(policy, completed_status):
    core, _, now, _, _ = policy
    core.journal.claim('event-hash', 'body-hash', 'room-hash', 'member-hash')
    core.journal.mark('event-hash', completed_status)
    now[0] += 30 * 86400 + 1
    core.journal.cleanup()
    with core.journal.connect() as db:
        assert db.execute('SELECT count(*) FROM events').fetchone()[0] == 0
