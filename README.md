# Arcana Router

面向 AstrBot 4.27.5 及以上 4.x 版本。默认 Lite 使用本地规则和原创回复。可选离线语义识别补充日常对话，跨插件服务处理指定的 NIKKE 和打卡只读查询。

## 安装与配置

将整个仓库作为 AstrBot 插件目录安装，保留 main.py、metadata.yaml、_conf_schema.json 和 data/personas/arcana/seed.json。插件不安装模型或业务依赖，只使用 AstrBot API 与 Python 标准库。Windows 的 Python 通常没有系统 IANA 时区数据库，`requirements.txt` 因此只在 Windows 安装固定版本的 `tzdata`。

- `enabled` 控制 Arcana，`dialogue_enabled` 控制本地对话。
- `dialogue_scope` 和 `readonly_scope` 接收 `平台|机器人|用户|群`。末段留空仅允许该用户的私聊。只读服务默认关闭。
- `conversation_cooldown_s` 默认为 5 秒，`timezone` 默认为 UTC。管理员可用 `/arcana诊断` 查看运行状态。

插件处理私聊以及宿主标记为提及或唤醒的群聊。其他消息、正式命令、歧义文本和复杂请求都会 PASS。被本地对话规则接管的消息会设置 AstrBot 的 LLM 抑制标记，并且只通过事件结果发送一条回复。

## 诊断

管理员可执行 /arcana诊断 查看固定原因码的聚合计数。该命令不输出原文、用户 ID、会话 ID 或凭据；非管理员请求会被宿主权限过滤器拒绝。

管理员可用 `/arcana试判 <示例>` 查看规则候选。试判不调用业务服务、语义推理或会话状态。

## 只读服务与语义

NIKKE 和 Calendar 的提供方配置 `arcana_readonly` 后，Arcana 可在已配置的灰度范围内使用服务。NIKKE 接受 `/尼基帮助`、`/尼基日程 [7|14|30] [页码]`，Calendar 支持私聊「查询打卡状态」「查询打卡月历」和带 `YYYY-MM` 的本人月历查询。正式 NIKKE 和 `🦌` 命令仍由原插件处理。

使用可选依赖 `requirements-semantic.txt` 和已校验的本地模型工件。用 `python -m scripts.build_semantic_index --output-dir <索引目录>` 构建索引。将 `semantic_mode` 设为 `auto`，同时设置 `semantic_model_dir` 与 `semantic_index_dir`。可用内存不足、缺件、超时或过载时保留 Lite；语义候选只进入日常对话的状态与回复选择。

## 验证边界

`python -m unittest discover -s tests` 可运行本机回归。服务器的模型资源、真实宿主分发以及线上验收范围见 [语义与部署记录](docs/evidence/phase1/s03-deployment.md)。

安装、复验与回滚步骤见 [docs/INSTALL_ROLLBACK.md](docs/INSTALL_ROLLBACK.md)。
