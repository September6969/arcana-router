# Arcana Router

面向 AstrBot 4.27.5 及以上 4.x 版本。以本地中文小模型（`bge-small-zh-v1.5` INT8 ONNX）与本地规则为核心路径，统一覆盖阿尔卡娜日常对话与已声明的 NIKKE 只读查询；资源不足或缺件时自动安全回退 Lite。

## 安装与配置

将整个仓库作为 AstrBot 插件目录安装，保留 `main.py`、`metadata.yaml`、`_conf_schema.json` 和 `data/personas/arcana/seed.json`。插件不强制安装模型或业务依赖，只使用 AstrBot API 与 Python 标准库；开启离线语义时安装 `requirements-semantic.txt`。

- `enabled` 控制 Arcana，`dialogue_enabled` 控制本地对话。
- `dialogue_scope` 和 `readonly_scope` 支持 `*`（全量）、`平台|机器人|用户|群`（定向灰度，末段留空仅私聊）；对话范围留空沿用默认作用范围，由 `dialogue_enabled` 关闭；只读范围留空关闭查询。
- `conversation_cooldown_s` 默认为 5 秒，`timezone` 默认为 UTC。

插件处理私聊以及宿主标记为提及或唤醒的群聊。其他消息、原精确命令、歧义文本、否定/复杂句和 R2/R3 写入操作都会 PASS。

## 诊断与管理（仅管理员）

- `/arcana诊断`：查看固定原因码的聚合计数，不输出原文、用户 ID 或凭据。
- `/arcana试判 <示例>`：无副作用干跑，同时输出规则候选与小模型语义意图及分数。
- `/arcana状态`：查看语义模型状态、可用内存、生效范围与已连接的 NIKKE 只读能力。
- `/arcana帮助`：列出当前可用只读指令与管理指令说明。

## 只读服务与语义

NIKKE 提供方配置 `arcana_readonly` 后，Arcana 可在 `readonly_scope` 范围内通过容错指令（`/尼基...`）或自然语言小模型路由调用 16 项只读能力：活动日程、卡池日程、帮助、公告、攻略、联盟突袭、单人突袭、可用兑换码、愿望单、本命榜、新闻/大厅/工作台、练度查询、同步器、我的/账号、签到状态、养成历史。原精确 `/妮姬`、`#妮姬` 命令及打卡月历（`🦌`）仍由原插件独立处理。

使用可选依赖 `requirements-semantic.txt` 和已校验的本地模型工件。用 `python -m scripts.build_semantic_index --output-dir <索引目录>` 构建共享索引。将 `semantic_mode` 设为 `auto`，同时设置 `semantic_model_dir` 与 `semantic_index_dir`。可用内存不足、缺件、超时或过载时自动回退 Lite。

## 验证与定稿文档

- `python -m unittest discover -s tests` 运行本机回归。
- 最终定稿范围见 [docs/v2/FINAL_SCOPE.md](docs/v2/FINAL_SCOPE.md)，安装与回滚步骤见 [docs/INSTALL_ROLLBACK.md](docs/INSTALL_ROLLBACK.md)。
