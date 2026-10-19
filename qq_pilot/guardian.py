"""Host-side Docker supervisor: stdlib only, one pinned bot, no shell commands.

Docker restart=no is deliberate: this process is the sole restart authority.
It never creates containers, builds images, reads credentials or touches the website.
"""
import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import time

from .operations import read_object, write_json
from .state import exclusive_state

REASONS = frozenset({'low_memory', 'website_unhealthy', 'website_changed', 'bot_oom',
                     'runtime_paused', 'runtime_stale', 'qq_disconnected', 'restart_budget',
                     'bot_stopped', 'inspection_failed', 'guardian_error', 'guardian_failed', 'scope_mismatch'})


@dataclass(frozen=True)
class GuardConfig:
    bot_id: str
    website_id: str
    control_directory: Path

    @classmethod
    def load(cls, path):
        value = read_object(path)
        if set(value) != {'format', 'bot_id', 'website_id', 'control_directory'} or value['format'] != 1:
            raise ValueError('invalid_guard_config')
        for name in ('bot_id', 'website_id'):
            if not isinstance(value[name], str) or not re.fullmatch('[a-f0-9]{64}', value[name]):
                raise ValueError('invalid_container_id')
        if value['bot_id'] == value['website_id']:
            raise ValueError('bot_must_differ_from_website')
        directory = Path(value['control_directory'])
        if not directory.is_absolute():
            raise ValueError('absolute_control_directory_required')
        return cls(value['bot_id'], value['website_id'], directory)


def check_bot(detail, config):
    labels = detail.get('Config', {}).get('Labels', {}) or {}
    host = detail.get('HostConfig', {})
    environment = detail.get('Config', {}).get('Env', [])
    mounts = detail.get('Mounts', [])
    expected_mounts = {'/run/qq-settings.json': ('bind', False),
                       '/run/qq-credentials.json': ('bind', False),
                       '/var/lib/qq-pilot': ('volume', True)}
    valid_mounts = (len(mounts) == 3 and {item.get('Destination'): (item.get('Type'), item.get('RW'))
                    for item in mounts} == expected_mounts
                    and any(item.get('Name') == 'qq-pilot_qq-state' for item in mounts))
    if (detail.get('Id') != config.bot_id or detail.get('Id') == config.website_id
            or labels.get('com.docker.compose.project') != 'qq-pilot'
            or labels.get('com.docker.compose.service') != 'qq-pilot'
            or labels.get('com.docker.compose.oneoff', '').lower() != 'false'
            or host.get('RestartPolicy', {}).get('Name') != 'no'
            or host.get('Memory') != 256 * 1024 * 1024
            or host.get('MemorySwap') != 256 * 1024 * 1024
            or host.get('NanoCpus') != 500000000 or host.get('PidsLimit') != 64
            or not host.get('ReadonlyRootfs') or host.get('CapDrop') != ['ALL']
            or 'no-new-privileges:true' not in host.get('SecurityOpt', [])
            or host.get('PortBindings') or host.get('Privileged')
            or detail.get('Config', {}).get('User') != '10001:10001'
            or detail.get('Config', {}).get('Entrypoint')
            or detail.get('Config', {}).get('Cmd') != ['python', '-B', '-m', 'qq_pilot.runtime']
            or not valid_mounts
            or 'QQ_SETTINGS_FILE=/run/qq-settings.json' not in environment
            or 'QQ_CREDENTIALS_FILE=/run/qq-credentials.json' not in environment
            or 'QQ_ENABLE_LIVE=1' not in environment
            or any(item.startswith(('QQ_APP_SECRET=', 'MODEL_API_KEY=')) for item in environment)):
        raise ValueError('scope_mismatch')


