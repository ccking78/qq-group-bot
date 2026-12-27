# 第九批：Cockpit 优先与 DeepSeek 回退云端验收

2026-10-19，本批已在用户授权下部署到 ECS，并由用户在原测试群确认三个阶段均收到真实回复。仅扩展文字模型路由；框架仍为 NoneBot2 + QQ 官方适配器。

## 当前行为

```text
QQ群 @ → 原有白名单、限频、单并发及去重
       → Cockpit（本机，Tailscale Serve 私网 HTTPS）
          └→ 可回退故障：DeepSeek 一次，Cockpit 冷却 60 秒
       → 冷却结束后的新问题重新优先 Cockpit
       → 原群提交；发送结果未知时持久暂停
```

主模型为本机 Cockpit 的 gpt-6-luna，传入 reasoning_effort=low；备用为原官方 DeepSeek deepseek-flash、thinking disabled。主模型总等待 20 秒、备用 45 秒，群处理器仍有 70 秒生成总上限。具体回退条件见 [路由说明](cockpit-routing.md)。这证明兼容接口接受了请求，不证明 Cockpit 内部转发参数或上游账户额度。

## 已完成验证

- Windows 离线测试 251 项通过（6.34 秒），git diff --check 通过。
- [Linux CI](https://github.com/ccking78/qq-group-bot/actions/runs/39266854922) 成功，head 为 78f603b55cb2c9cae188257c3908f4e68252145c：镜像构建、离线容器检查及九项真实 Docker/systemd 合成演练通过。演练使用隔离夹具，无真实 QQ 或模型调用，不触及生产 ECS，不包含宿主机重启。
- 下载 ZIP 对比 GitHub artifact digest；镜像 gzip 对比 SHA256 文件；上传后再次校验，载入镜像的 OCI 摘要和 RootFS 层与归档一致。ECS 不构建镜像。
- 新镜像的受限临时容器不连接 QQ、不挂状态卷。真实 Cockpit 合成探测成功，约 11.66 秒；模拟主模型失联后的真实 DeepSeek 探测成功，约 0.58 秒。
- 正式服务上线后，用户确认 Cockpit 回复；随后仅关闭新建的私网 Serve 入口 90 秒，用户确认备用回复，运行状态显示 provider=deepseek、primary_failures=1；入口自动恢复后，冷却结束，用户确认第三条新问题回复，状态重新显示 provider=cockpit。
- 故障窗口为北京时间 22:33:29 至 22:34:59；恢复后的 Serve 配置与窗口前完全相同，Funnel 关闭。没有停止 Cockpit 主服务或更换本机模型账号。
- 上线前停止 guardian，备份最新权威状态库和旧 source/私有配置；更新同一状态卷的运行容器及 guardian 精确容器 ID。没有用本机旧快照覆盖云端状态。
- 上线前 submitted=8，最终 22:36:53 检查 submitted=13、历史 failed=1；generating/dispatching/uncertain/canceled 均为 0，无暂停。提交总数含其他正常群问题，不将差值等同于三条测试。
- guardian enabled、armed、running，无故障锁。原网站容器 ID、启动时间及重启次数保持一致，健康检查正常；未重启原网站、Nginx、Docker 或宿主机。

## 资源短时采样

22:34:12 至 22:35:32，7 个样本、约 80 秒，覆盖主模型回复后的空闲与实际回退阶段：

| 项目 | 本次采样 |
| --- | --- |
| 机器人容器 | 49.66～55.18 MiB，内存上限仍为 256 MiB |
| guardian 服务含子进程 | 最高约 19.20 MiB |
| ECS tailscaled 服务 | 最高约 12.23 MiB |
| 主机 MemAvailable | 最低 951.15 MiB |

这是采样区间，不是内核历史峰值、长期容量承诺或本机 Cockpit 模型内存测量。最终单次检查 MemAvailable 约 984.8 MiB。

## 部署身份与运维

运行代码：78f603b55cb2c9cae188257c3908f4e68252145c。镜像标签 qq-group-bot-pilot:batch9，载入 OCI 镜像 ID sha256:352a6e81b57a25df70b82604b30b4573485ed8aa200a3dd672b8cf6c8d1957ca；归档 SHA256 为 02d19984449875877699d731c8f9b59aef66896f46d9879d852a74fa3a87d5f3。该 OCI ID 与镜像 config digest 不同。

部署使用 compose.yaml 加 compose.cockpit.yaml，仅为机器人容器增加私网 HTTPS 域名映射。两端不接管系统 DNS、不开子网路由或 Tailscale SSH；ECS 保留原防火墙。Cockpit 仍监听本机 localhost；未开放公网入口。凭据只读挂载，文件 600；本批传输已得到用户明确授权，凭据和私网设备地址不入仓库。

本机须保持开机、联网，Cockpit 与 Tailscale 正常运行，才能优先使用 Cockpit。不可达时按已验证规则回退 DeepSeek。本批验收的是私网入口故障，未实际关闭或重启 Windows；也未验证 ECS 整机重启、24 小时高峰共存。Tailnet 尚未实施仅 ECS 到 Windows TCP443 的最小访问策略，不宣称已收紧设备间 ACL。

回滚需先停止 guardian，保存最新云端状态；同时恢复旧代码、旧模型配置和旧凭据结构，重新创建旧镜像容器，更新 guardian 精确 ID。保留当前权威状态卷，不用上线前快照覆盖新消息。本批未延长临时 SSH 授权；到期后重新操作服务器需另行取得有效访问。
