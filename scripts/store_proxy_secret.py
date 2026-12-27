"""Local hidden input for the user-managed proxy; no network access."""
import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def save_secret(secret, replace=False):
    if not secret or len(secret) > 1000 or any(not 33 <= ord(char) <= 126 for char in secret):
        raise ValueError("invalid_proxy_secret")
    private = ROOT / "deploy" / "private"
    if not (private / "group-enrollment.json").is_file():
        raise ValueError("bind_group_first")
    target = private / "proxy.env"
    body = "MODEL_API_KEY=" + json.dumps(secret) + "\n"
    pending = private / "proxy.env.pending" if replace else target
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(body)
    if replace:
        os.replace(pending, target)


def main():
    parser = argparse.ArgumentParser(description="仅在本机隐藏输入模型API密钥")
    parser.add_argument("--replace", action="store_true", help="显式替换现有模型密钥")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise ValueError("interactive_terminal_required")
    print("仅保存模型密钥到本机，不连接模型或QQ；只有 --replace 才替换旧值。")
    save_secret(getpass.getpass("模型 API 密钥（隐藏输入，不是QQ AppSecret）："), replace=args.replace)
    print("模型密钥已本机保存，尚未启动聊天。")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("未完成保存，请检查输入、群绑定或已有配置；勿把密钥发到聊天。")
        raise SystemExit(1)
