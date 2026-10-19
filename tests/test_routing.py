import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from qq_pilot.proxy import ModelError, ModelUnavailable, ProxyConfig, TextProxy
from qq_pilot import routing
from qq_pilot.routing import FallbackProxy, build_proxy, validate_routing
from qq_pilot.credentials import read_runtime_credentials
from qq_pilot.group import GroupChat, Journal
from test_pilot import event, NOW


SETTINGS = {'protocol': 'openai', 'base_url': 'https://api.deepseek.com',
            'model': 'deepseek-flash', 'thinking': 'disabled',
            'cockpit': {'base_url': 'http://127.0.0.1:59950/v1',
                        'model': 'gpt-6-luna', 'reasoning_effort': 'low'}}
FALLBACK = ProxyConfig('openai', 'https://api.deepseek.com', 'deepseek-flash',
                       'synthetic-deepseek-key', thinking='disabled')


def response(text='synthetic answer', **message):
    return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
        'message': {'role': 'assistant', 'content': text, **message}}]})


def test_primary_success_uses_low_and_never_sends_fallback_key():
    calls = []
    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        assert request.url.host == '127.0.0.1'
        assert request.headers['authorization'] == 'Bearer synthetic-cockpit-key'
        assert body['model'] == 'gpt-6-luna' and body['reasoning_effort'] == 'low'
        assert 'thinking' not in body and 'tools' not in body
        assert 'synthetic-deepseek-key' not in request.content.decode()
        return response()
    async def scenario():
        proxy = build_proxy(SETTINGS, FALLBACK, 'synthetic-cockpit-key', transport=httpx.MockTransport(handler))
        try:
            assert await proxy.answer('synthetic question') == 'synthetic answer'
            assert proxy.last_provider == 'cockpit'
        finally:
            await proxy.close()
    asyncio.run(scenario())
    assert len(calls) == 1


@pytest.mark.parametrize('failure', ['connect', 'read', 401, 404, 408, 429, 500, 503])
def test_service_failure_falls_back_once_and_recovers_on_next_question_after_cooldown(failure):
    calls, now = [], [100.0]
    failing = [True]
    def handler(request):
        calls.append(request)
        if request.url.host == '127.0.0.1':
            if failing[0]:
                if failure == 'connect': raise httpx.ConnectError('private-key')
                if failure == 'read': raise httpx.ReadTimeout('private-key')
                return httpx.Response(failure, json={'error': 'private-key'})
            return response('primary recovered')
        assert request.headers['authorization'] == 'Bearer synthetic-deepseek-key'
        body = json.loads(request.content)
        assert body['thinking'] == {'type': 'disabled'}
        assert 'reasoning_effort' not in body
        assert body['messages'][-3:] == [
            {'role': 'user', 'content': 'previous question'},
            {'role': 'assistant', 'content': 'previous answer'},
            {'role': 'user', 'content': 'current question'}]
        return response('fallback answer')
    async def scenario():
        proxy = build_proxy(SETTINGS, FALLBACK, 'synthetic-cockpit-key', transport=httpx.MockTransport(handler))
        proxy.clock = lambda: now[0]
        history = [('previous question', 'previous answer')]
        try:
            assert await proxy.answer('current question', history) == 'fallback answer'
            assert proxy.retry_at == 160 and proxy.last_provider == 'deepseek'
            failing[0] = False
            now[0] = 159
            assert await proxy.answer('current question', history) == 'fallback answer'
            now[0] = 160
            assert await proxy.answer('current question', history) == 'primary recovered'
            assert proxy.last_provider == 'cockpit' and proxy.retry_at == 0
        finally:
            await proxy.close()
    asyncio.run(scenario())
    assert [request.url.host for request in calls] == ['127.0.0.1', 'api.deepseek.com', 'api.deepseek.com', '127.0.0.1']


