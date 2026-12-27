# 第八批：ECS 常驻实装与重启验收

2026-10-19。用户恢复云端推进后，使用仍在授权有效期内的临时 SSH 和已核验主机指纹完成部署。没有要求用户提供密钥或密码；沿用服务器现有凭据、已验证的单个 QQ 群及最新状态卷。

## 完成

- 先核对原网站健康、启动时间和重启次数；上线前宿主机 MemAvailable 约 1074 MiB。
- 核验已通过第七批 CI 的镜像与公开源代码归档，载入镜像；没有在 ECS 上构建或升级依赖。
- 机器人停止时备份最新去重状态，并核验、备份原有 40 个公开文件；私有配置与凭据未覆盖。
- 更新公开文件后，以新镜像创建为停止状态；在断网工具容器中校验凭据文件、单群、模型配置、状态目录和无在途/不确定状态。
- 安装并 enable qq-pilot-guard.service、配置固定新容器 ID 和原网站 ID，创建 armed 并启动。正式容器限制仍为 256 MiB / 0.5 CPU / 64 PID，非 root、只读根目录、无公开端口、Docker restart=no。
- 初次约 39 秒内连接 QQ 并进入接收状态；群内真实问答成功，用户确认收到。
- 仅重启机器人守护服务，约 50 秒恢复 QQ 连接；去重计数在重启前后完全相同。再次真实问答成功，用户再次确认收到。
- 原网站容器 ID、启动时间和重启次数不变，健康检查持续正常。没有重启 Docker、Nginx、网站或整台 ECS。

运行代码为 251b8ac873526627e96614bc0f218a076e1449b9，使用 [第七批 CI](https://github.com/ccking78/qq-group-bot/actions/runs/39255810595) 验证的 batch7 镜像。Windows/Linux 各 216 项离线测试和独立 Ubuntu 22.04 的九项系统服务演练仍为该代码的验证依据；本批仅更新部署文档，不改变运行代码。

## 权威状态和回退

上线前备份有历史 failed=1、submitted=2，且无 generating/dispatching/uncertain。受控重启前后保持 failed=1、submitted=3；第二次回复后 submitted 至少为 4。旧 failed 属于历史记录，本批两个验证问题均由用户确认收到。

运行卷继续保存最新状态。上线前备份少了上线后的新事件，不能把它直接覆盖回当前卷；回退须先停止守护并核查最新状态，不能用本机迁移前快照双开。没有清理去重库或重放旧消息，也没有复制凭据到新的公网目的地。

## 实际布局

- 公开源码：/opt/qq-group-bot-pilot/source。
- Compose：source/deploy/compose.yaml。
- 私有配置：source/deploy/private；原 credentials.json、settings.json 保留 600、UID/GID 10001，外层私有目录受 root 保护。
- guardian.json 位于 source/deploy/private，unit 的参数按该实际路径渲染；守护元数据在独立 guardian/。
- 上线前回执与备份：backups/before-batch8-20261019；运行验证回执在 receipts/batch8-*.json。

停止和恢复参考 [当前应用配置](current-app-setup.md) 与 [常驻运维](continuous-operation.md)。服务已 enable 且 armed，尚未重启宿主机验证真实开机恢复。

## 镜像标识核对

本次完整镜像归档 SHA256 为 a80b8dfc5fa7dbf3fa0d27b8447ffd9b77818f119f481c631389c58e030354b7。归档中的配置摘要为 ac577bd6b103d76b9f1eef1d54dda7ca19a36a6217f931744cb10b21612aae31；OCI index 指向的清单摘要为 f944fc4c6cadd954eb5e491e041f44c863538163521c415eb3de022b487f49a7。

ECS 上 Docker 29.9 返回的 image ID 与本次 OCI 清单摘要一致。已核对它和同一归档的配置、Linux/amd64、文件系统层、正式命令及用户一致后才继续。早期本机交付清单的 image_id 字段来自配置摘要，不能直接当作本次 ECS inspect ID。新交付清单分别记录两种摘要；[Docker containerd 存储说明](https://docs.docker.com/engine/storage/containerd/) 提供后端背景。

## 短时共存采样

正式服务重启后的 183.17 秒内，每约 10 秒采样，共 19 个样本：机器人容器采样最高 46.7 MiB，宿主机守护服务（含短时子进程）采样最高 18.56 MiB，宿主机 MemAvailable 最低约 990.65 MiB。测试网站在全部样本中健康，重启次数为 0；没有 OOM 或不确定发送。

这些数值是采样峰值，不是内核历史最大值，也不是长期容量承诺。观测工具自身也消耗少量资源。最终核对时守护和 QQ 均在线、未暂停，状态库为历史 failed=1、submitted=5、其他状态为 0；其中两条验证回复由用户明确确认，提交总数包含其他正常群内请求，不把总数等同于人工验证次数。

## 验收边界

本批完成实际安装、服务重启恢复和两次真实回复，保留服务常驻。另有短时共存采样回执；它不是长期或业务高峰容量承诺。真实整机重启、云端网络故障、守护强制终止和 24 小时高峰共存仍未在目标机验收。

现有 SSH 服务器授权按原到期时刻自动失效，本批没有延长或新建长期访问授权；机器人进程由 systemd 独立运行，不依赖该临时 SSH 会话。本批没有创建后台通知或自动复查任务。
