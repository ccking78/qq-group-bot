import json
import sqlite3
from pathlib import Path

import pytest

from qq_pilot.credentials import CREDENTIAL_KEYS, read_runtime_credentials
from qq_pilot.group import Journal
from qq_pilot.migration import export_local, import_journal, main
from qq_pilot.state import exclusive_state

NOW=1800000000


@pytest.fixture
def setup(tmp_path):
    private=tmp_path/'private'
    private.mkdir()
    (private/'qq.env').write_text('QQ_APP_ID=1900000000\nQQ_APP_SECRET=synthetic_qq_secret_12345\n',encoding='utf-8')
    (private/'app.json').write_text(json.dumps({'app_id':'1900000000'}),encoding='utf-8')
    (private/'group-enrollment.json').write_text(json.dumps({'app_id':'1900000000','groups':['proven-synthetic-group']}),encoding='utf-8')
    (private/'proxy.env').write_text('MODEL_API_KEY="synthetic_proxy_key"\n',encoding='utf-8')
    settings={'protocol':'openai','base_url':'https://synthetic.proxy.test/v1','model':'synthetic-model','thinking':'disabled','groups':['proven-synthetic-group'],'state_directory':str(private/'state'),'unexpected_private_field':'must-not-export'}
    settings_path=private/'local-settings.json'
    settings_path.write_text(json.dumps(settings),encoding='utf-8')
    journal=Journal(private/'state/events.sqlite3',lambda:NOW)
    assert journal.claim('event-hash','body-hash','room-hash','member-hash') is None
    journal.mark('event-hash','submitted')
    return private,settings_path,journal


def test_export_round_trip_preserves_binding_credentials_and_duplicate_history(setup,tmp_path):
    private,path,journal=setup
    source_bytes=journal.path.read_bytes()
    exported=export_local(path)
    settings=json.loads((exported/'settings.json').read_text(encoding='utf-8'))
    assert settings=={'protocol':'openai','base_url':'https://synthetic.proxy.test/v1','model':'synthetic-model','thinking':'disabled','groups':['proven-synthetic-group'],'state_directory':'/var/lib/qq-pilot'}
    credentials=read_runtime_credentials({'QQ_CREDENTIALS_FILE':str(exported/'credentials.json')})
    assert set(credentials)==CREDENTIAL_KEYS
    assert credentials['MODEL_API_KEY']=='synthetic_proxy_key'
    assert json.loads((exported/'export.json').read_text())['default_live'] is False
    restored=import_journal(exported/'events.sqlite3',tmp_path/'restored-state')
    assert restored.is_file()
    restored_journal=Journal(restored,lambda:NOW)
    assert restored_journal.claim('event-hash','body-hash','room-hash','member-hash')=='duplicate'
    assert journal.path.read_bytes()==source_bytes


@pytest.mark.parametrize('status',['generating','dispatching','uncertain'])
def test_export_rejects_unsettled_events_without_changing_source(setup,status):
    private,path,journal=setup
    journal.mark('event-hash',status)
    previous=journal.path.read_bytes()
    with pytest.raises(ValueError,match='unsettled_journal'):export_local(path)
    assert not (private/'ecs-export').exists()
    assert journal.path.read_bytes()==previous


def test_export_refuses_existing_destination(setup):
    private,path,_=setup
    destination=private/'ecs-export'
    destination.mkdir()
    marker=destination/'keep.txt';marker.write_text('keep')
    with pytest.raises(FileExistsError):export_local(path)
    assert marker.read_text()=='keep'


def test_export_requires_stopped_local_runtime(setup):
    private,path,_=setup
    with exclusive_state(private/'state'):
        with pytest.raises(sqlite3.OperationalError):export_local(path)
    assert not (private/'ecs-export').exists()


def test_export_requires_proven_group(setup):
    private,path,_=setup
    settings=json.loads(path.read_text());settings['groups']=['different-group']
    path.write_text(json.dumps(settings))
    with pytest.raises(ValueError,match='unproven_group'):export_local(path)
    assert not (private/'ecs-export').exists()


def test_import_refuses_existing_state(setup,tmp_path):
    _,_,journal=setup
    target=tmp_path/'existing';target.mkdir()
    original=target/'events.sqlite3';original.write_bytes(b'keep original state')
    with pytest.raises(FileExistsError):import_journal(journal.path,target)
    assert original.read_bytes()==b'keep original state'


def test_import_rejects_uncertain_history(setup,tmp_path):
    _,_,journal=setup;journal.mark('event-hash','uncertain')
    target=tmp_path/'restored'
    with pytest.raises(ValueError,match='unsettled_journal'):import_journal(journal.path,target)
    assert not (target/'events.sqlite3').exists()


def test_import_requires_stopped_target(setup,tmp_path):
    _,_,journal=setup
    target=tmp_path/'restored'
    with exclusive_state(target):
        with pytest.raises(sqlite3.OperationalError):import_journal(journal.path,target)
    assert not (target/'events.sqlite3').exists()


def test_import_refuses_invalid_database(tmp_path):
    source=tmp_path/'invalid.sqlite3'
    source.write_bytes(b'not a database')
    with pytest.raises(sqlite3.DatabaseError):import_journal(source,tmp_path/'restored')
    assert not (tmp_path/'restored/events.sqlite3').exists()


def test_credentials_file_takes_precedence_and_preserves_json_characters(tmp_path):
    path=tmp_path/'credentials.json'
    values={'QQ_APP_ID':'1900000000','QQ_APP_SECRET':'synthetic_qq_secret_12345','MODEL_API_KEY':'synthetic_$(never_execute)_"quote"_\\slash'}
    path.write_text(json.dumps(values))
    assert read_runtime_credentials({'QQ_CREDENTIALS_FILE':str(path),'MODEL_API_KEY':'wrong-env-key'})==values


@pytest.mark.parametrize('change',[{'EXTRA':'unexpected'},{'QQ_APP_ID':'not-an-id'},{'MODEL_API_KEY':None},{'QQ_APP_SECRET':'too-short'}])
def test_runtime_credentials_file_rejects_bad_shape(setup,change):
    _,path,_=setup
    exported=export_local(path)
    credential_path=exported/'credentials.json'
    values=json.loads(credential_path.read_text());values.update(change)
    credential_path.write_text(json.dumps(values))
    with pytest.raises(ValueError,match='invalid_credentials_file'):
        read_runtime_credentials({'QQ_CREDENTIALS_FILE':str(credential_path)})


def test_default_migration_does_not_read_private_files(monkeypatch,capsys):
    from qq_pilot import migration
    def forbidden(*args):raise AssertionError('must not read private files')
    monkeypatch.setattr(migration,'load_local',forbidden)
    main([])
    assert 'export' in capsys.readouterr().out
