import json
import os
from pathlib import Path
import pytest
from dotenv import dotenv_values
from qq_pilot.local import load_local, main


@pytest.fixture
def local_setup(tmp_path):
    private = tmp_path / 'private'; private.mkdir()
    (private/'qq.env').write_text('QQ_APP_ID=1900000000\nQQ_APP_SECRET=synthetic_qq_secret_12345\nQQ_BOTS=do-not-inject\n',encoding='utf-8')
    (private/'app.json').write_text(json.dumps({'app_id':'1900000000'}),encoding='utf-8')
    (private/'group-enrollment.json').write_text(json.dumps({'app_id':'1900000000','groups':['proven-synthetic-group']}),encoding='utf-8')
    (private/'proxy.env').write_text('MODEL_API_KEY="synthetic_proxy_secret"\nUNRELATED=do-not-inject\n',encoding='utf-8')
    settings = {'protocol':'openai','base_url':'https://synthetic.proxy.test/v1','model':'synthetic-model','groups':['proven-synthetic-group'],'state_directory':str(private/'state')}
    path=private/'local-settings.json'
    path.write_text(json.dumps(settings),encoding='utf-8')
    return private,path,settings


def test_local_load_exports_only_required_values(local_setup):
    private,path,_=local_setup
    values=load_local(path)
    assert set(values)=={'QQ_APP_ID','QQ_APP_SECRET','MODEL_API_KEY','QQ_SETTINGS_FILE'}
    assert values['QQ_APP_ID']=='1900000000'
    assert values['MODEL_API_KEY']=='synthetic_proxy_secret'


def test_default_local_launcher_never_reads_credentials(monkeypatch,capsys):
    from qq_pilot import local
    def forbidden(*args):raise AssertionError('must not read credentials')
    monkeypatch.setattr(local,'load_local',forbidden)
    main([])
    assert '未连接' in capsys.readouterr().out


@pytest.mark.parametrize('groups',[[],['different-group'],['proven-synthetic-group','second-group'],[''],['x'*201], 'proven-synthetic-group'])
def test_local_launcher_rejects_unproven_groups(local_setup,groups):
    _,path,settings=local_setup
    settings['groups']=groups;path.write_text(json.dumps(settings),encoding='utf-8')
    with pytest.raises(ValueError,match='unproven_group'):load_local(path)


@pytest.mark.parametrize('file',['app.json','group-enrollment.json'])
def test_local_launcher_rejects_other_app(local_setup,file):
    private,path,_=local_setup
    data=json.loads((private/file).read_text(encoding='utf-8'));data['app_id']='1900000001'
    (private/file).write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(ValueError,match='application_mismatch'):load_local(path)


def test_local_launcher_rejects_external_state(local_setup):
    _,path,settings=local_setup
    settings['state_directory']=str(path.parent.parent/'outside-state')
    path.write_text(json.dumps(settings),encoding='utf-8')
    with pytest.raises(ValueError,match='state_outside_private_directory'):load_local(path)


def test_launcher_restores_environment_even_on_failure(local_setup,monkeypatch):
    from qq_pilot import runtime
    _,path,_=local_setup
    monkeypatch.setenv('QQ_APP_ID','previous-value')
    monkeypatch.delenv('QQ_APP_SECRET',raising=False)
    monkeypatch.delenv('MODEL_API_KEY',raising=False)
    monkeypatch.delenv('QQ_ENABLE_LIVE',raising=False)
    def fake_run():
        assert os.environ['QQ_APP_ID']=='1900000000' and os.environ['QQ_ENABLE_LIVE']=='1'
        assert os.environ['MODEL_API_KEY']=='synthetic_proxy_secret'
        raise RuntimeError('synthetic stop')
    monkeypatch.setattr(runtime,'main',fake_run)
    with pytest.raises(RuntimeError,match='synthetic stop'):
        main(['--connect','--settings-file',str(path)])
    assert os.environ['QQ_APP_ID']=='previous-value'
    assert 'QQ_APP_SECRET' not in os.environ and 'MODEL_API_KEY' not in os.environ and 'QQ_ENABLE_LIVE' not in os.environ


