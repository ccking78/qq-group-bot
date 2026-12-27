"""Explicit synthetic model-only probe. Never imports or connects QQ."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qq_pilot.credentials import read_runtime_credentials
from qq_pilot.proxy import ModelUnavailable, ProxyConfig
from qq_pilot.routing import build_proxy


async def probe(settings, credentials, simulate_offline=False):
    if settings.get('cockpit') is None:
        raise ValueError('cockpit_configuration_required')
    fallback = ProxyConfig(settings['protocol'], settings['base_url'], settings['model'],
                           credentials['MODEL_API_KEY'], thinking=settings.get('thinking'))
    proxy = build_proxy(settings, fallback, credentials.get('COCKPIT_API_KEY'))
    class Offline:
        async def answer(self, *args): raise ModelUnavailable('model_request_failed')
        async def close(self): pass
    if simulate_offline:
        await proxy.primary.close()
        proxy.primary = Offline()
    started = time.monotonic()
    try:
        answer = await proxy.answer('这是一条合成接口连通测试，请只回复：连接成功。')
        return {'ok': bool(answer), 'qq_connected': False, 'simulated_cockpit_offline': simulate_offline,
                'elapsed_seconds': round(time.monotonic() - started, 2), **proxy.routing_status()}
    finally:
        await proxy.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='仅测试模型路由；默认不读取凭据、不连接网络或QQ')
    parser.add_argument('--request', action='store_true')
    parser.add_argument('--settings-file', type=Path)
    parser.add_argument('--credentials-file', type=Path)
    parser.add_argument('--simulate-cockpit-offline', action='store_true')
    args = parser.parse_args(argv)
    if not args.request:
        parser.print_help()
        return
    if args.settings_file is None or args.credentials_file is None:
        raise ValueError('explicit_files_required')
    settings = json.loads(args.settings_file.read_text(encoding='utf-8'))
    credentials = read_runtime_credentials({'QQ_CREDENTIALS_FILE': str(args.credentials_file)})
    print(json.dumps(asyncio.run(probe(settings, credentials, args.simulate_cockpit_offline)), ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('{"ok":false,"reason":"model_probe_failed","qq_connected":false}')
        raise SystemExit(1)
