# P10 Lite 交付边界证据

- 开卡回退 SHA：`7c89deefd9289dbca50c7ed43b0136523de4ffab`
- 分支：`arcana/luna-run`
- 验证环境：Python 3.14.10 的干净 venv；无 AstrBot、模型或业务包，Windows 仅安装 `requirements.txt` 锁定的 `tzdata==2026.3`。
- 完整命令：`python -m pip install -r requirements.txt`；`python -m unittest discover -s tests -v`。
- 结果：`Ran 95 tests in 0.820s`、`OK`，退出码 `0`。

## 计数口径

`LLM fallback` 是宿主替身在事件未被本地接管时模拟的默认模型阶段；它不是模型安装或真实模型请求。`插件内 LLM`、业务调用、写入分别由插件上下文 spy 计数，回复由宿主实际收集的事件结果计数。四类计数分别保留，不把宿主回退算作 Lite 插件主动请求。

## 交付矩阵

| 场景 | 宿主 LLM fallback | 插件内 LLM | 业务 | 写入 | 回复 | 结果 |
|---|---:|---:|---:|---:|---:|---|
| 私聊“早安” | 0 | 0 | 0 | 0 | 1 | 本地回复抑制默认 LLM |
| 同消息 ID 并发两次“早安” | 1 | 0 | 0 | 0 | 1 | 状态锁只交付一条本地回复；重复事件在替身模型中继续进入默认 LLM fallback |
| handler 抛异常 | 0 | 0 | 0 | 0 | 0 | 异常传播；随后正常事件仍可回复一次 |
| 原命令 `/妮姬 日程 14 2`、`/妮姬 帮助` | 0 | 0 | 0 | 0 | 0 | 原命令 PASS 给既有所有者 |
| `🦌` 专属消息、未唤醒群聊 | 0 | 0 | 0 | 0 | 0 | 路由记录 `EVENT_NOT_ELIGIBLE`，无路由器回复 |
| 定向“早安，帮我查活动” | 1 | 0 | 0 | 0 | 0 | 未接管后由宿主替身模拟默认 LLM fallback；诊断将非白名单原因归并为 `OTHER` |
| 管理员 `/arcana诊断` | 0 | 0 | 0 | 0 | 1 | 命令 handler 单独交付一条聚合诊断回复 |

并发重复的单条回复门禁通过，但最小宿主替身观察到重复的定向事件会落入默认模型回退。该结果不等同真实 AstrBot 并发或平台分发实测；线上零 LLM 仍未验证。

## 依赖和复验

`requirements.txt` 只在 Windows 固定安装 `tzdata==2026.3`；入口 import AST 未发现 OpenAI、Torch、Transformers、Sentence Transformers 或 ONNX Runtime。首次不装 tzdata 的干净 Windows venv 运行完整套件时，13 个入口用例因缺少 IANA 数据失败；补入明确的非模型时区依赖后，第二次发现一条测试误期待诊断白名单外的 `NO_MATCH`。诊断按原设计归并为 `OTHER`，调整断言后完整回归 95/95 通过。这个必要的 P10 支持性变更同步更新了 `requirements.txt` 与安装说明，没有加入模型依赖。`tests/test_delivery.py` 覆盖分项 spy、本地回复、并发重复、异常恢复、原命令、`🦌`、未唤醒群聊、PASS 和管理员诊断。

## 验证边界

真实宿主验证未测（PENDING_HOST）。P08 已启动隔离 AstrBot 核心，但没有加载真实平台账号，也没有执行真实平台分发。本证据使用本地替身，不代表真实插件共存、QQ 端到端、线上零 LLM 或发布验证；这些仍保留未测。