def test_proxy_input_uses_quoted_file_and_no_overwrite(tmp_path,monkeypatch):
    from scripts import store_proxy_secret
    private=tmp_path/'deploy/private';private.mkdir(parents=True)
    (private/'group-enrollment.json').write_text('{}',encoding='utf-8')
    monkeypatch.setattr(store_proxy_secret,'ROOT',tmp_path)
    key='synthetic_$(never_execute)_"quoted"_\\slash'
    store_proxy_secret.save_secret(key)
    assert dotenv_values(private/'proxy.env',interpolate=False)['MODEL_API_KEY']==key
    with pytest.raises(FileExistsError):store_proxy_secret.save_secret('replacement')
    assert dotenv_values(private/'proxy.env',interpolate=False)['MODEL_API_KEY']==key


@pytest.mark.parametrize('secret',['','has space','has\nnewline','\x00control','nonascii密钥','x'*1001])
def test_proxy_input_rejects_invalid_headers(tmp_path,monkeypatch,secret):
    from scripts import store_proxy_secret
    monkeypatch.setattr(store_proxy_secret,'ROOT',tmp_path)
    with pytest.raises(ValueError,match='invalid_proxy_secret'):store_proxy_secret.save_secret(secret)
    assert not (tmp_path/'deploy/private/proxy.env').exists()


def test_proxy_input_requires_group_binding(tmp_path,monkeypatch):
    from scripts import store_proxy_secret
    monkeypatch.setattr(store_proxy_secret,'ROOT',tmp_path)
    with pytest.raises(ValueError,match='bind_group_first'):store_proxy_secret.save_secret('synthetic_key')


def test_explicit_model_key_replacement_is_atomic(tmp_path,monkeypatch):
    from scripts import store_proxy_secret
    private=tmp_path/'deploy/private';private.mkdir(parents=True)
    (private/'group-enrollment.json').write_text('{}',encoding='utf-8')
    monkeypatch.setattr(store_proxy_secret,'ROOT',tmp_path)
    store_proxy_secret.save_secret('synthetic_old_key')
    store_proxy_secret.save_secret('synthetic_new_key',replace=True)
    assert dotenv_values(private/'proxy.env',interpolate=False)['MODEL_API_KEY']=='synthetic_new_key'
    assert not (private/'proxy.env.pending').exists()


def test_invalid_key_replacement_keeps_existing_value(tmp_path,monkeypatch):
    from scripts import store_proxy_secret
    private=tmp_path/'deploy/private';private.mkdir(parents=True)
    (private/'group-enrollment.json').write_text('{}',encoding='utf-8')
    monkeypatch.setattr(store_proxy_secret,'ROOT',tmp_path)
    store_proxy_secret.save_secret('synthetic_old_key')
    with pytest.raises(ValueError):store_proxy_secret.save_secret('invalid key',replace=True)
    assert dotenv_values(private/'proxy.env',interpolate=False)['MODEL_API_KEY']=='synthetic_old_key'


def test_local_cockpit_key_loaded_only_when_explicitly_configured(local_setup):
    private, path, settings = local_setup
    settings.update(protocol='openai', base_url='https://api.deepseek.com', model='deepseek-flash', thinking='disabled',
                    cockpit={'base_url': 'http://127.0.0.1:59950/v1', 'model': 'gpt-6-luna', 'reasoning_effort': 'low'})
    path.write_text(json.dumps(settings), encoding='utf-8')
    (private/'cockpit.env').write_text('COCKPIT_API_KEY="synthetic-cockpit-key"\n', encoding='utf-8')
    assert load_local(path)['COCKPIT_API_KEY'] == 'synthetic-cockpit-key'


def test_model_route_probe_default_never_reads_credentials(monkeypatch, capsys):
    from scripts import check_model_route
    monkeypatch.setattr(check_model_route, 'read_runtime_credentials', lambda *args: pytest.fail('must stay offline'))
    check_model_route.main([])
    assert '--request' in capsys.readouterr().out
