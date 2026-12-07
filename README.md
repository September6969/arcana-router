# Arcana Router Lite

面向 AstrBot 4.28 的轻量插件。当前版本只使用本地精确短语、有限正则和原创回复包；不加载语义模型，不请求 LLM，不写入业务插件。

## 安装与配置

将整个仓库作为 AstrBot 插件目录安装，保留 main.py、metadata.yaml、_conf_schema.json 和 data/personas/arcana/seed.json。插件不安装模型或业务依赖，只使用 AstrBot API 与 Python 标准库。Windows 的 Python 通常没有系统 IANA 时区数据库，`requirements.txt` 因此只在 Windows 安装固定版本的 `tzdata`。

- enabled：默认开启本地对话路由。
- diagnostics_enabled：默认允许管理员查看聚合计数。
- conversation_cooldown_s：群会话回复间隔，默认 5 秒。
- timezone：时间窗时区，默认 UTC。

插件处理私聊以及宿主标记为提及或唤醒的群聊。其他消息、正式命令、歧义文本和复杂请求都会 PASS。被本地对话规则接管的消息会设置 AstrBot 的 LLM 抑制标记，并且只通过事件结果发送一条回复。

## 诊断

管理员可执行 /arcana诊断 查看固定原因码的聚合计数。该命令不输出原文、用户 ID、会话 ID 或凭据；非管理员请求会被宿主权限过滤器拒绝。

NIKKE 日程与帮助维持 C 路线，不调用 NIKKE 业务 handler。拼写提示只在对应离线 dry-run 工具中出现。

## 验证边界

python -m unittest -v tests.test_lite_host 使用最小注入宿主验证插件入口、配置、装载、路由、发送与卸载重载。真实 AstrBot 核心启动已在独立临时根目录观察；真实平台事件分发与 QQ 共存尚未验证，见 docs/evidence/host.md。

安装、复验与回滚步骤见 [docs/INSTALL_ROLLBACK.md](docs/INSTALL_ROLLBACK.md)。