@pytest.mark.parametrize('failure', ['refusal', 'tool', 'empty', 'malformed', 'truncated', 'redirect', 'forbidden', 'bad_request'])
def test_unsafe_or_invalid_primary_answer_never_triggers_another_provider(failure):
    calls = []
    def handler(request):
        calls.append(request)
        if failure == 'refusal': return response(refusal='refused')
        if failure == 'tool': return response(tool_calls=[{'name': 'not allowed'}])
        if failure == 'empty': return response('')
        if failure == 'malformed': return httpx.Response(200, content=b'not json')
        if failure == 'truncated': return httpx.Response(200, json={'choices': [{'finish_reason': 'length', 'message': {}}]})
        return httpx.Response(403 if failure == 'forbidden' else 302 if failure == 'redirect' else 400, headers={'location': 'https://other.invalid'})
    async def scenario():
        proxy = build_proxy(SETTINGS, FALLBACK, 'synthetic-key', transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(ModelError, match='^model_request_failed$'):
                await proxy.answer('synthetic question')
        finally:
            await proxy.close()
    asyncio.run(scenario())
    assert len(calls) == 1


def test_absolute_primary_deadline_cancels_before_fallback(monkeypatch):
    calls = []
    class Primary:
        async def answer(self, *args):
            calls.append('primary')
            try: await asyncio.Event().wait()
            finally: calls.append('primary canceled')
    class Secondary:
        async def answer(self, *args): calls.append('fallback'); return 'answer'
    monkeypatch.setattr(routing, 'PRIMARY_TIMEOUT', 0.01)
    async def scenario():
        assert await FallbackProxy(Primary(), Secondary()).answer('question') == 'answer'
    asyncio.run(scenario())
    assert calls == ['primary', 'primary canceled', 'fallback']


def test_caller_cancellation_never_falls_back():
    calls = []
    class Primary:
        async def answer(self, *args): raise asyncio.CancelledError()
    class Secondary:
        async def answer(self, *args): calls.append('fallback')
    async def scenario():
        with pytest.raises(asyncio.CancelledError):
            await FallbackProxy(Primary(), Secondary()).answer('question')
    asyncio.run(scenario())
    assert calls == []


def test_both_providers_down_are_not_retried():
    calls = []
    def handler(request): calls.append(request); raise httpx.ConnectError('private-key')
    async def scenario():
        proxy = build_proxy(SETTINGS, FALLBACK, 'synthetic-key', transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(ModelError, match='^model_request_failed$'):
                await proxy.answer('question')
        finally:
            await proxy.close()
    asyncio.run(scenario())
    assert len(calls) == 2


@pytest.mark.parametrize('uncertain', [False, True])
def test_fallback_keeps_one_qq_submission_and_persistent_dedup(tmp_path, uncertain):
    calls, sends = [], []
    def handler(request):
        calls.append(request)
        return httpx.Response(503) if request.url.host == '127.0.0.1' else response()
    async def scenario():
        proxy = build_proxy(SETTINGS, FALLBACK, 'synthetic-key', transport=httpx.MockTransport(handler))
        async def send(**kwargs):
            sends.append(kwargs)
            if uncertain: raise TimeoutError('unknown send outcome')
        journal = Journal(tmp_path / 'events.sqlite3', lambda: NOW)
        core = GroupChat('test-app', ['allowed-group'], journal, proxy.answer, lambda: NOW)
        core.activate()
        bot = SimpleNamespace(self_id='test-app', post_group_messages=send)
        try:
            assert await core.handle(bot, event()) == {'status': 'uncertain' if uncertain else 'submitted'}
            result = await core.handle(bot, event())
            assert result['status'] == 'ignored'
            assert Journal(journal.path, lambda: NOW).uncertain() is uncertain
        finally:
            await proxy.close()
    asyncio.run(scenario())
    assert len(calls) == 2 and len(sends) == 1


def test_legacy_gemini_config_still_creates_single_client():
    settings = {'protocol': 'gemini', 'base_url': 'https://synthetic.test/v1beta', 'model': 'alias'}
    async def scenario():
        proxy = build_proxy(settings, ProxyConfig('gemini', settings['base_url'], 'alias', 'synthetic-key'))
        assert isinstance(proxy, TextProxy)
        await proxy.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('change', [
    {'cockpit': {}}, {'cockpit': {'base_url': 'http://remote.invalid/v1', 'model': 'gpt-6-luna', 'reasoning_effort': 'low'}},
    {'protocol': 'gemini'}, {'base_url': 'https://other.invalid'}, {'thinking': None},
    {'cockpit': {'base_url': 'http://localhost:59950/v1', 'model': 'wrong-model', 'reasoning_effort': 'low'}},
])
def test_invalid_routing_config_rejected_before_client_creation(change):
    with pytest.raises(ModelError): validate_routing({**SETTINGS, **change}, 'synthetic-key')


def test_optional_cockpit_key_has_explicit_file_precedence(tmp_path):
    values = {'QQ_APP_ID': '1900000000', 'QQ_APP_SECRET': 'synthetic_qq_secret_12345',
              'MODEL_API_KEY': 'synthetic-deepseek-key', 'COCKPIT_API_KEY': 'synthetic-cockpit-key'}
    path = tmp_path / 'credentials.json'; path.write_text(json.dumps(values))
    assert read_runtime_credentials({'QQ_CREDENTIALS_FILE': str(path), 'COCKPIT_API_KEY': 'wrong-env'}) == values
    assert read_runtime_credentials(values) == values


def test_route_status_contains_no_question_key_or_identity():
    proxy = FallbackProxy(None, None, clock=lambda: 100.0)
    proxy.retry_at = 123
    proxy.last_provider = 'deepseek'
    proxy.primary_failures = 1
    assert proxy.routing_status() == {'format': 1, 'last_successful_provider': 'deepseek',
                                    'primary_failures': 1, 'cooldown_remaining_seconds': 23.0}


def test_clients_are_both_closed_even_if_primary_close_fails():
    calls = []
    class Primary:
        async def close(self): calls.append('primary'); raise RuntimeError('synthetic failure')
    class Secondary:
        async def close(self): calls.append('fallback')
    with pytest.raises(RuntimeError): asyncio.run(FallbackProxy(Primary(), Secondary()).close())
    assert calls == ['primary', 'fallback']


def test_missing_cockpit_key_fails_validation_without_network():
    with pytest.raises(ModelError): validate_routing(SETTINGS, None)
