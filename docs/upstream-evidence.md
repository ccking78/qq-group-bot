# 第二批开源复用核查

核查日期：2026-10-19。先前比较了 AstrBot、LangBot、Koishi、NoneBot2；在用户预计仅剩 500～800 MiB 可用内存的条件下，本批优先验证 NoneBot2 + 官方 QQ API 适配器。选择依据是依赖/进程结构及本机实测，服务器容量仍未验证。

## 复用边界

安装 NoneBot2 2.5.0、nonebot-adapter-qq 1.7.3（均 MIT），HTTPX 0.28.1。事件解析、连接生命周期、官方 QQ 认证/协议和发送 API 交给上游。项目新增的是受限群聊规则、去重状态、双格式文本模型桥接；不重写 QQ 协议，不依赖个人账号登录或 OneBot/NapCat。

[NoneBot2 v2.5.0](https://github.com/nonebot/nonebot2/tree/v2.5.0)、[QQ 适配器 v1.7.3](https://github.com/nonebot/adapter-qq/tree/v1.7.3) 和 [驱动/账号/Intent 配置](https://github.com/nonebot/adapter-qq/blob/v1.7.3/README.md)。适配器文档给出了 httpx + websockets 的客户端驱动组合，以及 c2c_group_at_messages 事件订阅。本地验证真实 GroupAtMessageCreateEvent 与 Bot.send 的原群/原消息 ID 行为，不代表真实平台验收。

## 三个 AI 插件候选

此结论仅覆盖已检查候选，不能推断所有开源插件都不合适。

| 候选 | 检查结果 | 本批处理 |
| --- | --- | --- |
| [ayasanko-chat](https://github.com/mgyanik/nonebot-plugin-ayasanko-chat) | 有可选 QQ 支持，但 QQ 处理器依据 mention/昵称判断；未直接按官方群 @ 事件严格限制。还需核对私聊、附件解析、原文日志和重试行为 | 不原样部署；仅学习其适配分层思路 |
| [marshoai](https://github.com/LiteyukiStudio/nonebot-plugin-marshoai) | 仓库已归档；README 提示非 OneBot 适配器及非 GitHub Models 后端缺少充分测试 | 不作为当前 QQ 双接口底座 |
| [nonebot-plugin-deepseek](https://github.com/KomoriDev/nonebot-plugin-deepseek) | [QQ 官方适配器兼容性 issue #59](https://github.com/KomoriDev/nonebot-plugin-deepseek/issues/59) 未提供足够已解决证据 | 不假设可直接兼容 |

因此保留成熟框架和官方适配器，补一层较小的文本桥接。以上是源码核查与工程判断，未将任何候选以真实账号启动。

## 模型协议依据

[Google 官方 OpenAI 兼容接口](https://ai.google.dev/gemini-api/docs/openai) 支持 chat/completions、Bearer 认证与消息角色。项目按其文本子集构造请求。

[Google 官方 generateContent](https://ai.google.dev/api/generate-content) 规定原生模型方法与 contents/systemInstruction/generationConfig 等字段。项目仅消费完成的文本候选，忽略 thought 文本并拒绝函数调用等非文本输出。

两者均已用虚构传输验证格式和异常处理。用户实际反代是否兼容、模型 ID、额度和响应完成原因仍以真实联调结果为准。
