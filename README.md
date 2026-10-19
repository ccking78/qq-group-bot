# QQ 群聊机器人：官方接入验证包

2026-10-19。复用 NoneBot2 2.5.0 和 QQ 官方 API 适配器 1.7.3，补充指定群的纯文本问答策略。当前使用 DeepSeek 官方 API；保留 OpenAI 兼容和 Gemini 原生两种接口，供后续 Gemini 反代接入。项目独立于微信摘要仓库。

## 最新验证结果

- 216 项离线测试通过，覆盖真实框架事件分发、接收过滤、群绑定、上下文隔离、重复消息、发送不确定状态、双接口及 DeepSeek 请求格式。
- QQ 官方 WebSocket 已真实连接；通过一次性口令收到测试群 @ 事件，已绑定一个测试群的官方 group_openid。
- 更新本机模型密钥后，DeepSeek 独立小请求返回 200；随后群内提问同样返回 200，QQ 发送状态为 submitted，用户确认收到回复。
- 第五批完成 ECS 单次问答后停止。第八批已在 ECS 安装并启用常驻守护，首次启动和受控服务重启后各完成一次真实回复，用户均确认收到；原网站保持健康且未重启。

操作和凭据维护见 [当前应用配置](docs/current-app-setup.md)。本机故障与验证记录见 [联调结果](docs/live-verification-2026-10-19.md)，服务器结果见 [ECS 验证](docs/ecs-verification-2026-10-19.md)。

第六批加入固定容器守护、持久暂停、脱敏状态、停止后的备份及恢复；第八批已在 ECS 实装并验证服务重启。见 [常驻与运维手册](docs/continuous-operation.md) 和 [第八批云端验收](docs/ecs-continuous-verification-2026-10-19.md)。真实整机重启及长期高峰共存仍未验收。

第七批已在独立 Ubuntu 22.04 VM 完成九项真实 systemd/Docker 演练，覆盖守护被 SIGKILL、网站健康异常、受控恢复、暂停不能被重启绕过和真实卷备份恢复。全部使用断网容器与虚构数据，未接入用户 ECS 或真实 QQ/模型。详见 [第七批验收](docs/batch7-verification-2026-10-19.md)。

## 行为范围

只接收已配置 QQ 应用、明确群名单中的官方 GroupAtMessageCreateEvent，处理纯文本 @ 问答。普通群消息、私聊、附件、引用、其他应用或群、过期消息均不调用模型。通过官方 API 向原群回复，并携带原消息 ID。

核心最多配置 5 个群；本机启动器进一步限制为已通过口令验证的一个群。全局同时处理 1 条，忙时忽略新请求；每成员至少间隔 10 秒、每群最多 60 次/小时。短对话按应用、群、成员隔离，最多 3 轮，15 分钟后按访问清理，只在内存中保存。程序暂停或断连时清空上下文。

SQLite 保存标识及问题的哈希、时间和处理状态，不保存问答原文；哈希不等同于匿名化。已完成记录保留 30 天；发送结果不确定/在途发送记录须保留至核查，不自动过期。最多 50000 条，满时拒绝新请求。单实例锁覆盖运行周期。

模型失败不重试、不切换协议。QQ 业务层每条消息只提交一次；适配器自身在令牌失效等情况下可能协议级重发，因此不宣称网络层“恰好一次”。发送结果不确定时持久化 uncertain 并暂停；重启也不重放。此时应停止并核查实际发送结果，保留状态库。

## 模型配置

| protocol | base_url 示例 | 请求及认证 |
| --- | --- | --- |
| openai | https://api.deepseek.com | POST /chat/completions，Authorization: Bearer |
| openai | https://your-proxy.example/v1 | POST /chat/completions，Authorization: Bearer |
| gemini | https://your-proxy.example/v1beta | POST /models/{model}:generateContent，x-goog-api-key |

DeepSeek 当前实际验证配置见 config.deepseek.example.json：model 为 deepseek-flash，thinking 为 disabled。请求只保留最终文本，接受为空的 tool_calls/function_call 字段，但拒绝实际工具请求；不返回或保存 reasoning_content。接口参数依据 [DeepSeek 官方文档](https://api-docs.deepseek.com/zh-cn/) 和 [思考模式说明](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)。

Gemini 模型 ID 使用反代实际提供的别名，尚未进行真实 Gemini 请求。base_url 包含 API 前缀，不包含完整方法路径；除字面本机地址外须 HTTPS。同一次请求只使用选定协议，不自动尝试另一种。只发送文本，关闭工具、流式输出和自动重定向；拒绝空、截断、超大响应及群 @ 标签。最大输出 token 参数为 768。

实际配置和密钥仅在 deploy/private/ 保存，并被 Git 和 Docker 构建上下文忽略。本机可通过 QQ_APP_ID、QQ_APP_SECRET、MODEL_API_KEY 注入凭据；容器使用 QQ_CREDENTIALS_FILE 指定的只读 JSON 文件。QQ_SETTINGS_FILE 指向配置。groups 填官方 group_openid，容器状态目录使用 /var/lib/qq-pilot。

## 离线复现

在独立 Python 3.12 虚拟环境安装 requirements-test.lock：

```powershell
python -m pip install --require-hashes -r requirements-test.lock
python -B -m pytest -q -p no:cacheprovider tests
python -B -m qq_pilot.runtime
```

最后一条在没有 QQ_ENABLE_LIVE=1 时提示未连接并退出。测试使用合成事件和 HTTPX MockTransport，不加载真实凭据。实际本机启动须显式使用 qq_pilot.local --connect，详见当前应用配置。

## 资源与部署边界

第二批 Windows Python 3.12 合成负载：三轮各 300 条虚构群 @ 消息，整棵进程树峰值 69.05 / 68.98 / 69.11 MiB；实际载荷 Python 进程历史峰值 62.73 / 62.64 / 62.79 MiB。早期仅测启动器的数值已标记无效。

这些短时测量未包含真实网关、网络 TLS、模型等待和长期负载，不能当作 Linux 容器内存承诺。本机没有 Docker；独立 Linux CI 已完成镜像构建和 216 项测试，并验证容器限制。ECS 实际单次问答通过，约 62 秒、15 个样本中的容器内存峰值为 44.9 MiB，宿主机可用内存最低约 1011 MiB；原网站保持健康、启动时间和重启次数未变。该短时结果不能代替长期与高峰验证。

第八批正式服务重启后约 183 秒、19 个样本中，机器人容器采样最高 46.7 MiB，守护服务含子进程采样最高约 18.56 MiB；宿主机可用内存最低约 991 MiB，原网站健康且未重启。详细边界见 [第八批云端验收](docs/ecs-continuous-verification-2026-10-19.md)。

部署与停止方法见 docs/deployment-draft.md；开源项目选择见 docs/upstream-evidence.md。父目录的早期 JavaScript 原型继续保持停用。

第五批增加离线配置与状态迁移：`python -B -m qq_pilot.migration export` 在私有目录生成 ECS 配置和去重状态快照，不连接网络；拒绝未完成发送和覆盖目标。服务器使用已验证镜像，不在现有网站机器上构建。步骤见 docs/deployment-draft.md。


Cockpit 优先、DeepSeek 故障回退的配置和验收步骤见 [模型路由](docs/cockpit-routing.md)。默认未配置 cockpit 时继续沿用当前单模型；实际是否已上线以部署验收记录为准。

第九批已完成云端主模型、真实私网入口故障回退及恢复后三段群内验收；当前资源和已验证边界见 [第九批部署验收](docs/cockpit-deployment-2026-10-19.md)。
