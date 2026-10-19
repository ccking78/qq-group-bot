"""Real systemd/Docker rehearsal on a disposable GitHub Ubuntu 22.04 VM only.

No production host, credentials, networked containers or broad cleanup commands.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
VOLUME = 'qq-pilot_qq-state'
LAB_LABEL = 'qq.pilot.disposable-lab'


def execute(arguments, check=True, timeout=60):
    return subprocess.run(arguments, check=check, capture_output=True, text=True,
                          encoding='utf-8', timeout=timeout)


def check_runner(environment, directory):
    if environment.get('GITHUB_ACTIONS') != 'true' or environment.get('QQ_LAB_RUNNER') != 'github-hosted':
        raise ValueError('disposable_github_vm_required')
    if os.name != 'posix' or os.geteuid() != 0:
        raise ValueError('disposable_runner_root_required')
    if environment.get('DOCKER_HOST') or environment.get('DOCKER_CONTEXT'):
        raise ValueError('remote_docker_forbidden')
    temporary = Path(environment['RUNNER_TEMP']).resolve()
    directory = Path(directory).resolve()
    if not directory.is_relative_to(temporary):
        raise ValueError('runner_temporary_directory_required')
    release = Path('/etc/os-release').read_text(encoding='utf-8')
    if 'ID=ubuntu\n' not in release or 'VERSION_ID="22.04"' not in release:
        raise ValueError('ubuntu_2204_required')
    if Path('/proc/1/comm').read_text().strip() != 'systemd':
        raise ValueError('systemd_vm_required')
    if Path('/opt/qq-group-bot-pilot').exists():
        raise ValueError('production_deployment_present')
    if execute(['docker', 'ps', '-aq', '--filter', 'label=com.docker.compose.project=qq-pilot']).stdout.strip():
        raise ValueError('existing_qq_project_forbidden')
    if execute(['docker', 'volume', 'ls', '-q', '--filter', 'name=^qq-pilot_qq-state$']).stdout.strip():
        raise ValueError('existing_qq_volume_forbidden')
    return directory


class Lab:
    def __init__(self, work):
        self.work = work
        self.token = secrets.token_hex(6)
        self.base = Path('/opt') / ('qq-pilot-lab-' + self.token)
        self.unit = 'qq-pilot-lab-' + self.token + '.service'
        self.image = 'qq-pilot-guardian-fixture:' + self.token
        self.bot = None
        self.website = None
        self.volume_created = False
        self.unit_installed = False
        self.results = []
        self.step = 'prepare'
        self.baseline = None
        self.elapsed = time.monotonic()

    def command(self, arguments, check=True, timeout=60):
        return execute(arguments, check, timeout)

    def inspect(self, target):
        return json.loads(self.command(['docker', 'inspect', target]).stdout)[0]

    def wait(self, predicate, timeout=65):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if predicate():
                    return
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(0.5)
        raise TimeoutError(self.step)

    def record(self, name):
        self.results.append({'scenario': name, 'result': 'passed'})
        print('Rehearsal passed: ' + name, flush=True)

    def guard_status(self):
        path = self.base / 'guardian/guard-status.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def active_state(self):
        return self.command(['systemctl', 'show', '--property=ActiveState', '--value', self.unit]).stdout.strip()

    def terminal(self):
        return self.active_state() in {'inactive', 'failed'}

    def website_unchanged(self, healthy=True):
        value = self.inspect(self.website)
        assert (value['Id'], value['State']['StartedAt'], value['RestartCount']) == self.baseline
        assert value['State']['Running']
        if healthy:
            assert value['State']['Health']['Status'] == 'healthy'

    def start(self):
        self.command(['systemctl', 'reset-failed', self.unit], check=False)
        self.command(['systemctl', 'start', self.unit])
        self.wait(lambda: self.inspect(self.bot)['State']['Running']
                  and self.guard_status().get('phase') == 'running')
        self.website_unchanged()

    def stop(self):
        self.command(['systemctl', 'stop', self.unit], timeout=130)
        self.wait(lambda: not self.inspect(self.bot)['State']['Running'])
        assert self.terminal()
        self.website_unchanged()

    def clear_halt(self):
        self.command(['/usr/bin/python3', '-B', str(self.base/'source/scripts/run_guardian.py'),
                      '--config', str(self.base/'deploy/private/guardian.json'),
                      '--clear-halt', '--acknowledge-reviewed'])

    def fixture_action(self, container, code):
        value = self.inspect(container)
        assert value['Config']['Labels'].get(LAB_LABEL) == self.token
        self.command(['docker', 'exec', container, 'python', '-B', '-c', code])

    def journal_status(self):
        return json.loads(self.command(['docker', 'exec', self.bot, 'python', '-B', '-m',
                                       'qq_pilot.operations', 'status', '--state-directory', '/var/lib/qq-pilot']).stdout)

    def prepare(self):
        self.base.mkdir(mode=0o700)
        (self.base/'guardian').mkdir(mode=0o700)
        source = self.base/'source'
        source.mkdir()
        shutil.copytree(ROOT/'qq_pilot', source/'qq_pilot', ignore=shutil.ignore_patterns('__pycache__'))
        (source/'scripts').mkdir()
        shutil.copy2(ROOT/'scripts/run_guardian.py', source/'scripts/run_guardian.py')
        private = self.base/'deploy/private'
        private.mkdir(mode=0o700, parents=True)
        for name, value in (
            ('credentials.json', {'QQ_APP_ID': '1900000000', 'QQ_APP_SECRET': 'synthetic_qq_secret_12345', 'MODEL_API_KEY': 'synthetic_not_live'}),
            ('settings.json', {'protocol': 'openai', 'base_url': 'https://synthetic.invalid', 'model': 'synthetic', 'groups': ['synthetic-group'], 'state_directory': '/var/lib/qq-pilot'})):
            path = private/name
            path.write_text(json.dumps(value), encoding='utf-8')
            os.chmod(path, 0o600)
            os.chown(path, 10001, 10001)
        self.command(['docker', 'build', '-f', str(ROOT/'tests/fixtures/Dockerfile.guardian-lab'),
                      '-t', self.image, str(ROOT)], timeout=120)
        self.command(['docker', 'volume', 'create', '--label', LAB_LABEL+'='+self.token, VOLUME])
        self.volume_created = True
        common = ['--network', 'none', '--read-only', '--tmpfs', '/tmp:size=16m,mode=1777',
                  '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--restart', 'no',
                  '--label', LAB_LABEL+'='+self.token]
        self.website = self.command(['docker', 'run', '-d', *common, '--memory', '64m', '--memory-swap', '64m',
            '--health-cmd', "python -c \"from pathlib import Path; import sys; sys.exit(1 if Path('/tmp/lab-unhealthy').exists() else 0)\"",
            '--health-interval', '1s', '--health-timeout', '2s', '--health-retries', '1',
            '--entrypoint', 'python', self.image, '-B', '-c', 'import time; time.sleep(900)']).stdout.strip()
        self.wait(lambda: self.inspect(self.website)['State']['Health']['Status'] == 'healthy')
        website = self.inspect(self.website)
        self.baseline = (website['Id'], website['State']['StartedAt'], website['RestartCount'])
        self.bot = self.command(['docker', 'create', *common, '--memory', '256m', '--memory-swap', '256m',
            '--cpus', '0.5', '--pids-limit', '64',
            '--label', 'com.docker.compose.project=qq-pilot', '--label', 'com.docker.compose.service=qq-pilot',
            '--label', 'com.docker.compose.oneoff=False',
            '-e', 'QQ_ENABLE_LIVE=1', '-e', 'QQ_LAB_ONLY=synthetic-disposable-runner',
            '-e', 'QQ_SETTINGS_FILE=/run/qq-settings.json', '-e', 'QQ_CREDENTIALS_FILE=/run/qq-credentials.json',
            '--mount', 'type=bind,src='+str(private/'settings.json')+',dst=/run/qq-settings.json,readonly',
            '--mount', 'type=bind,src='+str(private/'credentials.json')+',dst=/run/qq-credentials.json,readonly',
            '--mount', 'type=volume,src='+VOLUME+',dst=/var/lib/qq-pilot', self.image]).stdout.strip()
        (private/'guardian.json').write_text(json.dumps({'format': 1, 'bot_id': self.bot,
            'website_id': self.website, 'control_directory': str(self.base/'guardian')}), encoding='utf-8')
        os.chmod(private/'guardian.json', 0o600)
        template = (ROOT/'deploy/qq-pilot-guard.service').read_text(encoding='utf-8')
        template = template.replace('/opt/qq-group-bot-pilot', str(self.base))
        template = template.replace('qq-pilot-guard', 'qq-pilot-guard-'+self.token)
        unit = Path('/etc/systemd/system')/self.unit
        if unit.exists():
            raise ValueError('unit_already_exists')
        unit.write_text(template, encoding='utf-8')
        self.unit_installed = True
        self.command(['systemd-analyze', 'verify', str(unit)])
        self.command(['systemctl', 'daemon-reload'])

    def scenarios(self):
        self.step = 'armed_gate'
        self.command(['systemctl', 'start', self.unit])
        assert self.terminal() and not self.inspect(self.bot)['State']['Running']
        self.record(self.step)
        (self.base/'guardian/armed').touch(mode=0o600)
        self.command(['systemctl', 'enable', self.unit])
        assert self.command(['systemctl', 'is-enabled', self.unit]).stdout.strip() == 'enabled'
        self.record('unit_enablement_without_host_reboot')

        self.step = 'normal_start_stop'
        self.start()
        assert self.journal_status()['journal_counts']['submitted'] == 1
        self.stop()
        assert not (self.base/'guardian/halt.json').exists()
        self.record(self.step)

        self.step = 'guard_sigkill_stops_bot_and_latches'
        self.start()
        self.command(['systemctl', 'kill', '--kill-who=main', '--signal=SIGKILL', self.unit])
        self.wait(lambda: self.terminal() and not self.inspect(self.bot)['State']['Running'])
        assert json.loads((self.base/'guardian/halt.json').read_text())['reason'] == 'guardian_failed'
        self.website_unchanged()
        self.record(self.step)
        self.step = 'service_restart_cannot_bypass_fault_latch'
        self.command(['systemctl', 'reset-failed', self.unit])
        self.command(['systemctl', 'start', self.unit])
        self.wait(self.terminal)
        assert not self.inspect(self.bot)['State']['Running']
        self.record(self.step)
        self.clear_halt()

        self.step = 'website_failure_stops_only_bot'
        self.start()
        self.fixture_action(self.website, "from pathlib import Path; Path('/tmp/lab-unhealthy').touch()")
        self.wait(lambda: self.terminal() and not self.inspect(self.bot)['State']['Running'])
        assert json.loads((self.base/'guardian/halt.json').read_text())['reason'] == 'website_unhealthy'
        self.website_unchanged(healthy=False)
        self.record(self.step)
        self.fixture_action(self.website, "from pathlib import Path; Path('/tmp/lab-unhealthy').unlink()")
        self.wait(lambda: self.inspect(self.website)['State']['Health']['Status'] == 'healthy')
        self.clear_halt()

        self.step = 'bot_crash_recovers_without_duplicate_journal'
        self.start()
        started = self.inspect(self.bot)['State']['StartedAt']
        self.command(['docker', 'kill', '--signal', 'KILL', self.bot])
        self.wait(lambda: self.inspect(self.bot)['State']['Running']
                  and self.inspect(self.bot)['State']['StartedAt'] != started
                  and self.guard_status().get('phase') == 'running', timeout=120)
        assert self.journal_status()['journal_counts']['submitted'] == 1
        assert self.guard_status()['recoveries_in_last_hour'] == 1
        self.website_unchanged()
        self.record(self.step)
        self.stop()

        self.step = 'uncertain_state_stops_and_blocks_restart'
        self.start()
        self.fixture_action(self.bot, "from pathlib import Path; Path('/var/lib/qq-pilot/lab-uncertain').touch()")
        self.wait(lambda: self.terminal() and not self.inspect(self.bot)['State']['Running'])
        assert json.loads((self.base/'guardian/halt.json').read_text())['reason'] == 'runtime_paused'
        self.command(['systemctl', 'reset-failed', self.unit])
        self.command(['systemctl', 'start', self.unit])
        self.wait(self.terminal)
        assert not self.inspect(self.bot)['State']['Running']
        self.website_unchanged()
        self.record(self.step)

        self.step = 'stopped_volume_backup_restore_preserves_uncertainty'
        backup = self.base/'backups'
        backup.mkdir(mode=0o700)
        os.chown(backup, 10001, 10001)
        common = ['docker', 'run', '--rm', '--network', 'none', '--read-only', '--tmpfs', '/tmp:size=16m,mode=1777',
                  '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--memory', '256m', '--memory-swap', '256m',
                  '--mount', 'type=volume,src='+VOLUME+',dst=/var/lib/qq-pilot',
                  '--mount', 'type=bind,src='+str(backup)+',dst=/backup',
                  'qq-group-bot-pilot:batch7', 'python', '-B', '-m', 'qq_pilot.operations']
        self.command([*common, 'backup', '--state-directory', '/var/lib/qq-pilot', '--destination', '/backup/snapshot'])
        self.command([*common, 'restore', '--source', '/backup/snapshot', '--state-directory', '/backup/restored', '--acknowledge-history-gap'])
        value = json.loads(self.command([*common, 'status', '--state-directory', '/backup/restored']).stdout)
        assert value['journal_counts']['submitted'] == value['journal_counts']['uncertain'] == 1
        assert value['pause_reason'] == 'restored_snapshot'
        assert self.command([*common, 'clear-pause', '--state-directory', '/backup/restored', '--acknowledge-reviewed'], check=False).returncode != 0
        self.website_unchanged()
        self.record(self.step)

    def cleanup(self):
        # Exact newly owned unit/IDs/volume only. Never use production project down -v.
        if self.unit_installed:
            self.command(['systemctl', 'stop', self.unit], check=False, timeout=130)
            self.command(['systemctl', 'disable', self.unit], check=False)
            (Path('/etc/systemd/system')/self.unit).unlink(missing_ok=True)
            self.command(['systemctl', 'daemon-reload'], check=False)
        for container in (self.bot, self.website):
            if container:
                value = self.inspect(container)
                if value.get('Id') != container or value['Config']['Labels'].get(LAB_LABEL) != self.token:
                    raise ValueError('cleanup_scope_mismatch')
                self.command(['docker', 'rm', '-f', container])
        if self.volume_created:
            volume = json.loads(self.command(['docker', 'volume', 'inspect', VOLUME]).stdout)[0]
            if volume.get('Labels', {}).get(LAB_LABEL) != self.token:
                raise ValueError('cleanup_volume_scope_mismatch')
            self.command(['docker', 'volume', 'rm', VOLUME])
        # Keep synthetic logs/receipts in RUNNER_TEMP; remove only the newly created lab directory.
        if self.base.parent != Path('/opt') or self.base.name != 'qq-pilot-lab-'+self.token:
            raise ValueError('cleanup_path_scope_mismatch')
        if self.base.exists():
            shutil.rmtree(self.base)

    def run(self):
        success = False
        try:
            self.prepare()
            self.scenarios()
            success = True
        finally:
            if not success and self.unit_installed:
                log = self.command(['journalctl', '-u', self.unit, '--no-pager', '-n', '25'], check=False)
                print('Synthetic lab diagnostics:\n' + log.stdout[-5000:], flush=True)
            self.cleanup()
            receipt = {'format': 1, 'success': success, 'os': 'Ubuntu 22.04',
                       'synthetic_only': True, 'containers_network': 'none', 'real_qq_or_model_calls': 0,
                       'host_reboot_tested': False, 'production_ecs_accessed': False,
                       'seconds': round(time.monotonic()-self.elapsed, 2), 'scenarios': self.results,
                       'failed_step': None if success else self.step}
            path = self.work/'guardian-service-rehearsal.json'
            path.write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')
            os.chmod(path, 0o644)


def main(argv=None):
    parser = argparse.ArgumentParser(description='仅在可丢弃的 GitHub Ubuntu 22.04 VM 演练，不用于用户 ECS')
    parser.add_argument('--work-directory', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--acknowledge-disposable-runner', action='store_true')
    args = parser.parse_args(argv)
    if not args.execute:
        print('未执行；此脚本仅供独立 CI 的断网合成系统服务演练。')
        return
    if not args.acknowledge_disposable_runner:
        raise ValueError('disposable_runner_acknowledgement_required')
    directory = check_runner(os.environ, args.work_directory)
    Lab(directory).run()


if __name__ == '__main__':
    main()
