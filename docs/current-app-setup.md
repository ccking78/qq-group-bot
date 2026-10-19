# 当前应用配置与常驻运维

2026-10-19：群聊小助手已通过真实 QQ 群问答验证。用户已将机器人加入本人担任群主的测试群；该应用使用 WebSocket。当前源码 216 项离线测试通过。

## 已完成的本机配置

- 用户在隐藏输入工具保存 QQ AppSecret。
- 从真实官方 GROUP_AT_MESSAGE_CREATE 事件完成一次性口令验证，保存一个群的绑定回执，并将官方 group_openid 合入本机配置。
- 用户保存并替换 DeepSeek API Key。当前使用 openai 接口、https://api.deepseek.com、deepseek-flash，thinking=disabled。
- 独立模型小请求返回 200；群内问答返回 200，QQ 状态为 submitted，用户确认收到回复。
- 第八批已在 ECS 安装并启用 qq-pilot-guard.service；首次启动与服务重启后均完成真实回复并获用户确认。服务器卷保存最新去重状态，本机快照仍停留在迁移前。

本机配置在 deploy/private/：app.json、qq.env、group-enrollment.json、local-settings.json、proxy.env 和 state/。Windows 私有目录已设置并核对 NTFS 权限，仅当前用户和 SYSTEM 可访问；文件同时被 Git 与 Docker 构建上下文忽略。迁移时仍须重新检查目标文件权限。

## 当前常驻运维

服务器当前由 systemd 守护，代码在 /opt/qq-group-bot-pilot/source，Compose 在 source/deploy/compose.yaml。unit 的 guardian.json 参数按实际位置渲染到 source/deploy/private/guardian.json。普通 Compose 仍默认离线；现有正式容器由显式启用配置创建，固定完整 ID 由守护核对。

```sh
systemctl status qq-pilot-guard.service --no-pager
systemctl stop qq-pilot-guard.service
```

日常停机先停止守护，保留状态卷。不直接用旧本机快照双开；不使用 down -v。清楚暂停原因并完成核查后，才通过运行手册的恢复步骤启动服务。服务 enable 与 armed 已配置，真实整机重启尚未实测。

## 本机回退参考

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

该命令只替换本机 deploy/private/proxy.env 的 MODEL_API_KEY，不发起 API 请求，也不会更新 ECS 的 credentials.json。云端密钥轮换需先停止守护，通过已核验的加密连接单独同步受保护文件并核对权限，再受控恢复；密钥仍不进入聊天或 shell 参数。未带 --replace 时已有文件不会覆盖；无效输入不会替换旧值。密钥不放入聊天或命令行参数。QQ AppSecret 与模型 Key 是两份不同凭据。

若模型接口报错，先检查模型独立请求，再开始新的群内提问。本次旧模型凭据曾返回 401，替换后返回 200；没有保存旧密钥或服务商响应正文。

## 群绑定与迁移

已经完成绑定，不要重复运行 enroll 或填写可见群号。现有接收模式只接受本应用、非机器人发送者、纯文本 @ 事件及五分钟内正确口令；成功只保存应用、群官方标识和时间。绑定工具不调用模型或 QQ 发送 API。

当前应用允许未认证管理员在本人担任群主的群内使用；这里只记录该账户所见界面和已验证的测试群。公开服务及其他群资格需另行核实。

ECS 常驻安装、两次真实回复和服务重启已通过，详见 [第八批云端验收](ecs-continuous-verification-2026-10-19.md)；真实整机重启及长期高峰验证仍未完成。迁移时保留事件去重和不确定发送状态；出现 uncertain 时保持停止并核查平台实际结果，不清库重放。Gemini 反代保留双接口支持，尚未真实联调。