class Docker:
    def __init__(self, config, execute=subprocess.run):
        self.config, self.execute = config, execute

    def call(self, arguments):
        # No shell, no stdout/stderr forwarding: Docker errors can contain private paths.
        result = self.execute(['docker', *arguments], check=True, capture_output=True,
                              text=True, encoding='utf-8', timeout=35 if arguments[0] == 'stop' else 20)
        if len(result.stdout) > 262144:
            raise ValueError('oversized_docker_result')
        return result.stdout

    def inspect(self, container):
        values = json.loads(self.call(['inspect', container]))
        if not isinstance(values, list) or len(values) != 1 or values[0].get('Id') != container:
            raise ValueError('invalid_inspection')
        return values[0]

    def bot(self):
        detail = self.inspect(self.config.bot_id)
        check_bot(detail, self.config)
        return detail

    def start(self):
        self.bot()  # Recheck the immutable ID and all scope/limit conditions at mutation time.
        self.call(['start', self.config.bot_id])

    def stop(self):
        detail = self.bot()
        if detail['State']['Running']:
            self.call(['stop', '--time', '20', self.config.bot_id])

    def runtime(self):
        self.bot()
        return json.loads(self.call(['exec', self.config.bot_id, 'python', '-B', '-m',
                                    'qq_pilot.operations', 'status', '--state-directory', '/var/lib/qq-pilot']))


def available_memory(path=Path('/proc/meminfo')):
    for line in path.read_text(encoding='ascii').splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) / 1024
    raise ValueError('missing_memory_reading')


def site_snapshot(detail):
    state = detail['State']
    if not state.get('Running') or state.get('Health', {}).get('Status') != 'healthy':
        return None
    return (detail['Id'], state['StartedAt'], detail['RestartCount'])


