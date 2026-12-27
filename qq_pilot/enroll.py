"""One-time group enrollment; receives a nonce, never sends or calls a model."""
import argparse
import asyncio
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

import nonebot
from dotenv import dotenv_values
from nonebot.adapters.qq import Bot, Event, GroupAtMessageCreateEvent
from nonebot.rule import Rule

from .runtime import prepare
from .state import exclusive_state


class Enrollment:
    def __init__(self, app_id, output, clock=time.time):
        if not app_id:
            raise ValueError("missing_app")
        self.app_id, self.output, self.clock = app_id, Path(output), clock
        self.started = clock()
        self.code = "qq-setup-" + secrets.token_hex(12)
        self.done = False

    def matches(self, bot, event):
        now = self.clock()
        if self.done or not 0 <= now - self.started < 300:
            return False
        if str(bot.self_id) != self.app_id:
            return False
        if not isinstance(event, GroupAtMessageCreateEvent) or not event.is_tome():
            return False
        if event.author.bot or not event.author.member_openid or not event.id:
            return False
        if not event.group_openid or len(event.group_openid) > 200:
            return False
        if event.attachments or event.msg_elements or event.reply or event.message_type not in (None, 0):
            return False
        if any(part.type != "text" for part in event.get_message()):
            return False
        if event.get_plaintext().strip() != self.code:
            return False
        try:
            timestamp = datetime.fromisoformat(event.timestamp.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                return False
            at = timestamp.timestamp()
        except (ValueError, OverflowError):
            return False
        return int(self.started) <= at <= now + 5 and now - at <= 120

    def accept(self, bot, event):
        if not self.matches(bot, event):
            return False
        self.done = True
        self.output.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"app_id": self.app_id, "groups": [event.group_openid],
                           "confirmed_at": datetime.fromtimestamp(self.clock(), timezone.utc).isoformat()},
                          ensure_ascii=False, indent=2) + "\n"
        fd = os.open(self.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(body)
        return True


def read_credentials(path):
    values = dotenv_values(path, interpolate=False)
    app_id, secret = values.get("QQ_APP_ID", ""), values.get("QQ_APP_SECRET", "")
    if not re.fullmatch(r"[0-9]{5,20}", app_id or "") or not re.fullmatch(r"[A-Za-z0-9_-]{16,512}", secret or ""):
        raise ValueError("invalid_local_credentials")
    return app_id, secret


def wire(driver, enrollment):
    async def allowed(bot: Bot, event: Event):
        return enrollment.matches(bot, event)
    matcher = nonebot.on_message(rule=Rule(allowed), priority=0, block=True)
    @matcher.handle()
    async def receive(bot: Bot, event: Event):
        try:
            if enrollment.accept(bot, event):
                print("测试群标识已保存；未启用聊天，未调用模型。")
                driver.exit()
        except Exception:
            print("未完成绑定，请检查本机文件状态；未输出事件原文或凭据。")
            driver.exit()
    return matcher


def main(argv=None):
    parser = argparse.ArgumentParser(description="仅接收一次性口令，不调用模型或发言")
    parser.add_argument("--connect", action="store_true")
    parser.add_argument("--credentials-file", type=Path)
    parser.add_argument("--settings-file", type=Path)
    args = parser.parse_args(argv)
    if not args.connect:
        print("未连接。只有明确指定 --connect 才开始测试群绑定。")
        return
    if not args.credentials_file or not args.settings_file:
        raise ValueError("explicit_local_files_required")
    app_id, secret = read_credentials(args.credentials_file)
    settings = json.loads(args.settings_file.read_text(encoding="utf-8"))
    if settings.get("groups") != []:
        raise ValueError("already_configured_groups")
    output = args.settings_file.with_name("group-enrollment.json")
    if output.exists():
        raise ValueError("existing_receipt_not_overwritten")
    with exclusive_state(settings["state_directory"]):
        from .runtime import account_config
        driver = prepare([account_config(app_id, secret)])
        enrollment = Enrollment(app_id, output)
        wire(driver, enrollment)
        timer = None
        @driver.on_bot_connect
        async def connected(bot: Bot):
            if str(bot.self_id) == app_id:
                print("官方QQ连接已建立；可以在测试群发送上述口令。", flush=True)
        @driver.on_startup
        async def start_timer():
            nonlocal timer
            print("请在刚添加机器人的测试群 @机器人，发送以下一次性口令（5分钟内有效）：")
            print(enrollment.code)
            async def expire():
                await asyncio.sleep(300)
                print("绑定窗口已结束。")
                driver.exit()
            timer = asyncio.create_task(expire())
        @driver.on_shutdown
        async def stop_timer():
            if timer:
                timer.cancel()
        nonebot.run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("未启动绑定；请检查本机凭据、配置、现有绑定记录或单实例状态。")
        raise SystemExit(1)
