import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from qq_pilot import guardian as guard
from qq_pilot.operations import read_object, write_json

BOT = 'a' * 64
WEBSITE = 'b' * 64


def detail():
    return {'Id': BOT, 'Config': {
        'Labels': {'com.docker.compose.project': 'qq-pilot', 'com.docker.compose.service': 'qq-pilot',
                   'com.docker.compose.oneoff': 'False'},
        'User': '10001:10001', 'Entrypoint': None, 'Cmd': ['python', '-B', '-m', 'qq_pilot.runtime'],
        'Env': ['QQ_ENABLE_LIVE=1', 'QQ_SETTINGS_FILE=/run/qq-settings.json', 'QQ_CREDENTIALS_FILE=/run/qq-credentials.json']},
        'HostConfig': {'RestartPolicy': {'Name': 'no'}, 'Memory': 268435456, 'MemorySwap': 268435456,
                       'NanoCpus': 500000000, 'PidsLimit': 64, 'ReadonlyRootfs': True,
                       'CapDrop': ['ALL'], 'SecurityOpt': ['no-new-privileges:true'],
                       'PortBindings': {}, 'Privileged': False},
        'Mounts': [{'Type': 'bind', 'Destination': '/run/qq-settings.json', 'RW': False},
                   {'Type': 'bind', 'Destination': '/run/qq-credentials.json', 'RW': False},
                   {'Type': 'volume', 'Name': 'qq-pilot_qq-state', 'Destination': '/var/lib/qq-pilot', 'RW': True}],
        'State': {'Running': True, 'ExitCode': 0, 'OOMKilled': False}}


@pytest.fixture
def setup(tmp_path):
    config = guard.GuardConfig(BOT, WEBSITE, tmp_path / 'control')
    config.control_directory.mkdir()
    clock = [1800000000.0]
    class FakeDocker:
        def __init__(self):
            self.bot_detail = detail()
            self.website = {'Id': WEBSITE, 'RestartCount': 0,
                            'State': {'Running': True, 'StartedAt': 'synthetic-start', 'Health': {'Status': 'healthy'}}}
            self.actions = []
            self.heartbeat = {'format': 1, 'pause_reason': None, 'journal_counts': {'uncertain': 0},
                              'runtime': {'started_at': clock[0], 'updated_at': clock[0], 'connected': True}}
        def bot(self):
            guard.check_bot(self.bot_detail, config)
            return copy.deepcopy(self.bot_detail)
        def inspect(self, container):
            assert container == WEBSITE
            return copy.deepcopy(self.website)
        def runtime(self):
            self.heartbeat['runtime']['updated_at'] = clock[0]
            return copy.deepcopy(self.heartbeat)
        def start(self):
            self.bot()
            self.actions.append(('start', BOT))
            self.bot_detail['State']['Running'] = True
            self.heartbeat['runtime']['started_at'] = clock[0]
        def stop(self):
            self.bot()
            if self.bot_detail['State']['Running']:
                self.actions.append(('stop', BOT))
            self.bot_detail['State']['Running'] = False
    docker = FakeDocker()
    def sleep(seconds): clock[0] += seconds
    instance = guard.Guardian(config, docker, memory=lambda: 1000, clock=lambda: clock[0], sleep=sleep)
    instance.started_at = clock[0]
    return instance, docker, clock


def test_low_memory_requires_two_consecutive_samples_and_latches(setup):
    instance, docker, _ = setup
    instance.memory = lambda: 200
    assert instance.tick() is None
    assert instance.tick() == 'low_memory'
    assert docker.actions == [('stop', BOT)]
    assert read_object(instance.halt_path)['reason'] == 'low_memory'


def test_memory_recovers_between_low_samples(setup):
    instance, _, _ = setup
    values = iter([200, 1000, 200])
    instance.memory = lambda: next(values)
    assert [instance.tick() for _ in range(3)] == [None, None, None]
    assert not instance.halt_path.exists()


