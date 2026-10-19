# Cockpit 优先与 DeepSeek 自动回退

本批只扩展文字生成。官方 QQ 白名单、仅 @ 纯文字、单请求、短期上下文、SQLite 去重及未知发送暂停规则沿用原实现。图片识别、生图和表情包尚未接入。

## 配置与兼容

旧 settings.json 不含 `cockpit` 时继续使用原单模型路径；OpenAI 兼容与 Gemini 原生均保留。启用双模型时，以 `config.cockpit.example.json` 为模板，保留已验证的 groups 和 state_directory，不覆盖数据库。

同一个既有凭据文件新增 `COCKPIT_API_KEY`；原 `MODEL_API_KEY` 仍只用于官方 DeepSeek。模型、群消息均不能修改目标地址或密钥。容器仍使用原来的两个只读配置挂载，256 MiB / 0.5 CPU / 64 PID，无公开端口。

主模型固定 `gpt-6-luna`、`reasoning_effort: low`；备用为官方 `https://api.deepseek.com` 的 `deepseek-flash`，thinking disabled。用户本机 Cockpit 的模型别名及兼容性以本机实际验证为准，不据此宣称官方 API 账号可用性或额度。

本机启动器仅在明确配置 cockpit 时读取同一私有目录 cockpit.env 的 COCKPIT_API_KEY。旧离线迁移工具遇到启用 Cockpit 的本机配置会明确拒绝导出，避免把 localhost 当成 ECS 可访问地址或静默丢弃主模型；当前 ECS 部署应在服务器现有凭据和最新状态上增量配置。

## 回退行为

- 每条新问题先尝试 Cockpit；连接超时 3 秒，主模型总等待上限 20 秒。
- 网络/读取失败、主模型总超时、HTTP 401/404/408/429/5xx：调用一次 DeepSeek，并将主模型冷却 60 秒。冷却从故障确认时开始，期间新问题直接走 DeepSeek。
- 冷却结束后，下一条新问题重新尝试 Cockpit；成功答案直接用于该次回复。无定时模型探测、无额外计费心跳。
- 备用模型总等待上限 45 秒，双模型预算最多约 65 秒，仍受群处理器 70 秒总生成限制。两端均失败则记录 failed，不重放该消息。
- 取消请求、正常拒答、HTTP 400/403、重定向、工具调用、超长/空/截断/畸形答案不触发换模型。
- 回退只发生于生成阶段。QQ 提交结果未知时持久暂停，不用备用模型再次回复。同一问题可能在主模型超时后又调用备用模型，取消不保证 Cockpit 上游已停止处理或免计用量。
- 三轮上下文可随当前请求传给所选模型，保存在内存；清空及群成员隔离规则不变。

`state_directory/model-routing-status.json` 只记录最近一次成功 provider、进程内主模型故障次数及剩余冷却秒数；不含正文、密钥或群标识。状态在处理后和 10 秒心跳更新，重启后冷却归零；旧文件不是服务存活凭据，需一起检查 runtime-status.json 新鲜度。guardian 的既有心跳格式与判定保持不变。

## 私有连接

ECS 不能使用 Windows 的 localhost。两端加入同一 Tailscale 私网；Windows 用 Serve 的私网 HTTPS 代理到 `http://127.0.0.1:59950`，Cockpit 本身仍仅本机监听。保持 Funnel 关闭，以 HTTPS 设备域名 `/v1` 作为 ECS 主模型地址，TLS 验证必须开启。

Windows 客户端不接管 DNS、不接收子网路由。ECS 客户端不启用 Tailscale SSH、出口或子网路由，accept-dns=false、accept-routes=false、shields-up，netfilter-mode=off 保留既有防火墙规则。系统 DNS 不接管时，配合 `deploy/compose.cockpit.yaml`，通过私有部署环境文件提供 QQ_COCKPIT_HOST（不含协议及路径）和 QQ_COCKPIT_TAILSCALE_IPV4（Windows 私网 IPv4），仅为机器人容器增加域名映射，保留 HTTPS 主机名和证书验证。设备私网地址变化时同步更新映射；旧地址失联时回退备用。只能以实际容器出站请求验证是否连通，不能只看设备在线。默认 tailnet 可能允许所有自有设备互通；限制到 ECS -> Windows TCP443 的访问策略需另行确认及验收，不宣称已配置设备级最小权限。

HTTPS 注册需要用户本人批准。未来新增 tailnet 成员也应重新核对访问策略。关闭本机/休眠/断网会使主模型失联，届时回退 DeepSeek；本批模拟故障测试与实际关机测试须分别记录。

## 模型探测与上线

`python -B scripts/check_model_route.py` 默认只显示帮助，不读取凭据或联网。明确传入 `--request --settings-file <私有文件> --credentials-file <私有文件>` 才发一条固定合成模型问题；`--simulate-cockpit-offline` 只在探测进程中模拟主模型失联，不关闭 Cockpit，不连接 QQ。输出只含成功与路由状态。

上线前：通过离线测试和 Linux 容器检查；确认私网 HTTPS、独立密钥及容器实际主备探测成功；停止 guardian 等待 bot 停止后备份最新状态和私有配置；保留回滚镜像，更新配置和正式镜像；重新创建机器人容器后更新 guardian 精确容器 ID，再启动 guard。保持原状态卷，不从旧本机数据覆盖。原网站 ID、启动时间、重启次数与健康状态须一致。

移除 cockpit 配置可恢复单模型，但凭据文件中的可选密钥不会因此自动删除；凭据轮换/撤销由用户管理。回滚代码时应同时恢复兼容的凭据文件结构，旧版本拒绝未知 COCKPIT_API_KEY 字段。

## 参考

- [Cockpit v1.3.70](https://github.com/jlcodes99/cockpit-tools/releases/tag/v1.3.70)：本机用户已验证版本。
- [OpenAI Chat Completions 参数](https://developers.openai.com/api/reference/python/resources/chat/subresources/completions/methods/create)：reasoning_effort 请求字段；不是 Cockpit 内部转发保持原值的证明。
- [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)：私网 HTTPS 转发与本人启用流程。
- [Tailscale 官方稳定包](https://pkgs.tailscale.com/stable/)：Windows 签名包及 Linux 静态包。
