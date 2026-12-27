"""Explicit file or environment credentials; values are never logged."""
import json
import re
from pathlib import Path

CREDENTIAL_KEYS = frozenset(('QQ_APP_ID', 'QQ_APP_SECRET', 'MODEL_API_KEY'))


def read_runtime_credentials(environment):
    path = environment.get('QQ_CREDENTIALS_FILE')
    values = json.loads(Path(path).read_text(encoding='utf-8')) if path else {
        key: environment[key] for key in CREDENTIAL_KEYS
    }
    if not path and environment.get('COCKPIT_API_KEY') is not None:
        values['COCKPIT_API_KEY'] = environment['COCKPIT_API_KEY']
    if not isinstance(values, dict) or not CREDENTIAL_KEYS <= set(values) or set(values) - CREDENTIAL_KEYS - {'COCKPIT_API_KEY'}:
        raise ValueError('invalid_credentials_file')
    if any(not isinstance(value, str) or not value for value in values.values()):
        raise ValueError('invalid_credentials_file')
    if not re.fullmatch(r'[0-9]{5,20}', values['QQ_APP_ID']):
        raise ValueError('invalid_credentials_file')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,512}', values['QQ_APP_SECRET']):
        raise ValueError('invalid_credentials_file')
    return values