@pytest.mark.parametrize('change,reason', [
    ('unhealthy', 'website_unhealthy'), ('restart', 'website_changed'), ('started_at', 'website_changed')])
def test_website_fault_stops_only_bot(setup, change, reason):
    instance, docker, _ = setup
    instance.tick()
    if change == 'unhealthy': docker.website['State']['Health']['Status'] = 'unhealthy'
    elif change == 'restart': docker.website['RestartCount'] = 1
    else: docker.website['State']['StartedAt'] = 'different-start'
    assert instance.tick() == reason
    assert docker.actions == [('stop', BOT)]


def test_oom_never_restarts(setup):
    instance, docker, _ = setup
    docker.bot_detail['State'].update(Running=False, ExitCode=137, OOMKilled=True)
    assert instance.tick() == 'bot_oom'
    assert not any(action == 'start' for action, _ in docker.actions)


def test_clean_external_stop_stays_stopped(setup):
    instance, docker, _ = setup
    docker.bot_detail['State']['Running'] = False
    assert instance.tick() == 'bot_stopped'


def test_transient_failure_gets_two_persisted_backoff_attempts_then_latches(setup):
    instance, docker, clock = setup
    for _ in range(2):
        docker.bot_detail['State'].update(Running=False, ExitCode=1)
        before = clock[0]
        assert instance.tick() is None
        assert clock[0] - before == 60
    assert len(read_object(instance.config.control_directory / 'recoveries.json')['attempts']) == 2
    docker.bot_detail['State'].update(Running=False, ExitCode=1)
    assert instance.tick() == 'restart_budget'
    assert len([action for action, _ in docker.actions if action == 'start']) == 2


def test_recovery_checks_resources_during_backoff(setup):
    instance, docker, _ = setup
    docker.bot_detail['State'].update(Running=False, ExitCode=1)
    instance.memory = lambda: 200
    assert instance.tick() == 'low_memory'
    assert not any(action == 'start' for action, _ in docker.actions)


@pytest.mark.parametrize('field', ['pause', 'uncertain'])
def test_uncertain_runtime_never_restarts(setup, field):
    instance, docker, _ = setup
    if field == 'pause': docker.heartbeat['pause_reason'] = 'uncertain_send'
    else: docker.heartbeat['journal_counts']['uncertain'] = 1
    assert instance.tick() == 'runtime_paused'
    assert docker.actions == [('stop', BOT)]


def test_reconnect_can_recover_before_deadline(setup):
    instance, docker, clock = setup
    docker.heartbeat['runtime']['connected'] = False
    assert instance.tick() is None
    clock[0] += 170
    docker.heartbeat['runtime']['connected'] = True
    assert instance.tick() is None
    assert not docker.actions
    assert read_object(instance.config.control_directory / 'guard-status.json')['phase'] == 'running'


def test_prolonged_disconnect_is_paused(setup):
    instance, docker, clock = setup
    docker.heartbeat['runtime']['connected'] = False
    assert instance.tick() is None
    clock[0] += 180
    assert instance.tick() == 'qq_disconnected'


def test_stale_heartbeat_after_startup_is_paused(setup):
    instance, docker, clock = setup
    docker.runtime = lambda: {'journal_counts': {}, 'runtime': None}
    assert instance.tick() is None
    clock[0] += 91
    assert instance.tick() == 'runtime_stale'


def test_existing_latch_survives_guard_restart(setup):
    instance, docker, _ = setup
    instance.halt('low_memory')
    docker.actions.clear()
    assert instance.run() == 'runtime_paused'
    assert docker.actions == []


