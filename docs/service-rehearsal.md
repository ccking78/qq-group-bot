# 第七批：独立 Ubuntu 22.04 系统服务演练

本批继续沿用“先完成不需要用户操作的任务，ECS 操作搁置”的安排。所有在线测试仅在 GitHub 创建的可丢弃 Ubuntu 22.04 VM 执行；不连接用户 ECS、QQ 或 DeepSeek。

## 为什么补这一层

第六批验证了策略、状态库和镜像限制，但 systemd 仅静态校验。第七批用真实 Docker 和 systemd 验证跨进程生命周期，包括守护主进程被 SIGKILL 后的停止命令是否实际执行。[systemd.service 官方说明](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html#ExecStopPost=) 指明 ExecStopPost 也用于主进程意外退出，并提供 SERVICE_RESULT。

生产 unit 的停止后处理改为 --service-stop。正常停止只停止固定机器人；异常退出先保存 guardian_failed 暂停，再停止机器人。已存在的网站/内存等暂停原因会保留。暂停元数据损坏或不可写时仍尝试范围受限的停止，并报告错误，不声称暂停保存成功。

## 演练隔离

- 仅允许 GitHub-hosted、root、systemd 为 PID 1 的 Ubuntu 22.04 VM；拒绝 self-hosted、远程 Docker 配置、已有生产部署目录、已有 qq-pilot 容器或状态卷。默认运行脚本只提示未执行；执行须显式确认 disposable runner。
- 所有容器 network=none，只用虚构 AppID/凭据/群标识。宿主机环境由 env -i 清空，只保留运行演练所需的固定环境项。
- 测试网站是真实的独立健康检查容器；测试机器人是单独夹具镜像，写入合成去重记录和心跳，不实现 QQ 或模型联网。
- 正式镜像仍从 qq_pilot 源代码构建；CI 对镜像中的 runtime.py 与生产源文件做 SHA256 比对。夹具镜像不会作为部署产物导出。
- 使用从生产模板派生的临时 unit，仅替换本次目录和 RuntimeDirectory；资源限制、沙箱、正式启停入口与停止后处理保留。生产 guard 的检查间隔和恢复等待没有为演练缩短。
- 删除前重新核对新建容器和卷的专用随机标签，unit 和目录只使用本次随机名称。不对用户服务器执行清理，不使用生产 down -v。

## 九项真实生命周期场景

| 场景 | 验收要求 |
| --- | --- |
| 未 armed | unit 跳过启动，机器人保持停止 |
| enable 状态 | unit 可 enable 并读回 enabled；不重启测试 VM，不宣称实测开机自启 |
| 正常启停 | 网站健康后机器人启动，正常停止不新增故障暂停 |
| 守护主进程 SIGKILL | ExecStopPost 实际停止机器人，保存 guardian_failed |
| 暂停后重启服务 | 不启动机器人，暂停不能被 service start 绕过 |
| 网站健康异常 | 只停机器人，测试网站容器 ID/启动时间/重启次数不变 |
| 机器人非 OOM 崩溃 | 等待生产设定的约 60 秒后受控恢复，原合成去重记录不增加 |
| 发送不确定 | 记录 uncertain 并停止，服务重启仍不能绕过 |
| 停止后的真实卷备份恢复 | submitted/uncertain 均保留；新目录恢复强制暂停，拒绝解除未核查的不确定状态 |

九项演练已全部通过，[验收记录](batch7-verification-2026-10-19.md) 给出 CI 和版本信息。测试结果由独立 CI 的 guardian-service-rehearsal.json 记录。测试夹具验证的是 Docker、systemd、进程锁和状态保护链路，不能代替 QQ 官方网关、模型网络、真实网站业务延时或 ECS 资源验收。

## 仍搁置的用户服务器工作

安装/启用新 unit、切换新镜像、实际开机恢复、QQ 长连、真实内存峰值及覆盖网站高峰的长期验收继续搁置。服务器最新状态卷保持权威，本机旧快照不能覆盖它。本批未创建后台监控或定时通知，用户无需在服务器执行命令。