class Guardian:
    interval = 10
    startup_grace = 90
    reconnect_grace = 180
    minimum_mib = 256

    def __init__(self, config, docker=None, memory=available_memory, clock=time.time, sleep=time.sleep):
        self.config = config
        self.docker = docker if docker is not None else Docker(config)
        self.memory, self.clock, self.sleep = memory, clock, sleep
        self.stopping = False
        self.website = None
        self.started_at = None
        self.disconnected_at = None
        self.low_samples = 0
        self.minimum_available = None
        self.samples = 0
        self.recoveries = []

    @property
    def halt_path(self):
        return self.config.control_directory / 'halt.json'

    def publish(self, phase, reason=None):
        write_json(self.config.control_directory / 'guard-status.json', {
            'format': 1, 'updated_at': self.clock(), 'phase': phase, 'reason': reason,
            'samples': self.samples, 'minimum_available_mib': self.minimum_available,
            'recoveries_in_last_hour': len(self.recoveries)})

    def halt(self, reason):
        if reason not in REASONS:
            raise ValueError('invalid_halt_reason')
        # Persist before stopping; a failed stop must not rearm a later service start.
        if not self.halt_path.exists():
            write_json(self.halt_path, {'format': 1, 'created_at': self.clock(), 'reason': reason})
        try:
            self.docker.stop()
        except Exception:
            self.publish('stop_failed', reason)
            raise
        self.publish('halted', reason)
        return reason

    def resources(self):
        free = self.memory()
        if not math.isfinite(free) or free <= 0:
            raise ValueError('invalid_memory_reading')
        self.samples += 1
        self.minimum_available = free if self.minimum_available is None else min(free, self.minimum_available)
        self.low_samples = self.low_samples + 1 if free < self.minimum_mib else 0
        if self.low_samples >= 2:
            return 'low_memory'
        current = site_snapshot(self.docker.inspect(self.config.website_id))
        if current is None:
            return 'website_unhealthy'
        if self.website is not None and current != self.website:
            return 'website_changed'
        self.website = current
        return None

    def recover(self, detail):
        state = detail['State']
        if state.get('OOMKilled'):
            return self.halt('bot_oom')
        # A clean external stop should stay stopped; transient failures get a small budget.
        if state.get('ExitCode') == 0:
            return self.halt('bot_stopped')
        self.recoveries = [at for at in self.recoveries if self.clock() - at < 3600]
        if len(self.recoveries) >= 2:
            return self.halt('restart_budget')
        # Persist the attempt before waiting or starting; service restarts cannot erase it.
        self.recoveries.append(self.clock())
        write_json(self.config.control_directory / 'recoveries.json', {'format': 1, 'attempts': self.recoveries})
        self.publish('backoff')
        for _ in range(6):
            if self.stopping:
                return 'stopping'
            self.sleep(self.interval)
            reason = self.resources()
            if reason:
                return self.halt(reason)
        self.docker.start()
        self.started_at = self.clock()
        self.disconnected_at = None
        return None

    def tick(self):
        reason = self.resources()
        if reason:
            return self.halt(reason)
        detail = self.docker.bot()
        if detail['State'].get('OOMKilled'):
            return self.halt('bot_oom')
        if not detail['State']['Running']:
            return self.recover(detail)
        # A liveness heartbeat is distinct from QQ connection readiness.
        try:
            runtime = self.docker.runtime()
        except Exception:
            if self.clock() - self.started_at <= self.startup_grace:
                self.publish('starting')
                return None
            return self.halt('inspection_failed')
        totals = runtime['journal_counts']
        if runtime.get('pause_reason') or totals.get('uncertain', 0):
            return self.halt('runtime_paused')
        heartbeat = runtime.get('runtime')
        valid = (isinstance(heartbeat, dict) and heartbeat.get('started_at', 0) >= self.started_at - 5
                 and 0 <= self.clock() - heartbeat.get('updated_at', 0) <= 45)
        if not valid:
            if self.clock() - self.started_at > self.startup_grace:
                return self.halt('runtime_stale')
            self.publish('starting')
            return None
        if not heartbeat['connected']:
            if self.disconnected_at is None:
                self.disconnected_at = self.clock()
            if self.clock() - self.disconnected_at >= self.reconnect_grace:
                return self.halt('qq_disconnected')
        else:
            self.disconnected_at = None
        self.publish('running' if heartbeat['connected'] else 'reconnecting')
        return None

    def run(self):
        directory = self.config.control_directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with exclusive_state(directory):
            try:
                initial = self.docker.bot()
                if initial['State'].get('OOMKilled'):
                    return self.halt('bot_oom')
                if self.halt_path.exists():
                    self.docker.stop()
                    self.publish('halted', 'runtime_paused')
                    return 'runtime_paused'
                history = directory / 'recoveries.json'
                if history.exists():
                    value = read_object(history)
                    attempts = value['attempts']
                    if value.get('format') != 1 or not isinstance(attempts, list) or len(attempts) > 2 or any(
                            type(at) not in (float, int) or not 0 < at <= self.clock() for at in attempts):
                        raise ValueError('invalid_recovery_history')
                    self.recoveries = [at for at in attempts if self.clock() - at < 3600]
                if len(self.recoveries) >= 2:
                    return self.halt('restart_budget')
                # Stop leftovers, then allow the website healthcheck to settle during host boot.
                self.docker.stop()
                deadline = self.clock() + self.startup_grace
                good_samples = 0
                while good_samples < 2:
                    reason = self.resources()
                    if reason == 'website_unhealthy' and self.website is None and self.clock() < deadline:
                        good_samples = 0
                        self.publish('waiting_for_website')
                    elif reason:
                        return self.halt(reason)
                    else:
                        good_samples += 1
                    if self.stopping:
                        return 'stopping'
                    self.sleep(self.interval)
                self.started_at = self.clock()
                self.docker.start()
                while not self.stopping:
                    # Let startup write the journal and initial heartbeat before the first exec probe.
                    self.sleep(self.interval)
                    if self.stopping:
                        break
                    reason = self.tick()
                    if reason:
                        return reason
                self.docker.stop()
                self.publish('stopped')
                return 'stopped'
            except Exception:
                # Generic metadata only; a scope mismatch can never cause a different stop target.
                return self.halt('guardian_error')


