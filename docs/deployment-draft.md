# ECS 部署草案：尚未启动

适用目标：现有 Ubuntu 22.04 + Docker Compose + Nginx + Node.js + SQLite；用户估计余量 500～800 MiB。此次未修改 ECS、网站或 Nginx。SSH 严格主机身份检查未通过，不能据此认定服务器离线或资源不足；需要从可信阿里云控制台核对 SSH 指纹与登录方式，不能关闭检查。

## 先取得真实资源基线

scripts/ecs-readonly-probe.sh 只读取系统内存、磁盘、短时 vmstat 和容器资源，不读密钥或配置。可以在可信控制台执行并将结果保存在本机；容器名等内部标识不必公开。应同时记录网站原有健康检查与正常请求延时，至少覆盖业务高峰；没有这些数据不能判定“安全共存”。

## 隔离与容量

Compose 使用独立 qq-pilot 项目和独立 qq-state 卷，无宿主机端口，不挂载网站目录、不操作网站数据库，不需要改 Nginx。当前应用已通过本机官方 WebSocket 接收和单个自有测试群回复验证；ECS 的实际网络及资源条件仍未验证。

草案给机器人容器设置 256 MiB 内存上限、同值 memswap_limit（即不额外使用 swap）、0.5 CPU、64 个 PID，根文件系统只读、非 root、移除额外能力；日志轮转 2 MiB × 2。256 MiB 是试运行上限，尚未得到 Linux 压测证明。内存上限只约束机器人容器，不能保证宿主机或网站无影响。

Windows 三轮合成负载的进程树峰值约 69 MiB；不包含真实网关/TLS或长期负载，不能用 500～800 减去 69 来估算服务器余量。镜像构建本身也会消耗资源，应在其他有余量的机器构建并转移镜像，再在 ECS 用 --no-build 启动。未在本机验证 Docker 构建或 Compose 语义，基础镜像标签也尚未固定到 digest。

## 配置和验证顺序

1. 本机已完成官方 QQ 应用创建、WebSocket 接收、单群 group_openid 绑定及 DeepSeek 实际回复。服务器迁移仍须单独配置凭据并保持群范围；不要把凭据放进聊天或仓库。
2. 本地复制 config.example.json 为 deploy/private/settings.json，填 protocol、base_url、模型别名和非空群名单，容器状态路径保持 /var/lib/qq-pilot。文件只供运行用户读取。另在本地环境配置 QQ_APP_ID、QQ_APP_SECRET、MODEL_API_KEY；QQ_ENABLE_LIVE 默认仍为 0。
3. 在有 Docker 的构建机器生成 qq-group-bot-pilot:batch2 镜像；本目录 requirements.lock 含版本和哈希。先进行无真实凭据的离线测试，再检查镜像与配置。不要把凭据加入 Docker 构建参数或镜像层。
4. 对照真实资源基线确认余量后，先在独立环境验证镜像、卷权限和资源限制。docker compose -f deploy/compose.yaml --profile manual config --quiet 仅校验配置，不渲染密钥；本批尚未运行该命令。
5. 后续明确开始联调时，设 QQ_ENABLE_LIVE=1，以 docker compose -f deploy/compose.yaml --profile manual up -d --no-build qq-pilot 启动。当前批次没有执行此步骤。先只允许一个测试群并持续观察网站与容器，再决定是否增加群。

试运行需记录真实模型成功、失败和额度情况，QQ 接收/发送与重连，docker stats、容器 OOM/退出状态、宿主机 MemAvailable、网站健康与延时。网站出现新的错误/明显延时、机器人 OOM，或宿主机余量持续恶化时先停止试验；不自动扩容或修改现有网站。完成至少一次覆盖实际业务高峰的观察后再评估常驻配置。

## 停止与回退

```sh
docker compose -f deploy/compose.yaml --profile manual stop qq-pilot
```

停止只针对新服务。需要移除容器时可 down，但不要使用 -v，保留事件去重和不确定发送状态；不要停止或重建网站的 Compose 项目。restart: no 表示本草案没有开机自动恢复。出现 uncertain 时保持停止并先核查平台，不重放旧事件。
