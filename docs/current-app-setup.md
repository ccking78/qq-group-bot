# 当前应用的本机配置与启动

2026-10-19：群聊小助手已通过真实 QQ 群问答验证。用户已将机器人加入本人担任群主的测试群；该应用使用 WebSocket。当前源码 128 项离线测试通过。

## 已完成的本机配置

- 用户在隐藏输入工具保存 QQ AppSecret。
- 从真实官方 GROUP_AT_MESSAGE_CREATE 事件完成一次性口令验证，保存一个群的绑定回执，并将官方 group_openid 合入本机配置。
- 用户保存并替换 DeepSeek API Key。当前使用 openai 接口、https://api.deepseek.com、deepseek-flash，thinking=disabled。
- 独立模型小请求返回 200；群内问答返回 200，QQ 状态为 submitted，用户确认收到回复。
- 第五批已迁移到 ECS 并通过一次真实群内回复；当前服务器正式入口为停止状态，没有常驻进程。服务器卷保存最新去重状态，本机快照仍停留在迁移前。

本机配置在 deploy/private/：app.json、qq.env、group-enrollment.json、local-settings.json、proxy.env 和 state/。Windows 私有目录已设置并核对 NTFS 权限，仅当前用户和 SYSTEM 可访问；文件同时被 Git 与 Docker 构建上下文忽略。迁移时仍须重新检查目标文件权限。

## 后续手动启动与停止

以下保留本机入口供回退参考。迁移后不要直接与服务器双开；回退前须停 ECS，并先迁回最新状态，再明确启动：

```powershell
Set-Location 'F:\ChatGPT\qq-group-bot\nonebot-pilot'
& 'F:\ChatGPT\work\qq-batch2-20261019\venv\Scripts\python.exe' -B -m qq_pilot.local --connect
```

不带 --connect 时只提示未连接并退出。启动器核对应用标识、已验证的单个群、模型配置及私有状态目录；不会扫描或自动加载其他凭据。保持终端运行，Ctrl+C 停止。关闭或断连会清空内存对话；数据库保留去重记录。不以重新启动重放旧消息。

## 替换模型密钥

在本人 PowerShell 终端中运行，并将完整 Key 粘贴到隐藏输入处：

```powershell
& 'F:\ChatGPT\work\qq-batch2-20261019\venv\Scripts\python.exe' -B 'F:\ChatGPT\qq-group-bot\nonebot-pilot\scripts\store_proxy_secret.py' --replace
```

该命令只替换 deploy/private/proxy.env 的 MODEL_API_KEY，不发起 API 请求。未带 --replace 时已有文件不会覆盖；无效输入不会替换旧值。密钥不放入聊天或命令行参数。QQ AppSecret 与模型 Key 是两份不同凭据。

若模型接口报错，先检查模型独立请求，再开始新的群内提问。本次旧模型凭据曾返回 401，替换后返回 200；没有保存旧密钥或服务商响应正文。

## 群绑定与迁移

已经完成绑定，不要重复运行 enroll 或填写可见群号。现有接收模式只接受本应用、非机器人发送者、纯文本 @ 事件及五分钟内正确口令；成功只保存应用、群官方标识和时间。绑定工具不调用模型或 QQ 发送 API。

当前应用允许未认证管理员在本人担任群主的群内使用；这里只记录该账户所见界面和已验证的测试群。公开服务及其他群资格需另行核实。

ECS 部署和一次性真实问答已通过，详见 ecs-verification-2026-10-19.md；常驻及高峰验证仍未完成。迁移时保留事件去重和不确定发送状态；出现 uncertain 时保持停止并核查平台实际结果，不清库重放。Gemini 反代保留双接口支持，尚未真实联调。
