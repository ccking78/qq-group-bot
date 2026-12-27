# 第六批本机与 CI 验收：2026-10-19

本机阶段完成。按用户要求，本批没有连接 ECS、QQ 或 DeepSeek，没有安装/启用 systemd 服务、没有切换服务器容器、没有启动长期观察。第五批 ECS 单次回复成功仍是旧版本的历史验证，不能作为本批新代码的云端验收。

## 已完成

- 固定完整容器 ID 的宿主机守护、开机启动 unit 模板；保留机器人 256 MiB 上限，守护另设 128 MiB 上限。网站/低内存/OOM/发送不确定触发持久暂停，异常退出最多每小时恢复两次；不构建镜像或修改网站。
- runtime 心跳、只输出状态计数的查询、进程锁约束的离线备份、新目录恢复与强制暂停。备份带 SHA256，不包含凭据或问答原文，不覆盖现有权威库。
- 未确认发送记录不再被 30 天清理绕过；普通 submitted/failed/canceled 仍按 30 天清理。uncertain 不自动重放或批量改为已发送。
- [运行手册](continuous-operation.md) 明确故障行为、独立暂停层、恢复历史缺口及待执行的服务器步骤。

## 验证

| 项目 | 结果 |
| --- | --- |
| Windows Python 3.12，合成数据，离线 pytest | 201 passed in 5.59s |
| Linux 容器，运行时断网，合成配置 | 201 passed in 2.06s |
| systemd unit 静态校验 | 成功；未安装或启动 unit |
| 实际运行镜像中的非 root/只读根目录状态、备份、恢复 | 成功；恢复后保持 restored_snapshot 暂停 |
| Compose 资源、无公开端口、默认离线门、restart=no | 成功 |
| 本机 CLI 冒烟 | 7 项成功，守护默认不查询 Docker，标准库导入不加载 nonebot/httpx |

[最终 CI](https://github.com/ccking78/qq-group-bot/actions/runs/39233575505) 对应源代码提交 066419415b2c1306e8894b565755fa9f773e8d6a；后续文档提交不改变该镜像代码。PR 工作流的 github.sha 是合并引用，因此归档名中的 eb1246556cfc47ea15b1fcf98d7099745c33b3a2 与分支 head 不同；已通过 run 的 head_sha 关联核对。

运行镜像 qq-group-bot-pilot:batch6 已下载到本机，归档 API digest 和镜像 SHA256 均核对通过：

- GitHub 归档 ID：12176968151；ZIP SHA256：4445ec84d6db5d009ea2ea9a00c2c36a8e81cc071a8aca5ec6b43889a43ed180。
- 镜像 tar.gz：61,937,289 字节；SHA256：54d19735712f2a9cc97e89ff15dd64aafec76c5704c14120707ae849a11f483d。
- 同提交源码 git archive 的 tar SHA256：0b44e0413b6eea372159fe334544b99d4aa3835d62ea7c4d12ec8e10f93d6088。

本机保存路径及验证清单在用户交付目录的第六批报告中。镜像不含真实凭据或状态；没有复制旧本机去重库作为新部署数据。

## 搁置的云端验收

云端安装/启用、实际自启与停止恢复、守护自身资源、QQ 长连、高峰和 24 小时共存验收均未执行。后续切换须保留 ECS 的最新去重库；先短窗口验证，再开启长期运行。当前没有把守护模板安装到服务器，也没有创建后台监控或通知任务。