def service_stop(config, environment):
    """Called by systemd after the main process has exited, including SIGKILL."""
    try:
        with exclusive_state(config.control_directory):
            result = environment.get('SERVICE_RESULT')
            if result == 'success':
                Docker(config).stop()
                return 'stopped'
            # Keep the original protective cause when the guard deliberately exited nonzero.
            path = config.control_directory / 'halt.json'
            reason = 'guardian_failed'
            if path.exists():
                value = read_object(path)
                if value.get('format') != 1 or value.get('reason') not in REASONS:
                    raise ValueError('invalid_halt_metadata')
                reason = value['reason']
            return Guardian(config).halt(reason)
    except Exception:
        # A corrupt/unwritable latch must not bypass the bounded, scope-checked stop.
        Docker(config).stop()
        raise


def guard_status(config):
    directory = config.control_directory
    result = {'format': 1, 'armed': (directory / 'armed').is_file(), 'halt_reason': None, 'guard': None}
    halt = directory / 'halt.json'
    if halt.exists():
        value = read_object(halt)
        if value.get('reason') not in REASONS or value.get('format') != 1:
            raise ValueError('invalid_halt_metadata')
        result['halt_reason'] = value['reason']
    path = directory / 'guard-status.json'
    if path.exists():
        value = read_object(path)
        expected = {'format', 'updated_at', 'phase', 'reason', 'samples',
                    'minimum_available_mib', 'recoveries_in_last_hour'}
        phases = {'starting', 'waiting_for_website', 'running', 'reconnecting',
                  'backoff', 'halted', 'stop_failed', 'stopped'}
        if set(value) != expected or value['format'] != 1 or value['phase'] not in phases:
            raise ValueError('invalid_guard_status')
        if value['reason'] is not None and value['reason'] not in REASONS:
            raise ValueError('invalid_guard_status')
        for name in ('updated_at', 'samples', 'recoveries_in_last_hour'):
            if type(value[name]) not in (int, float) or not math.isfinite(value[name]) or value[name] < 0:
                raise ValueError('invalid_guard_status')
        memory = value['minimum_available_mib']
        if memory is not None and (type(memory) not in (int, float) or not math.isfinite(memory) or memory <= 0):
            raise ValueError('invalid_guard_status')
        result['guard'] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description='固定容器的宿主机守护；默认仅校验配置，不启动服务')
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--stop', action='store_true')
    parser.add_argument('--service-stop', action='store_true')
    parser.add_argument('--clear-halt', action='store_true')
    parser.add_argument('--acknowledge-reviewed', action='store_true')
    args = parser.parse_args(argv)
    config = GuardConfig.load(args.config)
    if sum((args.status, args.run, args.stop, args.service_stop, args.clear_halt)) > 1:
        raise ValueError('choose_one_action')
    if args.status:
        print(json.dumps(guard_status(config), sort_keys=True))
    elif args.clear_halt:
        if not args.acknowledge_reviewed:
            raise ValueError('review_required')
        with exclusive_state(config.control_directory):
            docker = Docker(config)
            if docker.bot()['State']['Running']:
                raise ValueError('stop_before_review')
            if site_snapshot(docker.inspect(config.website_id)) is None or available_memory() < 256:
                raise ValueError('resources_not_ready')
            # This does not clear a runtime uncertain latch or erase the recovery budget.
            (config.control_directory / 'halt.json').unlink(missing_ok=True)
        print('已解除已核查的宿主机暂停；未启动服务，未修改运行时状态或恢复次数。')
    elif args.service_stop:
        result = service_stop(config, os.environ)
        print('服务停止后处理完成；结果：' + result)
    elif args.stop:
        Docker(config).stop()
        print('已请求停止已核验的机器人容器。')
    elif args.run:
        if os.environ.get('QQ_ENABLE_LIVE') != '1':
            print('未启动；常驻守护须显式启用 QQ_ENABLE_LIVE=1。')
            return
        guardian = Guardian(config)
        def stop(signum, frame):
            guardian.stopping = True
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        result = guardian.run()
        print('守护已退出；结果：' + result)
        if result not in ('stopped', 'stopping'):
            raise SystemExit(2)
    else:
        print('配置格式有效；未查询 Docker，未启动机器人。')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('守护操作未完成；请核对配置、容器范围与暂停记录。未输出私有内容。')
        raise SystemExit(1)
