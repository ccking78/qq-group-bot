# ECS 部署与迁移

2026-10-19。目标仍为 Ubuntu 22.04 + Docker Compose + Nginx + Node.js + SQLite。用户通过可信 Workbench 回传单次快照：总内存 1736 MiB、MemAvailable 1079 MiB、无 swap；根盘剩余约 34 GiB；Docker 29.9.0、Compose v5.6.0；原有容器约 44 MiB。该快照不代表业务高峰容量或长期共存验收。

第五批完成独立部署和单次回复后停止；第八批现已安装并启用常驻守护，两次真实回复和服务重启均通过。当前结果见 [第八批云端验收](ecs-continuous-verification-2026-10-19.md)，第五批历史结果保留于 [ECS 验证记录](ecs-verification-2026-10-19.md)。

官方主机指纹已经从 Workbench 核对，单独保存本机；不关闭 StrictHostKeyChecking。临时部署凭据及实际地址只在本机私有任务目录保存，不写入仓库。服务器使用 OpenSSH 8.9；该版本的 expiry-time 使用服务器本地时间的数字格式，不接受 Z 后缀。应从同一 UTC 到期时刻转换，不能延长原授权。[OpenSSH 8.9 解析实现](https://github.com/openssh/openssh-portable/blob/V_8_9_P1/misc.c#L2271)

第六批准备的常驻守护与离线运维工具已在第八批实装。安装、保护阈值、状态和备份边界见 [常驻运行手册](continuous-operation.md)。

## 在 ECS 外构建

GitHub 的 Container checks 工作流在 Linux runner 上构建运行镜像和测试镜像，执行离线测试，并检查 Compose 的非 root、只读根目录、状态卷、256 MiB 内存上限、0.5 CPU、64 PID、无公开端口及 restart=no。测试容器断网，仅使用虚构凭据，不接入 QQ 或模型。测试镜像为多进程框架测试预留 512 MiB，此值不用于运行容器。

基础镜像固定为官方 python:3.12-slim 的清单 digest；依赖通过版本和哈希锁定。官方 Actions 同样固定提交。工作流成功后导出运行镜像及 SHA256 文件，仅在私有仓库保留一天，便于传输到服务器，不在 ECS 上执行镜像构建。

本机有 Docker 时也可执行：

```powershell
python -B scripts/verify_container.py --work-directory 'F:\ChatGPT\work\qq-container-check'
```

## 首次迁移参考：停止本机并导出配置

确认本机聊天进程已停止后，在项目目录执行：

```powershell
python -B -m qq_pilot.migration export
```

结果只写入 deploy/private/ecs-export/：credentials.json、settings.json、events.sqlite3 和格式回执。QQ 与模型凭据保存在 JSON 中，不经 shell 插值；group_openid 沿用已验证的单群绑定，状态路径改为 /var/lib/qq-pilot。私有字段不额外导出。导出过程持有单实例锁，以 SQLite backup 保存一致快照；有 generating、dispatching 或 uncertain 状态时拒绝导出，不替用户改状态。目标已存在时不覆盖。目录包含真实凭据，不能提交、加入镜像或公开分享。

## 首次迁移参考：服务器落地顺序

1. 核对现有网站健康、容器状态、内存与磁盘。为机器人使用新的独立目录；确认没有覆盖已有服务的目录、容器或卷。
2. 传输通过 CI 的镜像归档、校验文件和公开部署文件；核验 SHA256 后 docker load。部署时只用 --no-build 和 --pull never，不在服务器编译依赖或更新原有镜像。
3. 通过已核验的 SSH 加密连接单独传输私有导出文件。将 credentials.json、settings.json 放到部署文件旁的 private/；目录仅 root 可遍历，两个绑定文件 chmod 600 并归 UID/GID 10001。Docker 仅挂载这两个文件；凭据不会出现在 Compose 环境变量列表里。
4. 使用独立 qq-pilot Compose 项目、qq-state 卷。先执行 config --quiet，再 create --no-build --pull never；不启动网络聊天。
5. 使用 compose.offline.yaml 的 network_mode=none 覆盖文件，挂入私有 events.sqlite3，再运行 qq_pilot.migration import。目标 /var/lib/qq-pilot 中已有 events.sqlite3 时拒绝覆盖。导入持有同一单实例锁，保留原事件哈希与状态，不重放旧消息。
6. 校验容器 UID 10001、只读配置、状态目录可写及导入状态，再显式设置 QQ_ENABLE_LIVE=1 开始有时限的单群试运行。默认 QQ_ENABLE_LIVE=0，普通启动只提示未连接并退出。试运行结束后先停止，保留数据库。

Compose 不发布任何宿主机端口，不挂载网站目录或数据库，不需要改 Nginx。根文件系统只读、去除额外能力、禁止提权，日志轮转 2 MiB × 2；restart=no。256 MiB 是试运行边界，必须由真实 Linux 运行观测验证，不能由 Windows 约 69 MiB 的合成负载结果推导。

## 停止与状态保留

```sh
systemctl stop qq-pilot-guard.service
docker compose --project-name qq-pilot -f deploy/compose.yaml --profile manual stop qq-pilot
```

停止只针对新机器人。不要对生产 qq-pilot 项目使用 down -v，不清理状态后重试旧消息。验证脚本中的随机 qq-container-check-* 是只含虚构数据的独立 CI 项目，其清理不适用于服务器。

试运行需记录机器人内存与 CPU、OOM/退出状态、宿主机 MemAvailable、原有网站状态与延时、模型和 QQ 提交结果。出现新的站点异常、机器人 OOM 或资源持续恶化时先停止机器人，不自动扩容或修改现有网站。一次问答成功与长期业务高峰共存分别验收。
