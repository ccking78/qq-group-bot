"""Explicit official-QQ runtime. Default command never connects."""
import json
import os
from pathlib import Path
import nonebot
from nonebot.adapters.qq import Adapter, Bot, Event
from nonebot.log import logger
from nonebot.rule import Rule
from .group import GroupChat, Journal
from .proxy import ProxyConfig, TextProxy
from .state import exclusive_state
from .credentials import read_runtime_credentials

def prepare(bots=()):
    # No auto discovery; only our matcher is registered. Prevent raw event logs.
    logger.remove()
    logger.add(lambda message:print('运行状态异常，请核对本机日志策略与平台状态。'),level='ERROR',format='{level}')
    nonebot.init(_env_file=[Path(__file__).parent/'disabled-env-file'],driver='~httpx+~websockets',log_level='WARNING',qq_bots=list(bots))
    driver=nonebot.get_driver();driver.register_adapter(Adapter)
    return driver

def main():
    if os.environ.get('QQ_ENABLE_LIVE')!='1':
        print('未连接。此验证包默认离线；真实接入还需QQ应用、非空群名单、反代配置及部署验收。')
        return
    settings_path=Path(os.environ['QQ_SETTINGS_FILE'])
    config=json.loads(settings_path.read_text(encoding='utf-8'))
    credentials=read_runtime_credentials(os.environ)
    app_id=credentials['QQ_APP_ID'];secret=credentials['QQ_APP_SECRET']
    proxy_config=ProxyConfig(config['protocol'],config['base_url'],config['model'],credentials['MODEL_API_KEY'],thinking=config.get('thinking'))
    with exclusive_state(config['state_directory']):
        run_live(config, app_id, secret, proxy_config)


def account_config(app_id, secret):
    # Only the combined group-at/C2C subscription exists upstream; rules reject C2C.
    from nonebot.adapters.qq.config import Intents
    intents = {name: False for name in Intents.model_fields}
    intents['c2c_group_at_messages'] = True
    return {'id': app_id, 'secret': secret, 'use_websocket': True, 'intent': intents}


def run_live(config, app_id, secret, proxy_config):
    driver=prepare([account_config(app_id, secret)])
    proxy=TextProxy(proxy_config)
    core=GroupChat(app_id,config['groups'],Journal(Path(config['state_directory'])/'events.sqlite3'),proxy.answer)
    core.activate()
    async def allowed(bot:Bot,event:Event):return core.rejection(bot,event) is None
    matcher=nonebot.on_message(rule=Rule(allowed),priority=10,block=True)
    @matcher.handle()
    async def reply(bot:Bot,event:Event):
        try:await core.handle(bot,event)
        except Exception:core.pause()
    @driver.on_bot_disconnect
    async def disconnected(bot:Bot):core.pause()
    @driver.on_bot_connect
    async def connected(bot:Bot):core.activate()
    @driver.on_shutdown
    async def shutdown():core.pause();await proxy.close()
    nonebot.run()

if __name__=='__main__':
    try:main()
    except Exception:
        print('未启动或已停止；请检查本机配置、状态数据库和平台权限。未输出密钥或原文。')
        raise SystemExit(1)