@pytest.mark.parametrize('mutation', [
    lambda value: value.update(Id=WEBSITE),
    lambda value: value['Config']['Labels'].update({'com.docker.compose.project': 'website'}),
    lambda value: value['Config']['Labels'].update({'com.docker.compose.service': 'other'}),
    lambda value: value['Config']['Labels'].update({'com.docker.compose.oneoff': 'True'}),
    lambda value: value['HostConfig']['RestartPolicy'].update(Name='always'),
    lambda value: value['HostConfig'].update(Memory=2147483648),
    lambda value: value['HostConfig'].update(PortBindings={'1234/tcp': [{}]}),
    lambda value: value['HostConfig'].update(Privileged=True),
    lambda value: value['Config'].update(User='root'),
    lambda value: value['Mounts'].append({'Destination': '/var/run/docker.sock', 'RW': True}),
    lambda value: value['Mounts'][0].update(RW=True),
    lambda value: value['Config'].update(Entrypoint=['/bin/sh']),
    lambda value: value['Config'].update(Cmd=['python', '/run/old-one-shot.py']),
    lambda value: value['Config'].update(Env=['QQ_ENABLE_LIVE=0']),
    lambda value: value['Config']['Env'].append('MODEL_API_KEY=synthetic-private-value'),
])
def test_scope_or_limits_mismatch_prevents_any_docker_mutation(tmp_path, mutation):
    config = guard.GuardConfig(BOT, WEBSITE, tmp_path)
    data = detail()
    mutation(data)
    calls = []
    def execute(arguments, **kwargs):
        calls.append(arguments)
        return SimpleNamespace(stdout=json.dumps([data]))
    docker = guard.Docker(config, execute=execute)
    with pytest.raises(ValueError, match='scope_mismatch|invalid_inspection'): docker.stop()
    assert calls == [['docker', 'inspect', BOT]]
    with pytest.raises(ValueError): docker.start()
    assert all(call[:2] == ['docker', 'inspect'] for call in calls)


def test_mutations_recheck_id_and_never_use_shell(tmp_path):
    config = guard.GuardConfig(BOT, WEBSITE, tmp_path)
    calls = []
    def execute(arguments, **kwargs):
        assert 'shell' not in kwargs
        calls.append(arguments)
        return SimpleNamespace(stdout=json.dumps([detail()]) if arguments[1] == 'inspect' else '')
    docker = guard.Docker(config, execute=execute)
    docker.start()
    docker.stop()
    assert calls == [['docker', 'inspect', BOT], ['docker', 'start', BOT],
                     ['docker', 'inspect', BOT], ['docker', 'stop', '--time', '20', BOT]]


def test_config_requires_distinct_full_ids(tmp_path):
    path = tmp_path / 'config.json'
    value = {'format': 1, 'bot_id': BOT, 'website_id': WEBSITE, 'control_directory': str(tmp_path)}
    write_json(path, value)
    assert guard.GuardConfig.load(path).bot_id == BOT
    for change in ({'bot_id': 'short'}, {'website_id': BOT}, {'private': 'extra'}):
        write_json(path, {**value, **change})
        with pytest.raises(ValueError): guard.GuardConfig.load(path)


