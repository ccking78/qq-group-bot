import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from nonebot.adapters.qq import C2CMessageCreateEvent, GroupAtMessageCreateEvent, GroupMessageCreateEvent
from qq_pilot.enroll import Enrollment, main, read_credentials

NOW = 1800000000.0


@pytest.fixture
def enrollment(tmp_path):
    clock = [NOW]
    core = Enrollment('1900000000', tmp_path / 'group-enrollment.json', lambda: clock[0])
    bot = SimpleNamespace(self_id='1900000000')
    def make(kind=GroupAtMessageCreateEvent, **changes):
        data = dict(id='synthetic-event', content=core.code,
                    timestamp=datetime.fromtimestamp(NOW, timezone.utc).isoformat(),
                    group_id='synthetic-group', group_openid='synthetic-openid',
                    author={'id':'synthetic-author','bot':False,'member_openid':'synthetic-member','member_role':'member'})
        data.update(changes)
        return kind(**data)
    return core, bot, make, clock


def test_nonce_binds_one_group_without_message_or_member_content(enrollment):
    core, bot, make, _ = enrollment
    assert core.accept(bot, make())
    receipt = json.loads(core.output.read_text(encoding='utf-8'))
    assert receipt['app_id'] == '1900000000' and receipt['groups'] == ['synthetic-openid']
    assert core.code not in core.output.read_text(encoding='utf-8')
    assert 'synthetic-author' not in core.output.read_text(encoding='utf-8')
    assert not core.accept(bot, make(group_openid='another-group'))


@pytest.mark.parametrize('change', [
    {'content':'ordinary question'}, {'to_me':False}, {'group_openid':''},
    {'timestamp':'invalid'}, {'timestamp':'2027-01-15T08:00:00'},
    {'timestamp':datetime.fromtimestamp(NOW-1,timezone.utc).isoformat()},
    {'timestamp':datetime.fromtimestamp(NOW+6,timezone.utc).isoformat()},
    {'attachments':[{'content_type':'image/png','url':'https://synthetic.invalid/image.png'}]},
    {'msg_elements':[{'content':'quoted'}]}, {'message_type':103},
    {'author':{'id':'bot','bot':True,'member_openid':'bot','member_role':'member'}},
])
def test_rejects_unproven_or_non_plain_group_message(enrollment, change):
    core, bot, make, _ = enrollment
    assert not core.accept(bot, make(**change))
    assert not core.output.exists()


@pytest.mark.parametrize('kind',[GroupMessageCreateEvent,C2CMessageCreateEvent])
def test_private_and_non_at_never_bind(enrollment, kind):
    core, bot, make, _ = enrollment
    changes = {'author':{'id':'private','user_openid':'private'}} if kind == C2CMessageCreateEvent else {}
    assert not core.accept(bot, make(kind, **changes))
    assert not core.output.exists()


def test_other_app_and_expiry(enrollment):
    core, bot, make, clock = enrollment
    bot.self_id='other-app'
    assert not core.accept(bot,make())
    bot.self_id='1900000000'; clock[0]+=300
    assert not core.accept(bot,make(timestamp=datetime.fromtimestamp(clock[0],timezone.utc).isoformat()))
    assert not core.output.exists()


def test_existing_receipt_never_overwritten(enrollment):
    core, bot, make, _ = enrollment
    core.output.write_text('existing-private-record',encoding='utf-8')
    with pytest.raises(FileExistsError): core.accept(bot,make())
    assert core.output.read_text(encoding='utf-8') == 'existing-private-record'


def test_default_enrollment_does_not_connect(capsys):
    main([])
    assert '未连接' in capsys.readouterr().out


def test_hidden_input_helper_saves_locally_without_overwrite(tmp_path, monkeypatch):
    from scripts import store_qq_secret
    private=tmp_path/'deploy/private'; private.mkdir(parents=True)
    (private/'app.json').write_text(json.dumps({'app_id':'1900000000'}),encoding='utf-8')
    (tmp_path/'config.example.json').write_text(json.dumps({'groups':[],'state_directory':'/unused','model':'placeholder'}),encoding='utf-8')
    monkeypatch.setattr(store_qq_secret,'ROOT',tmp_path)
    store_qq_secret.save_secret('synthetic_secret_123456789')
    assert read_credentials(private/'qq.env') == ('1900000000','synthetic_secret_123456789')
    settings=json.loads((private/'local-settings.json').read_text(encoding='utf-8'))
    assert settings['groups']==[] and settings['state_directory']==str(private/'state')
    with pytest.raises(FileExistsError): store_qq_secret.save_secret('different_secret_123456789')
    assert read_credentials(private/'qq.env')[1] == 'synthetic_secret_123456789'


@pytest.mark.parametrize('secret',['','too-short','contains newline\nsynthetic','$(shell_command)_123456'])
def test_credentials_helper_rejects_invalid_input(tmp_path, monkeypatch, secret):
    from scripts import store_qq_secret
    monkeypatch.setattr(store_qq_secret,'ROOT',tmp_path)
    with pytest.raises(ValueError): store_qq_secret.save_secret(secret)
    assert not (tmp_path/'deploy/private/qq.env').exists()


def test_real_framework_enrollment_dispatch_has_no_send_or_model(tmp_path):
    script = r"""
import asyncio,json,sys,time
from pathlib import Path
from datetime import datetime,timezone
import nonebot
from nonebot.adapters.qq import Adapter,Bot,GroupAtMessageCreateEvent
from nonebot.adapters.qq.config import BotInfo
from nonebot.message import handle_event
from qq_pilot.runtime import prepare
from qq_pilot.enroll import Enrollment,wire
from qq_pilot import runtime
class ForbiddenModel:
    def __init__(self,*args,**kwargs):raise AssertionError('model must not be instantiated')
runtime.build_proxy=ForbiddenModel
async def forbidden_send(**kwargs):raise AssertionError('must not send')
driver=prepare([])
core=Enrollment('1900000000',Path(sys.argv[1])/'receipt.json')
wire(driver,core)
bot=Bot(nonebot.get_adapter(Adapter),'1900000000',BotInfo(id='1900000000',secret='synthetic'))
bot.post_group_messages=forbidden_send
async def scenario():
    event=GroupAtMessageCreateEvent(id='synthetic',content=core.code,timestamp=datetime.now(timezone.utc).isoformat(),group_id='synthetic',group_openid='synthetic-openid',author={'id':'synthetic','bot':False,'member_openid':'synthetic','member_role':'member'})
    await handle_event(bot,event)
asyncio.run(scenario())
assert core.done and driver.should_exit.is_set()
assert json.loads(core.output.read_text())['groups']==['synthetic-openid']
print('offline enrollment dispatcher verified')
"""
    child=subprocess.run([sys.executable,'-B','-c',script,str(tmp_path)],
                         cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,
                         encoding='utf-8',timeout=20,
                         env={**os.environ,'PYTHONIOENCODING':'utf-8','PYTHONDONTWRITEBYTECODE':'1'})
    assert child.returncode == 0, child.stderr
    assert 'offline enrollment dispatcher verified' in child.stdout
