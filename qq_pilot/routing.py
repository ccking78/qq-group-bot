"""Text provider selection only. No QQ sends, background probes or replay."""
import asyncio
import time
from .proxy import ModelError, ModelUnavailable, ProxyConfig, TextProxy


PRIMARY_TIMEOUT = 20
FALLBACK_TIMEOUT = 45
COOLDOWN = 60


class FallbackProxy:
    def __init__(self, primary, fallback, *, clock=time.monotonic):
        self.primary, self.fallback, self.clock = primary, fallback, clock
        self.retry_at = 0.0
        self.last_provider = None
        self.primary_failures = 0

    async def answer(self, text, history=()):
        if self.clock() >= self.retry_at:
            try:
                result = await asyncio.wait_for(self.primary.answer(text, history), PRIMARY_TIMEOUT)
            except (ModelUnavailable, TimeoutError):
                self.primary_failures += 1
                self.retry_at = self.clock() + COOLDOWN
            else:
                self.retry_at = 0.0
                self.last_provider = 'cockpit'
                return result
        # Each provider gets at most one business request for this question.
        # CancelledError and invalid/refused model answers never reach this branch.
        result = await asyncio.wait_for(self.fallback.answer(text, history), FALLBACK_TIMEOUT)
        self.last_provider = 'deepseek'
        return result

    def routing_status(self):
        return {'format': 1, 'last_successful_provider': self.last_provider,
                'primary_failures': self.primary_failures,
                'cooldown_remaining_seconds': round(max(0.0, self.retry_at - self.clock()), 2)}

    async def close(self):
        try:
            await self.primary.close()
        finally:
            await self.fallback.close()


def primary_config(settings, key):
    cockpit = settings.get('cockpit')
    if cockpit is None:
        return None
    if not isinstance(cockpit, dict) or set(cockpit) != {'base_url', 'model', 'reasoning_effort'}:
        raise ModelError('invalid_cockpit_config')
    if cockpit['reasoning_effort'] != 'low' or cockpit['model'] != 'gpt-6-luna':
        raise ModelError('invalid_cockpit_config')
    return ProxyConfig('openai', cockpit['base_url'], cockpit['model'], key,
                       reasoning_effort=cockpit['reasoning_effort'])


def validate_routing(settings, key):
    primary = primary_config(settings, key)
    if primary is not None and (settings.get('protocol') != 'openai' or
            settings.get('base_url', '').rstrip('/') != 'https://api.deepseek.com' or
            settings.get('model') != 'deepseek-flash' or settings.get('thinking') != 'disabled'):
        raise ModelError('official_deepseek_fallback_required')
    return primary


def build_proxy(settings, fallback_config, cockpit_key=None, *, transport=None):
    primary = validate_routing(settings, cockpit_key)
    fallback = TextProxy(fallback_config, transport)
    if primary is None:
        return fallback
    return FallbackProxy(TextProxy(primary, transport, connect_timeout=3), fallback)
