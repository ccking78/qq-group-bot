import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('service_lab', ROOT/'scripts/verify_guardian_service.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


def test_lab_default_never_accesses_docker_or_systemd(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lab, 'execute', lambda *a, **kw: pytest.fail('must not access host services'))
    lab.main(['--work-directory', str(tmp_path)])
    assert '未执行' in capsys.readouterr().out


def test_lab_execute_requires_explicit_disposable_acknowledgement(tmp_path, monkeypatch):
    monkeypatch.setattr(lab, 'check_runner', lambda *a: pytest.fail('acknowledge first'))
    with pytest.raises(ValueError, match='disposable_runner_acknowledgement_required'):
        lab.main(['--work-directory', str(tmp_path), '--execute'])


@pytest.mark.parametrize('environment', [{}, {'GITHUB_ACTIONS': 'true'},
    {'GITHUB_ACTIONS': 'true', 'QQ_LAB_RUNNER': 'self-hosted'}])
def test_lab_refuses_non_github_or_self_hosted_environments(environment, tmp_path, monkeypatch):
    monkeypatch.setattr(lab, 'execute', lambda *a, **kw: pytest.fail('must not query Docker'))
    with pytest.raises(ValueError, match='disposable_github_vm_required'):
        lab.check_runner(environment, tmp_path)
