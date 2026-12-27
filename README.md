<p align="center">
  <img src="docs/overview/cover.svg" width="100%" alt="QQ Group Bot：基于 NoneBot2 与 QQ 官方 API 的受控纯文本 @ 问答机器人">
</p>

<p align="center">
  <strong>QQ Group Bot · 官方 QQ 群聊受控问答机器人</strong><br>
  基于 <strong>NoneBot2 2.5</strong> 与 <strong>QQ 官方 API 适配器</strong>，围绕单群白名单、<strong>Cockpit 优先 + DeepSeek 自动容灾</strong>与发送不确定持久暂停打造的工程级常驻服务。
</p>

<p align="center">
  <a href="#怎么保证既稳又不出事故">安全与容灾设计</a> &ensp;·&ensp;
  <a href="#请求怎么流转">路由图解</a> &ensp;·&ensp;
  <a href="#快速开始与测试">快速开始</a> &ensp;·&ensp;
  <a href="docs/continuous-operation.md">常驻运维手册</a> &ensp;·&ensp;
  <a href="README.en.md">English</a>
</p>

---

## 怎么保证机器人既能长期跑，又绝不失控刷屏？

生产环境里把机器人放进群聊，最怕的不是“答不好”，而是**失控重发、刷爆额度、或者把同机已有网站拖垮**。这个项目把每一条风险都做成了代码级护栏：

| 风险点 | 本项目的硬约束 | 对应工程实现与验证 |
| :--- | :--- | :--- |
| **误响应与越权** | 仅响应白名单群的官方 `GroupAtMessageCreateEvent` 纯文本 `@` 提问 | 拒收私聊、普通群聊、附件与引用；一次性口令绑定 `group_openid` |
| **主模型掉线或超时** | 主路 Cockpit（Tailscale 私网 HTTPS）优先，可回退故障时自动切 DeepSeek 兜底一次并冷却 60 秒 | 已在 ECS 真实断网 90 秒演练中验证主→备→恢复全流程 |
| **网络超时导致重复发消息** | QQ 业务层每条消息仅提交一次；发送结果未知时持久化 `uncertain` 并**持久暂停** | 即使容器被强杀重启也不会自动重放，等待人工核查后解除 |
| **聊天隐私与内存泄漏** | SQLite 只保存标识与问题哈希、不存问答原文；上下文仅驻内存（按应用/群/成员隔离 3 轮、15 分钟清理） | 已完成记录保留 30 天、最多 50,000 条；满时拒绝新请求 |
| **拖垮同机业务网站** | 容器硬限制 256 MiB 内存，配合 `systemd` guardian 守护检测宿主网站健康状态 | 9 项独立 Ubuntu 22.04 SIGKILL / 容器 / 卷备份恢复演练通过 |

## 请求怎么流转？

<p align="center">
  <img src="docs/overview/flow.svg" width="100%" alt="QQ Group Bot 生命周期：白名单限频守门、Cockpit 优先与 DeepSeek 冷却回退、原群提交以及未知状态持久暂停">
</p>

- **双协议模型支持**：当前已真实验证 Cockpit（OpenAI 兼容）与官方 DeepSeek（`deepseek-flash`，关闭思考），同时保留 `openai` 与 `gemini` 原生协议接口以便后续接入。
- **验证覆盖**：Windows 离线测试 **251 项通过**，Linux CI 镜像构建与 9 项真实 Docker / systemd 合成演练通过，并在真实 ECS 环境完成第九批主备切换验收。

## 快速开始与测试

需要 Python 3.12+（生产部署推荐使用 Docker Compose + `systemd` 守护）：

```bash
# 1. 安装依赖（或使用 requirements.lock）
pip install -r requirements.lock

# 2. 复制配置模板并按本机/云端环境填入非入仓配置
cp config.deepseek.example.json config.json

# 3. 运行离线回归测试套件
pytest
```

真实密钥通过 `scripts/store_qq_secret.py`、`scripts/store_proxy_secret.py` 或受限私有目录管理，**切勿将密钥写入仓库或命令行历史**。

> [!NOTE]
> **范围边界**：本项目独立于 `wechat-assistant` 仓库，不共享聊天内容或执行权限。当前已完成单群常驻、主备切换与容器守护验收；真实整机重启与长期高并发高峰共存仍属后续观测项。

<details>
<summary><strong>展开查看：模型协议对照、核心目录与全部验收文档索引</strong></summary>

### 支持的模型接口协议

| `protocol` | `base_url` 示例 | 请求方式与认证 |
| :--- | :--- | :--- |
| `openai` | `https://api.deepseek.com` | `POST /chat/completions`，`Authorization: Bearer` |
| `openai` | `https://your-proxy.example/v1` | `POST /chat/completions`，`Authorization: Bearer` |
| `gemini` | `https://your-proxy.example/v1beta` | `POST /models/{model}:generateContent`，`x-goog-api-key` |

### 核心目录

- `qq_pilot/`：核心包（`routing.py` 主备路由、`group.py` 群事件守门、`state.py` SQLite 状态机、`guardian.py` 常驻守护、`credentials.py` 凭据管理、`enroll.py` 口令绑定）
- `deploy/`：Docker 镜像、离线测试镜像、`compose.yaml` / `compose.cockpit.yaml` 与 `qq-pilot-guard.service`
- `scripts/`：密钥写入、ECS 只读探针与容器自检脚本
- `docs/`：从联调到第九批云端容灾的完整验收记录

### 关键文档直达

- [当前应用配置与凭据维护](docs/current-app-setup.md)
- [常驻与运维手册](docs/continuous-operation.md)
- [第九批：Cockpit 优先与 DeepSeek 回退云端验收](docs/cockpit-deployment-2026-10-19.md)
- [第八批：ECS 常驻实装与重启验收](docs/ecs-continuous-verification-2026-10-19.md)
- [第七批：Ubuntu 22.04 守护与恢复演练](docs/batch7-verification-2026-10-19.md)

</details>

---

[应用配置](docs/current-app-setup.md) · [运维手册](docs/continuous-operation.md) · [第九批容灾验收](docs/cockpit-deployment-2026-10-19.md) · [English](README.en.md)
