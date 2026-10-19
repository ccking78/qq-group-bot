import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from qq_pilot.group import GroupChat, Journal
from qq_pilot import operations as ops
from qq_pilot.state import exclusive_state


@pytest.fixture
def state(tmp_path):
    directory = tmp_path / 'state'
    journal = Journal(directory / 'events.sqlite3')
    journal.claim('event-hash', 'question-hash', 'group-hash', 'member-hash')
    journal.mark('event-hash', 'submitted')
    return directory, journal


def test_status_is_read_only_and_contains_only_safe_metadata(state):
    directory, journal = state
    before = journal.path.read_bytes()
    result = ops.status(directory)
    assert result['journal_counts']['submitted'] == 1
    assert result['runtime'] is None and result['pause_reason'] is None
    assert journal.path.read_bytes() == before
    assert 'event-hash' not in json.dumps(result)
    assert set(directory.iterdir()) == {journal.path}


def test_missing_status_never_creates_directory(tmp_path):
    directory = tmp_path / 'missing'
    with pytest.raises(sqlite3.OperationalError):
        ops.status(directory)
    assert not directory.exists()


@pytest.mark.parametrize('value', [
    {'format': 1, 'private_field': 'do-not-leak'},
    {'format': 1, 'started_at': 1, 'updated_at': 2, 'active': 'yes', 'busy': False, 'connected': True},
    {'format': 1, 'started_at': 1, 'updated_at': float('nan'), 'active': True, 'busy': False, 'connected': True},
])
def test_invalid_heartbeat_is_rejected_without_echoing_values(state, value):
    directory, _ = state
    ops.write_json(directory / 'runtime-status.json', value)
    with pytest.raises(ValueError, match='invalid_runtime_status'):
        ops.status(directory)


def test_heartbeat_publishes_no_text_or_identity(state):
    directory, _ = state
    clock = [100.0]
    recorder = ops.RuntimeStatus(directory, clock=lambda: clock[0])
    recorder.connected = True
    recorder.publish(SimpleNamespace(active=True, busy=False, context={'private': 'question'}))
    value = ops.status(directory)['runtime']
    assert value == {'format': 1, 'started_at': 100.0, 'updated_at': 100.0,
                     'connected': True, 'active': True, 'busy': False}
    assert not (directory / 'runtime-status.json.pending').exists()


@pytest.mark.parametrize('event_status', sorted(ops.STATUSES))
def test_backup_restore_preserves_all_states_and_forces_pause(state, tmp_path, event_status):
    directory, journal = state
    journal.mark('event-hash', event_status)
    original = journal.path.read_bytes()
    destination = tmp_path / 'snapshot'
    ops.backup_state(directory, destination)
    assert journal.path.read_bytes() == original
    assert set(path.name for path in destination.iterdir()) == {'events.sqlite3', 'backup.json'}
    restored = tmp_path / 'new-state'
    ops.restore_state(destination, restored, acknowledge_history_gap=True)
    result = ops.status(restored)
    assert result['journal_counts'][event_status] == 1
    assert result['pause_reason'] == 'restored_snapshot'
    if event_status in ('generating', 'dispatching', 'uncertain'):
        with pytest.raises(ValueError, match='unsettled_journal_requires_review'):
            ops.clear_pause(restored, acknowledge_reviewed=True)
    else:
        ops.clear_pause(restored, acknowledge_reviewed=True)
        assert ops.status(restored)['pause_reason'] is None


def test_backup_requires_stopped_runtime_and_never_overwrites(state, tmp_path):
    directory, _ = state
    destination = tmp_path / 'snapshot'
    with exclusive_state(directory):
        with pytest.raises(sqlite3.OperationalError):
            ops.backup_state(directory, destination)
    assert not destination.exists()
    destination.mkdir()
    (destination / 'keep').write_text('keep')
    with pytest.raises(ValueError):
        ops.backup_state(directory, destination)
    assert (destination / 'keep').read_text() == 'keep'


def test_backup_rejects_source_subdirectory(state):
    directory, _ = state
    with pytest.raises(ValueError):
        ops.backup_state(directory, directory / 'snapshot')


def test_restore_requires_acknowledgement_and_refuses_existing_state(state, tmp_path):
    directory, journal = state
    snapshot = ops.backup_state(directory, tmp_path / 'snapshot')
    target = tmp_path / 'restored'
    with pytest.raises(ValueError, match='history_gap_requires_review'):
        ops.restore_state(snapshot, target)
    assert not target.exists()
    with pytest.raises(FileExistsError):
        ops.restore_state(snapshot, directory, True)
    assert ops.status(directory)['journal_counts']['submitted'] == 1


def test_backup_checksum_tampering_never_publishes_restored_state(state, tmp_path):
    directory, _ = state
    snapshot = ops.backup_state(directory, tmp_path / 'snapshot')
    with (snapshot / 'events.sqlite3').open('ab') as stream:
        stream.write(b'changed')
    target = tmp_path / 'restored'
    with pytest.raises(ValueError, match='backup_checksum_mismatch'):
        ops.restore_state(snapshot, target, True)
    assert not target.exists()


