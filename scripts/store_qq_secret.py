"""Human-only local hidden input. Does not open QQ, connect, or print a secret."""
import getpass
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def save_secret(secret):
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,512}", secret):
        raise ValueError("invalid_secret_format")
    private = ROOT / "deploy" / "private"
    app = json.loads((private / "app.json").read_text(encoding="utf-8"))
    target = private / "qq.env"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write("QQ_APP_ID=" + app["app_id"] + "\nQQ_APP_SECRET=" + secret + "\n")
    settings = private / "local-settings.json"
    if not settings.exists():
        config = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        config["state_directory"] = str(private / "state")
        with settings.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(config, ensure_ascii=False, indent=2) + "\n")


def main():
    if not sys.stdin.isatty():
        raise ValueError("interactive_terminal_required")
    print("仅保存到本机 deploy/private/qq.env，不连接QQ或模型。已有文件不会覆盖。")
    secret = getpass.getpass("粘贴 QQ AppSecret（输入隐藏，不要发送到聊天）：")
    save_secret(secret)
    print("QQ 凭据已本机保存；仍未启动连接。")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("未完成保存；请核对本机输入、文件权限或已有配置，勿把密钥发到聊天。")
        raise SystemExit(1)
