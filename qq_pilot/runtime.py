"""Explicit official-QQ runtime. Default command never connects."""
import asyncio
import json
import os
from pathlib import Path
import nonebot
from nonebot.adapters.qq import Adapter, Bot, Event
from nonebot.log import logger
from nonebot.rule import Rule
from .group import GroupChat, Journal
from .proxy import ProxyConfig
from .routing import build_proxy, validate_routing
from .state import exclusive_state
from .credentials import read_runtime_credentials
from .operations import RuntimeStatus, latch_pause, pause_state, write_json


def prepare(bots=()):
    # No auto discovery; only our matcher is registered. Prevent raw event logs.
    logger.remove()
    logger.add(lambda message: print('运行状态异常，请核对本机日志策略与平台状态。'), level='ERROR', format='{level}')
    nonebot.init(_env_file=[Path(__file__).parent/'disabled-env-file'], driver='~httpx+~websockets', log_level='WARNING', qq_bots=list(bots))
    driver = nonebot.get_driver()
    driver.register_adapter(Adapter)
    return driver


def main():
    if os.environ.get('QQ_ENABLE_LIVE') != '1':
        print('未连接。此验证包默认离线；真实接入还需QQ应用、非空群名单、反代配置及部署验收。')
        return
    config = json.loads(Path(os.environ['QQ_SETTINGS_FILE']).read_text(encoding='utf-8'))
    credentials = read_runtime_credentials(os.environ)
    proxy_config = ProxyConfig(config['protocol'], config['base_url'], config['model'], credentials['MODEL_API_KEY'], thinking=config.get('thinking'))
    validate_routing(config, credentials.get('COCKPIT_API_KEY'))
    with exclusive_state(config['state_directory']):
        run_live(config, credentials['QQ_APP_ID'], credentials['QQ_APP_SECRET'], proxy_config, credentials.get('COCKPIT_API_KEY'))


def account_config(app_id, secret):
    # Only the combined group-at/C2C subscription exists upstream; rules reject C2C.
    from nonebot.adapters.qq.config import Intents
    intents = {name: False for name in Intents.model_fields}
    intents['c2c_group_at_messages'] = True
    return {'id': app_id, 'secret': secret, 'use_websocket': True, 'intent': intents}


def run_live(config, app_id, secret, proxy_config, cockpit_key=None):
    directory = Path(config['state_directory'])
    # Check the durable latch before creating any networking driver or model client.
    if pause_state(directory):
        raise RuntimeError('runtime_paused')
    journal = Journal(directory/'events.sqlite3')
    if journal.uncertain():
        latch_pause(directory, 'uncertain_send')
        raise RuntimeError('runtime_paused')
    driver = prepare([account_config(app_id, secret)])
    proxy = build_proxy(config, proxy_config, cockpit_key)
    core = GroupChat(app_id, config['groups'], journal, proxy.answer)
    recorder = RuntimeStatus(directory)
    heartbeat = None

    def publish_status():
        recorder.publish(core)
        if hasattr(proxy, 'routing_status'):
            write_json(directory / 'model-routing-status.json', proxy.routing_status())

    def activate():
        if pause_state(directory):
            core.pause()
            return False
        return core.activate()

    def fault(reason):
        core.pause()
        latch_pause(directory, reason)
        recorder.publish(core)

    async def allowed(bot: Bot, event: Event):
        return core.rejection(bot, event) is None

    matcher = nonebot.on_message(rule=Rule(allowed), priority=10, block=True)

    @matcher.handle()
    async def reply(bot: Bot, event: Event):
        try:
            result = await core.handle(bot, event)
            if result['status'] == 'uncertain':
                fault('uncertain_send')
            publish_status()
        except Exception:
            fault('runtime_error')

    async def publish_periodically():
        while True:
            await asyncio.sleep(10)
            try:
                if pause_state(directory):
                    core.pause()
                publish_status()
            except Exception:
                # A failed heartbeat must never leave the chatbot accepting work.
                core.pause()
                return

    @driver.on_startup
    async def startup():
        nonlocal heartbeat
        publish_status()
        heartbeat = asyncio.create_task(publish_periodically())

    @driver.on_bot_disconnect
    async def disconnected(bot: Bot):
        core.pause()
        recorder.connected = False
        recorder.publish(core)

    @driver.on_bot_connect
    async def connected(bot: Bot):
        recorder.connected = True
        activate()
        recorder.publish(core)

    @driver.on_shutdown
    async def shutdown():
        core.pause()
        recorder.connected = False
        if heartbeat is not None:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
        try:
            publish_status()
        finally:
            await proxy.close()

    activate()
    nonebot.run()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('未启动或已停止；请检查本机配置、状态数据库和平台权限。未输出密钥或原文。')
        raise SystemExit(1)
