# 第六批：常驻守护与离线运维准备

2026-10-19。本批只完成本机开发、合成故障测试及独立 CI 验证；没有连接 ECS、QQ 或 DeepSeek，没有在服务器安装、启用或启动任何新服务。上一批 ECS 成功单次回复后保持停止，服务器状态库仍为迁移后的权威副本；本机旧状态不能覆盖它。

第七批补充独立 Ubuntu 22.04 的真实系统服务演练，以及主进程异常退出后的持久暂停。具体范围见 [系统服务演练](service-rehearsal.md)。用户 ECS 操作仍搁置。

第八批已在用户 ECS 安装并启用守护，首次启动与受控服务重启后各完成一次真实回复。当前状态见 [第八批云端验收](ecs-continuous-verification-2026-10-19.md)；下文保留最初准备与安装顺序，真实整机重启及长期高峰仍待验收。

## 运行结构

```text
systemd（仅安装、enable 且 guardian/armed 存在后参与开机启动）
  宿主机 Python 标准库守护程序（不安装 pip 依赖）
    只读：MemAvailable、固定网站容器的 Docker health/启动时间/重启次数
    启停：固定完整 ID + qq-pilot 项目/服务标签的机器人容器
      NoneBot QQ 官方 WebSocket → 已验证单群 @ 纯文本 → DeepSeek
      SQLite 去重记录 + 持久暂停 + 脱敏运行心跳
```