def test_cli_default_and_disabled_gate_do_not_query_docker(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'config.json'
    write_json(path, {'format': 1, 'bot_id': BOT, 'website_id': WEBSITE, 'control_directory': str(tmp_path)})
    monkeypatch.setattr(guard, 'Docker', lambda *args: pytest.fail('must not query Docker'))
    monkeypatch.delenv('QQ_ENABLE_LIVE', raising=False)
    guard.main(['--config', str(path)])
    guard.main(['--config', str(path), '--run'])
    assert '未启动' in capsys.readouterr().out


def test_memavailable_parsing(tmp_path):
    path = tmp_path / 'meminfo'
    path.write_text('MemTotal: 2000000 kB\nMemAvailable: 524288 kB\n')
    assert guard.available_memory(path) == 512


def test_guard_run_starts_only_after_two_healthy_samples_and_stops_on_signal(setup):
    instance, docker, clock = setup
    initial = clock[0]
    docker.bot_detail['State']['Running'] = False
    def sleep(seconds):
        clock[0] += seconds
        if clock[0] - initial >= 40:
            instance.stopping = True
    instance.sleep = sleep
    assert instance.run() == 'stopped'
    assert docker.actions == [('start', BOT), ('stop', BOT)]
    assert read_object(instance.config.control_directory / 'guard-status.json')['phase'] == 'stopped'


def test_startup_waits_for_website_health_before_starting_bot(setup):
    instance, docker, clock = setup
    initial = clock[0]
    docker.bot_detail['State']['Running'] = False
    docker.website['State']['Health']['Status'] = 'starting'
    def sleep(seconds):
        clock[0] += seconds
        if clock[0] - initial >= 20:
            docker.website['State']['Health']['Status'] = 'healthy'
        if clock[0] - initial >= 60:
            instance.stopping = True
    instance.sleep = sleep
    assert instance.run() == 'stopped'
    assert docker.actions == [('start', BOT), ('stop', BOT)]
    assert instance.samples >= 4


def test_unhealthy_website_at_boot_never_starts_bot(setup):
    instance, docker, clock = setup
    docker.bot_detail['State']['Running'] = False
    docker.website['State']['Health']['Status'] = 'unhealthy'
    assert instance.run() == 'website_unhealthy'
    assert not any(action == 'start' for action, _ in docker.actions)
    assert clock[0] >= 1800000090


def test_oom_record_on_startup_cannot_be_cleared_by_starting_again(setup):
    instance, docker, _ = setup
    docker.bot_detail['State'].update(Running=False, ExitCode=137, OOMKilled=True)
    assert instance.run() == 'bot_oom'
    assert docker.actions == []


def test_recovery_budget_survives_guardian_process_restart(setup):
    instance, docker, clock = setup
    write_json(instance.config.control_directory / 'recoveries.json',
               {'format': 1, 'attempts': [clock[0] - 20, clock[0] - 10]})
    assert instance.run() == 'restart_budget'
    assert docker.actions == [('stop', BOT)]


def test_temporary_missing_runtime_file_gets_startup_grace(setup):
    instance, docker, clock = setup
    def missing(): raise FileNotFoundError('private path must not leak')
    docker.runtime = missing
    assert instance.tick() is None
    clock[0] += 91
    assert instance.tick() == 'inspection_failed'


def test_scope_change_during_backoff_cannot_start_foreign_container(setup):
    instance, docker, clock = setup
    docker.bot_detail['State'].update(Running=False, ExitCode=1)
    def sleep(seconds):
        clock[0] += seconds
        docker.bot_detail['Config']['Labels']['com.docker.compose.project'] = 'other-project'
    instance.sleep = sleep
    with pytest.raises(ValueError, match='scope_mismatch'):
        instance.tick()
    assert docker.actions == []


def test_failed_stop_is_reported_as_failure_not_success(setup):
    instance, docker, _ = setup
    def stop_failed(): raise TimeoutError('private error body')
    docker.stop = stop_failed
    with pytest.raises(TimeoutError):
        instance.halt('low_memory')
    assert read_object(instance.halt_path)['reason'] == 'low_memory'
    assert read_object(instance.config.control_directory / 'guard-status.json')['phase'] == 'stop_failed'


def test_invalid_memory_sensor_halts_without_leaking_data(setup):
    instance, docker, _ = setup
    instance.memory = lambda: float('nan')
    assert instance.run() == 'guardian_error'
    assert not any(action == 'start' for action, _ in docker.actions)


def test_clear_halt_requires_review_stopped_bot_and_healthy_site(setup, monkeypatch):
    instance, docker, _ = setup
    config = instance.config
    path = config.control_directory / 'config.json'
    write_json(path, {'format': 1, 'bot_id': BOT, 'website_id': WEBSITE,
                     'control_directory': str(config.control_directory)})
    instance.halt('low_memory')
    monkeypatch.setattr(guard, 'Docker', lambda *args: docker)
    monkeypatch.setattr(guard, 'available_memory', lambda: 1000)
    with pytest.raises(ValueError, match='review_required'):
        guard.main(['--config', str(path), '--clear-halt'])
    docker.website['State']['Health']['Status'] = 'unhealthy'
    with pytest.raises(ValueError, match='resources_not_ready'):
        guard.main(['--config', str(path), '--clear-halt', '--acknowledge-reviewed'])
    assert instance.halt_path.exists()
    docker.website['State']['Health']['Status'] = 'healthy'
    guard.main(['--config', str(path), '--clear-halt', '--acknowledge-reviewed'])
    assert not instance.halt_path.exists()
    assert not any(action == 'start' for action, _ in docker.actions)


def test_host_modules_parse_with_ubuntu_2204_python_syntax():
    import ast
    root = Path(__file__).resolve().parents[1]
    for name in ('qq_pilot/guardian.py', 'qq_pilot/operations.py', 'qq_pilot/state.py', 'scripts/run_guardian.py'):
        ast.parse((root / name).read_text(encoding='utf-8'), feature_version=(3, 10))


def test_guard_status_returns_no_container_ids_and_reports_durable_latch(setup):
    instance, _, _ = setup
    instance.halt('low_memory')
    result = guard.guard_status(instance.config)
    assert result['halt_reason'] == 'low_memory'
    assert result['guard']['phase'] == 'halted'
    assert BOT not in json.dumps(result) and WEBSITE not in json.dumps(result)


def test_guard_status_rejects_extra_fields_and_untrusted_reason(setup):
    instance, _, _ = setup
    instance.publish('running')
    path = instance.config.control_directory / 'guard-status.json'
    value = read_object(path)
    value['private'] = 'do not echo'
    write_json(path, value)
    with pytest.raises(ValueError, match='invalid_guard_status'):
        guard.guard_status(instance.config)


@pytest.mark.parametrize('result', ['signal', 'exit-code', 'timeout', 'oom-kill', None])
def test_abnormal_systemd_exit_latches_and_stops_only_bot(setup, monkeypatch, result):
    instance, docker, _ = setup
    monkeypatch.setattr(guard, 'Docker', lambda *args: docker)
    assert guard.service_stop(instance.config, {'SERVICE_RESULT': result}) == 'guardian_failed'
    assert read_object(instance.halt_path)['reason'] == 'guardian_failed'
    assert docker.actions == [('stop', BOT)]
    docker.actions.clear()
    assert instance.run() == 'runtime_paused'
    assert docker.actions == []


def test_normal_systemd_stop_does_not_create_fault_latch(setup, monkeypatch):
    instance, docker, _ = setup
    monkeypatch.setattr(guard, 'Docker', lambda *args: docker)
    assert guard.service_stop(instance.config, {'SERVICE_RESULT': 'success'}) == 'stopped'
    assert not instance.halt_path.exists()
    assert docker.actions == [('stop', BOT)]


def test_systemd_cleanup_preserves_original_protection_reason(setup, monkeypatch):
    instance, docker, _ = setup
    instance.halt('website_unhealthy')
    monkeypatch.setattr(guard, 'Docker', lambda *args: docker)
    assert guard.service_stop(instance.config, {'SERVICE_RESULT': 'exit-code'}) == 'website_unhealthy'
    assert read_object(instance.halt_path)['reason'] == 'website_unhealthy'


def test_systemd_post_stop_template_uses_fault_aware_cleanup():
    unit = Path(__file__).resolve().parents[1] / 'deploy/qq-pilot-guard.service'
    assert 'guardian.json --service-stop' in unit.read_text(encoding='utf-8')


@pytest.mark.parametrize('fault', ['corrupt_latch', 'unwritable_latch'])
def test_failed_fault_metadata_still_attempts_scoped_stop(setup, monkeypatch, fault):
    instance, docker, _ = setup
    monkeypatch.setattr(guard, 'Docker', lambda *args: docker)
    if fault == 'corrupt_latch':
        instance.halt_path.write_text('invalid-json', encoding='utf-8')
    else:
        def denied(*args): raise PermissionError('synthetic metadata error')
        monkeypatch.setattr(guard, 'write_json', denied)
    with pytest.raises((ValueError, PermissionError)):
        guard.service_stop(instance.config, {'SERVICE_RESULT': 'signal'})
    assert docker.actions == [('stop', BOT)]
