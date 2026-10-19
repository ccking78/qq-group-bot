"""Offline status and stopped-state backups; never imports the QQ or model SDK."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory, mkstemp
import time

from .state import exclusive_state

STATUSES = frozenset({'generating', 'dispatching', 'submitted', 'failed', 'canceled', 'uncertain'})
PAUSE_REASONS = frozenset({'uncertain_send', 'runtime_error', 'restored_snapshot'})
COLUMNS = ('id', 'digest', 'room', 'member', 'created', 'expires', 'status')


def write_json(path, value):
    """Atomically publish a private metadata file, with no exception contents."""
    path = Path(path)
    fd, name = mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, ensure_ascii=True, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def sync_directory(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def read_object(path):
    path = Path(path)
    if path.stat().st_size > 65536:
        raise ValueError('invalid_metadata')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('invalid_metadata')
    return value


def pause_state(directory):
    path = Path(directory) / 'pause.json'
    if not path.exists():
        return None
    value = read_object(path)
    if value.get('reason') not in PAUSE_REASONS or value.get('format') != 1:
        raise ValueError('invalid_pause')
    return value['reason']


def latch_pause(directory, reason):
    if reason not in PAUSE_REASONS:
        raise ValueError('invalid_pause')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # The live runtime holds the state lease; preserve an earlier pause reason.
    if not (directory / 'pause.json').exists():
        write_json(directory / 'pause.json', {'format': 1, 'reason': reason, 'created_at': time.time()})


def journal_connection(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=3)
    try:
        if tuple(row[1] for row in db.execute('PRAGMA table_info(events)')) != COLUMNS:
            raise ValueError('invalid_journal')
        return db
    except Exception:
        db.close()
        raise


def counts(db):
    result = {status: 0 for status in sorted(STATUSES)}
    for status, count in db.execute('SELECT status, count(*) FROM events GROUP BY status'):
        if status not in STATUSES:
            raise ValueError('invalid_journal_status')
        result[status] = count
    return result


def status(directory):
    """Read-only; do not instantiate Journal, recover rows, create files or expose IDs."""
    directory = Path(directory)
    with closing(journal_connection(directory / 'events.sqlite3')) as db:
        totals = counts(db)
    heartbeat = None
    path = directory / 'runtime-status.json'
    if path.exists():
        value = read_object(path)
        expected = {'format', 'updated_at', 'connected', 'active', 'busy', 'started_at'}
        if set(value) != expected or value['format'] != 1:
            raise ValueError('invalid_runtime_status')
        if any(type(value[key]) is not bool for key in ('connected', 'active', 'busy')):
            raise ValueError('invalid_runtime_status')
        if any(type(value[key]) not in (int, float) or not 0 < value[key] < 1e12
               for key in ('updated_at', 'started_at')):
            raise ValueError('invalid_runtime_status')
        heartbeat = value
    return {'format': 1, 'journal_counts': totals, 'pause_reason': pause_state(directory),
            'runtime': heartbeat}


class RuntimeStatus:
    def __init__(self, directory, clock=time.time):
        self.directory = Path(directory)
        self.clock = clock
        self.started = clock()
        self.connected = False

    def publish(self, core):
        write_json(self.directory / 'runtime-status.json', {
            'format': 1, 'updated_at': self.clock(), 'started_at': self.started,
            'connected': self.connected, 'active': bool(core.active), 'busy': bool(core.busy)})


def backup_state(directory, destination):
    """Require stopped runtime. Preserve uncertain/in-flight rows and durable pause."""
    directory, destination = Path(directory).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(directory):
        raise ValueError('invalid_backup_destination')
    # The parent must be an explicitly prepared private directory.
    with exclusive_state(directory):
        with closing(journal_connection(directory / 'events.sqlite3')) as source:
            if source.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise ValueError('invalid_journal')
            counts(source)
            reason = pause_state(directory)
            with TemporaryDirectory(prefix='.qq-backup-', dir=destination.parent) as temporary:
                staging = Path(temporary)
                snapshot = staging / 'events.sqlite3'
                fd = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                with closing(sqlite3.connect(snapshot)) as target:
                    source.backup(target)
                manifest = {'format': 1, 'created_at': time.time(), 'pause_reason': reason,
                            'sha256': hashlib.sha256(snapshot.read_bytes()).hexdigest()}
                write_json(staging / 'backup.json', manifest)
                # Reserve the name exclusively. Publish the manifest last; partial copies are invalid.
                destination.mkdir(mode=0o700)
                os.link(snapshot, destination / 'events.sqlite3')
                os.link(staging / 'backup.json', destination / 'backup.json')
                sync_directory(destination)
                sync_directory(destination.parent)
    return destination


def restore_state(source, directory, acknowledge_history_gap=False):
    """Restore only to a new journal and force review before it can be activated."""
    if not acknowledge_history_gap:
        raise ValueError('history_gap_requires_review')
    source, directory = Path(source).resolve(), Path(directory).resolve()
    manifest = read_object(source / 'backup.json')
    if set(manifest) != {'format', 'created_at', 'pause_reason', 'sha256'} or manifest['format'] != 1:
        raise ValueError('invalid_backup')
    if manifest['pause_reason'] is not None and manifest['pause_reason'] not in PAUSE_REASONS:
        raise ValueError('invalid_backup')
    snapshot = source / 'events.sqlite3'
    if hashlib.sha256(snapshot.read_bytes()).hexdigest() != manifest['sha256']:
        raise ValueError('backup_checksum_mismatch')
    with exclusive_state(directory):
        destination = directory / 'events.sqlite3'
        if destination.exists() or (directory / 'pause.json').exists():
            raise FileExistsError('state_exists')
        with closing(journal_connection(snapshot)) as original:
            if original.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise ValueError('invalid_journal')
            counts(original)
            with TemporaryDirectory(prefix='.qq-restore-', dir=directory) as temporary:
                staging = Path(temporary) / 'events.sqlite3'
                with closing(sqlite3.connect(staging)) as target:
                    original.backup(target)
                os.chmod(staging, 0o600)
                # Pause first: even an interrupted restore can never activate silently.
                latch_pause(directory, 'restored_snapshot')
                os.link(staging, destination)
                sync_directory(directory)
    return destination


def clear_pause(directory, acknowledge_reviewed=False):
    if not acknowledge_reviewed:
        raise ValueError('review_required')
    directory = Path(directory)
    with exclusive_state(directory):
        current = status(directory)
        if any(current['journal_counts'][key] for key in ('generating', 'dispatching', 'uncertain')):
            raise ValueError('unsettled_journal_requires_review')
        (directory / 'pause.json').unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线状态、停止后的备份与恢复；不连接 QQ 或模型')
    commands = parser.add_subparsers(dest='command')
    for name in ('status', 'backup', 'restore', 'clear-pause'):
        command = commands.add_parser(name)
        command.add_argument('--state-directory', type=Path, required=True)
        if name == 'backup':
            command.add_argument('--destination', type=Path, required=True)
        if name == 'restore':
            command.add_argument('--source', type=Path, required=True)
            command.add_argument('--acknowledge-history-gap', action='store_true')
        if name == 'clear-pause':
            command.add_argument('--acknowledge-reviewed', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'status':
        print(json.dumps(status(args.state_directory), sort_keys=True))
    elif args.command == 'backup':
        backup_state(args.state_directory, args.destination)
        print('已生成离线状态备份；不包含凭据或问答原文。')
    elif args.command == 'restore':
        restore_state(args.source, args.state_directory, args.acknowledge_history_gap)
        print('已恢复到新状态目录并锁定暂停；须核对备份后的历史缺口，不能直接上线。')
    elif args.command == 'clear-pause':
        clear_pause(args.state_directory, args.acknowledge_reviewed)
        print('已解除已核查的运行时暂停；未启动机器人，未修改事件处理状态。')
    else:
        parser.print_help()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('操作未完成；请核对停止状态、数据库、目标目录和核查标记。未输出私有内容。')
        raise SystemExit(1)