def test_latch_survives_journal_expiry_and_cannot_be_cleared_while_live(state):
    directory, journal = state
    journal.mark('event-hash', 'uncertain')
    ops.latch_pause(directory, 'uncertain_send')
    ops.latch_pause(directory, 'runtime_error')
    assert ops.pause_state(directory) == 'uncertain_send'
    journal.clock = lambda: 1e11
    journal.cleanup()
    assert journal.uncertain() and ops.pause_state(directory) == 'uncertain_send'
    journal.mark('event-hash', 'failed')
    journal.cleanup()
    assert not journal.uncertain() and ops.pause_state(directory) == 'uncertain_send'
    with exclusive_state(directory):
        with pytest.raises(sqlite3.OperationalError):
            ops.clear_pause(directory, True)
    with pytest.raises(ValueError, match='review_required'):
        ops.clear_pause(directory)


def test_unknown_journal_status_is_rejected(state):
    directory, journal = state
    journal.mark('event-hash', 'private-unknown-value')
    with pytest.raises(ValueError, match='invalid_journal_status'):
        ops.status(directory)


def test_default_operations_help_does_not_read_state(monkeypatch, capsys):
    monkeypatch.setattr(ops, 'status', lambda *args: pytest.fail('must not read real state'))
    ops.main([])
    assert 'backup' in capsys.readouterr().out


def test_runtime_paused_before_driver_or_proxy_is_constructed(state, monkeypatch):
    from qq_pilot import runtime
    directory, _ = state
    ops.latch_pause(directory, 'uncertain_send')
    monkeypatch.setattr(runtime, 'prepare', lambda *args: pytest.fail('must not create driver'))
    monkeypatch.setattr(runtime, 'build_proxy', lambda *args: pytest.fail('must not create client'))
    with pytest.raises(RuntimeError, match='runtime_paused'):
        runtime.run_live({'state_directory': str(directory)}, 'synthetic-app', 'synthetic-secret', None)


def test_crash_dispatch_is_latched_before_any_connection(state, monkeypatch):
    from qq_pilot import runtime
    directory, journal = state
    journal.mark('event-hash', 'dispatching')
    monkeypatch.setattr(runtime, 'prepare', lambda *args: pytest.fail('must not connect'))
    with pytest.raises(RuntimeError, match='runtime_paused'):
        runtime.run_live({'state_directory': str(directory)}, 'synthetic-app', 'synthetic-secret', None)
    assert ops.status(directory)['journal_counts']['uncertain'] == 1
    assert ops.pause_state(directory) == 'uncertain_send'


def test_runtime_reconnect_reactivates_but_uncertain_send_remains_paused(tmp_path, monkeypatch):
    from qq_pilot import runtime
    from test_pilot import event
    from datetime import datetime, timezone
    hooks = {}
    handler = []
    class Driver:
        def __getattr__(self, name):
            def register(callback):
                hooks[name] = callback
                return callback
            return register
    class Matcher:
        def handle(self):
            def register(callback):
                handler.append(callback)
                return callback
            return register
    class Proxy:
        def __init__(self, config): pass
        async def answer(self, text, history): return 'synthetic answer'
        async def close(self): pass
    monkeypatch.setattr(runtime, 'prepare', lambda *args: Driver())
    monkeypatch.setattr(runtime, 'build_proxy', lambda *args: Proxy(None))
    monkeypatch.setattr(runtime.nonebot, 'on_message', lambda **kwargs: Matcher())
    monkeypatch.setattr(runtime.nonebot, 'run', lambda: None)
    runtime.run_live({'state_directory': str(tmp_path), 'groups': ['allowed-group']},
                     'test-app', 'synthetic-secret', None)
    async def scenario():
        await hooks['on_startup']()
        bot = SimpleNamespace(self_id='test-app')
        async def send(**kwargs): raise TimeoutError('private transport body must not leak')
        bot.post_group_messages = send
        await hooks['on_bot_connect'](bot)
        assert ops.status(tmp_path)['runtime']['active']
        await hooks['on_bot_disconnect'](bot)
        assert not ops.status(tmp_path)['runtime']['active']
        await hooks['on_bot_connect'](bot)
        await handler[0](bot, event(timestamp=datetime.now(timezone.utc).isoformat()))
        assert ops.pause_state(tmp_path) == 'uncertain_send'
        await hooks['on_bot_connect'](bot)
        assert not ops.status(tmp_path)['runtime']['active']
        await hooks['on_shutdown']()
        assert not ops.status(tmp_path)['runtime']['connected']
    asyncio.run(scenario())


def test_expired_crash_dispatch_still_latches_before_network(tmp_path, monkeypatch):
    from qq_pilot import runtime
    journal = Journal(tmp_path / 'events.sqlite3', clock=lambda: 100.0)
    journal.claim('event-hash', 'body-hash', 'room-hash', 'member-hash')
    journal.mark('event-hash', 'dispatching')
    monkeypatch.setattr(runtime, 'prepare', lambda *args: pytest.fail('must not connect'))
    with pytest.raises(RuntimeError, match='runtime_paused'):
        runtime.run_live({'state_directory': str(tmp_path)}, 'synthetic-app', 'synthetic-secret', None)
    assert ops.status(tmp_path)['journal_counts']['uncertain'] == 1
    assert ops.pause_state(tmp_path) == 'uncertain_send'
