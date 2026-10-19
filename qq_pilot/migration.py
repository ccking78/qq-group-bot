"""Offline, no-overwrite transfer of the proven group and its event journal."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .local import load_local
from .state import exclusive_state

from .credentials import CREDENTIAL_KEYS


def write_private(path, body):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(body)


def checked_source(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError('invalid_journal')
        columns = tuple(row[1] for row in db.execute('PRAGMA table_info(events)'))
        if columns != ('id', 'digest', 'room', 'member', 'created', 'expires', 'status'):
            raise ValueError('invalid_journal')
        if db.execute("SELECT 1 FROM events WHERE status NOT IN ('failed','submitted') LIMIT 1").fetchone():
            raise ValueError('unsettled_journal')
        return db
    except Exception:
        db.close()
        raise


def backup(source, destination):
    write_private(destination, b'')
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    finally:
        target.close()


def export_local(settings_path):
    settings_path = Path(settings_path).resolve()
    values = load_local(settings_path)
    if values.get('COCKPIT_API_KEY') is not None:
        raise ValueError('cockpit_requires_ecs_private_endpoint_setup')
    settings = json.loads(settings_path.read_text(encoding='utf-8'))
    private = settings_path.parent
    destination = private / 'ecs-export'
    if destination.exists():
        raise FileExistsError('export_exists')
    with exclusive_state(settings['state_directory']):
        source = checked_source(Path(settings['state_directory']) / 'events.sqlite3')
        try:
            with TemporaryDirectory(prefix='.ecs-export-', dir=private) as temporary:
                staging = Path(temporary).resolve()
                if not staging.is_relative_to(private):
                    raise ValueError('export_outside_private_directory')
                credentials = {key: values[key] for key in CREDENTIAL_KEYS}
                original = settings
                settings = {key: original[key] for key in ('protocol','base_url','model','groups')}
                if original.get('thinking') is not None:
                    settings['thinking'] = original['thinking']
                settings['state_directory'] = '/var/lib/qq-pilot'
                for name, data in (('credentials.json', credentials), ('settings.json', settings)):
                    write_private(staging/name, (json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode('utf-8'))
                backup(source, staging/'events.sqlite3')
                write_private(staging/'export.json', b'{"format":1,"default_live":false,"includes_journal":true}\n')
                os.rename(staging, destination)
        finally:
            source.close()
    return destination


def import_journal(source_path, state_directory):
    state_directory = Path(state_directory).resolve()
    with exclusive_state(state_directory):
        destination = state_directory / 'events.sqlite3'
        if destination.exists():
            raise FileExistsError('journal_exists')
        source = checked_source(source_path)
        try:
            with TemporaryDirectory(prefix='.journal-import-', dir=state_directory) as temporary:
                staging = Path(temporary).resolve()
                if not staging.is_relative_to(state_directory):
                    raise ValueError('import_outside_state_directory')
                snapshot = staging/'events.sqlite3'
                backup(source, snapshot)
                # Same-filesystem hard link publishes without replacing an existing file.
                os.link(snapshot, destination)
        finally:
            source.close()
    return destination


def main(argv=None):
    parser=argparse.ArgumentParser(description='离线导出本机 ECS 配置或导入去重状态，不连接 QQ 和模型')
    commands=parser.add_subparsers(dest='command')
    export=commands.add_parser('export')
    export.add_argument('--settings-file',type=Path,default=Path(__file__).resolve().parents[1]/'deploy/private/local-settings.json')
    restore=commands.add_parser('import')
    restore.add_argument('--source',type=Path,required=True)
    restore.add_argument('--state-directory',type=Path,required=True)
    args=parser.parse_args(argv)
    if args.command=='export':
        export_local(args.settings_file)
        print('已离线导出到原私有配置目录的 ecs-export；未连接 QQ 或模型。')
    elif args.command=='import':
        import_journal(args.source,args.state_directory)
        print('已导入去重状态；未启动聊天。')
    else:
        parser.print_help()


if __name__=='__main__':
    try:
        main()
    except Exception:
        print('迁移未完成；请检查绑定配置、停止状态和已有目标，未覆盖已有配置或数据库。')
        raise SystemExit(1)
