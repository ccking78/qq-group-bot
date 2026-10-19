"""Explicit local launcher: reads only named private files; secrets stay in-process."""
import argparse
import json
import os
from pathlib import Path
from dotenv import dotenv_values
from .enroll import read_credentials
from .proxy import ProxyConfig
from .routing import validate_routing

ROOT = Path(__file__).resolve().parents[1]


def load_local(settings_path):
    settings_path = Path(settings_path).resolve()
    private = settings_path.parent
    app_id, secret = read_credentials(private / "qq.env")
    app = json.loads((private / "app.json").read_text(encoding="utf-8"))
    receipt = json.loads((private / "group-enrollment.json").read_text(encoding="utf-8"))
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    groups = settings.get("groups")
    if app_id != app.get("app_id") or app_id != receipt.get("app_id"):
        raise ValueError("application_mismatch")
    # First local pilot is restricted to the one group proved by the nonce.
    if not isinstance(groups, list) or len(groups) != 1 or groups != receipt.get("groups") or not isinstance(groups[0], str) or not 1 <= len(groups[0]) <= 200:
        raise ValueError("unproven_group")
    state = Path(settings["state_directory"]).resolve()
    if state == private or not state.is_relative_to(private):
        raise ValueError("state_outside_private_directory")
    key = dotenv_values(private / "proxy.env", interpolate=False).get("MODEL_API_KEY")
    ProxyConfig(settings["protocol"], settings["base_url"], settings["model"], key, thinking=settings.get("thinking"))
    values = {"QQ_APP_ID": app_id, "QQ_APP_SECRET": secret,
              "MODEL_API_KEY": key, "QQ_SETTINGS_FILE": str(settings_path)}
    if settings.get('cockpit') is not None:
        cockpit_key = dotenv_values(private / 'cockpit.env', interpolate=False).get('COCKPIT_API_KEY')
        validate_routing(settings, cockpit_key)
        values['COCKPIT_API_KEY'] = cockpit_key
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(description="显式启动本机指定群聊天")
    parser.add_argument("--connect", action="store_true")
    parser.add_argument("--settings-file", type=Path, default=ROOT / "deploy/private/local-settings.json")
    args = parser.parse_args(argv)
    if not args.connect:
        print("未连接；需要 --connect 才启动指定群聊天。")
        return
    values = load_local(args.settings_file)
    previous = {key: os.environ.get(key) for key in (*values, "QQ_ENABLE_LIVE")}
    try:
        os.environ.update(values)
        os.environ["QQ_ENABLE_LIVE"] = "1"
        from .runtime import main as run_chat
        run_chat()
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("未启动或已停止；请核对本机凭据、已绑定群、反代配置和状态目录。")
        raise SystemExit(1)