Docker 容器继续使用 restart=no；只有宿主机守护程序负责恢复。这样持久暂停不会被另一套重启策略绕过。[Docker 官方文档](https://docs.docker.com/engine/containers/start-containers-automatically/#use-a-process-manager) 明确提醒不要叠加这两种重启控制。

机器人容器维持 256 MiB 内存/含 swap 上限、0.5 CPU、64 PID、非 root、只读根目录、只读凭据文件和无公开端口。守护单独限为 128 MiB、10% 单核 CPU、32 tasks；这些是上限，不是预占或实测占用。本批新增守护后的 ECS 总内存与高峰共存尚未测量，不能沿用第五批 44.9 MiB 的短时数据作为新总占用。

守护需要 root 访问 Docker。代码在每次启停前检查固定容器 ID、项目和服务标签、非 one-off、正式入口、挂载、环境变量与资源边界；不会按名称模糊匹配、批量停止、创建容器、构建镜像、修改网站或 Nginx。Docker 权限本身仍是高权限，配置和代码须由 root 保管。

## 保护和恢复规则

| 情况 | 行为 |
| --- | --- |
| 正常开机 | 等待网站健康，采集两次资源状态后启动；网站初始化最多等待 90 秒 |
| MemAvailable 连续两次低于 256 MiB | 停止机器人并保存宿主机暂停；不自动解除 |
| 网站 Docker health 不健康、启动时间或重启次数改变 | 停止机器人并保存暂停；不操作网站 |
| 机器人 OOM | 保留 OOM 和暂停，不重启或自动扩容 |
| 非零退出且非 OOM | 每次等待约 60 秒，期间继续检查网站/内存；每小时最多两次恢复，次数落盘 |
| 正常退出或外部 docker stop | 保持停止并保存暂停，避免手工停止后被拉起 |
| QQ 断线 | 清除对话上下文，由官方适配器重连；恢复后重新接收新消息，连续断线 180 秒则暂停 |
| 运行心跳不可用 | 启动宽限 90 秒；之后过期、不可读则暂停 |
| QQ 发送结果不确定 | 持久化 uncertain 和独立 pause.json；断线重连、进程重启均不能自动解除；未核查的不确定/在途发送记录不自动过期 |
| 守护主进程异常退出 | systemd 停止后处理保存 guardian_failed 并停止固定机器人；已有保护原因保留 |
| Docker 故障导致停止无法确认 | 保存暂停并报告 stop_failed；systemd 的 ExecStopPost 再尝试范围受限的停止，不声称停止成功 |

检查间隔约 10 秒，实际响应还包含 Docker 命令执行时间；这不能保证网站永远不受资源或宿主机故障影响。监测使用现有 Docker health，不代替网站 HTTP 延时和业务高峰验收。守护本身不写循环日志，只覆盖小型状态文件；容器沿用 2 MiB × 2 日志轮转。

runtime-status.json 只记录连接、接收、忙闲及时间；journal_counts 只返回处理状态计数，不含事件、群、成员哈希或问答。计数对应当前保留记录：已完成状态 30 天，不确定/在途发送须保留至核查，不等同于准确账单或 token 用量。心跳停止后文件仍可能存在，须看 updated_at，不能仅凭文件存在认定在线。

## 本机可用的离线工具

在项目目录使用独立虚拟环境的 Python。下面只演示参数，STATE/BACKUP 必须换成明确的实际目录；本批测试仅使用合成数据。

```text
python -B -m qq_pilot.operations status --state-directory STATE
python -B -m qq_pilot.operations backup --state-directory STATE --destination NEW_BACKUP
python -B -m qq_pilot.operations restore --source BACKUP --state-directory NEW_STATE --acknowledge-history-gap
python -B scripts/run_guardian.py --config GUARD_CONFIG
python -B scripts/run_guardian.py --config GUARD_CONFIG --status
```

- status 只读，不创建目录、不恢复中断状态、不加载凭据、不访问网络。它可以在运行时查询。
- backup 必须先停止机器人，以同一 SQLite 进程锁验证；生成私有目录中的 events.sqlite3 和带 SHA256 的 backup.json。保存全部处理状态，包括 canceled/uncertain/在途状态，不替操作人认定发送结果。备份不包含 QQ/模型凭据、群配置或问答原文；凭据灾备须单独安排。
- backup 拒绝已存在的目标和源状态的子目录。最终目录独占创建，清单最后发布；中断留下的不完整目录不能作为有效备份，不覆盖或自动删除它。
- restore 要求显式确认历史缺口，检查摘要、数据库和目标锁；仅写入没有事件库的新目录。它保留去重记录，并强制写入 restored_snapshot 暂停，不替换现有权威状态。
- 旧快照缺少备份之后的事件，即使数据库完整，也不能直接替代更新的 ECS 状态。恢复后必须先对账，再决定是否切换；测试恢复不能当作已经完成灾备切换。

解除运行时暂停使用 clear-pause --acknowledge-reviewed，仍须停止并核查；有 generating、dispatching 或 uncertain 时拒绝解除，不提供把 uncertain 批量改成 submitted 的捷径。宿主机解除暂停使用 run_guardian.py --clear-halt --acknowledge-reviewed；要求机器人已停、网站健康、资源足够且守护进程锁可用，不清除运行时暂停和恢复次数。这两个操作都不启动机器人。

## 服务器安装顺序（第八批已实装）

第八批已执行以下安装和启用顺序。实际目录为 /opt/qq-group-bot-pilot/source/deploy，unit 的配置参数已渲染到 source/deploy/private/guardian.json；不需要移动原有凭据。

1. 先复核网站基线、Docker 和可用资源；停止旧机器人和守护；对 ECS 上最新状态进行离线备份。保留原有网站和状态卷，禁止 down -v。
2. 传输经 CI 校验的版本镜像及部署文件（第八批使用 batch7），核验 SHA256；仅 docker load，不在 ECS 上构建。用原 qq-pilot 项目与状态卷，显式 QQ_ENABLE_LIVE=1 执行 create --no-build --pull never，先创建为停止状态。
3. 将 deploy/guardian.example.json 复制到服务器私有 guardian.json，填入新机器人容器及现有网站的完整 ID。重建任一容器后 ID 都须重新核对。配置目录仅 root 可遍历；建立 root 所有、700 的 /opt/qq-group-bot-pilot/guardian。先只校验配置及离线镜像状态。
4. 检查 qq-pilot-guard.service 的固定路径，安装到 systemd；核验 unit 后再创建 guardian/armed、enable 并启动。未安装/未 enable/未 armed 时不会参加开机启动。单纯 Compose 仍默认 QQ_ENABLE_LIVE=0。
5. 首次短窗口核对新群问答、实际容器资源、守护进程额外开销、网站健康/延时；再进行长期与高峰观察。第八批仅完成短时共存观察，尚未完成 24 小时观察，也没有创建定时通知。

日常停止应先 systemctl stop qq-pilot-guard，再按需离线备份。停止服务后容器状态卷保留。撤销开机启动需 disable 服务并移除 armed 标记；不卸载 Docker、不改网站服务。Docker daemon 的单独重启可能停止依赖的守护服务，须核查并受控启动守护，不能假定其自动恢复；宿主机正常开机由 enable 的 unit 启动。

systemd 使用 Type=exec、停止后的 ExecStopPost、Restart=no、受限资源与私有运行目录；机制依据 [systemd.service](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html) 和 [systemd.unit](https://www.freedesktop.org/software/systemd/man/latest/systemd.unit.html)。模板只使用 Ubuntu 22.04 已有的常规选项；语法兼容和独立 Linux CI 检查不能替代目标 ECS 实装验证。

## 验收边界

本机测试覆盖恢复后去重、校验和篡改、非覆盖、进程锁、持久暂停、断线重连、心跳失效、资源异常、限次恢复、启动前网站等待、固定容器操作范围和停止失败。Linux CI 另验证实际只读非 root 容器中的状态/备份/恢复及既有资源限制；使用合成配置且运行时断网。

第八批已在 ECS 验证 unit 安装/启用、QQ 就绪、两次真实回复、服务重启恢复和最新去重库保留。真实整机开机、云端强制终止保护、长连网络故障及 24 小时高峰共存仍未验收；独立 CI 的演练不能代替这些目标机结果。
