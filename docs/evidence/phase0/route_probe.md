# P01 Phase 0 路线探测

- AstrBot：`4.28.0`（本机用户级发行包；未启动完整宿主）
- NIKKE 固定 SHA：`55e6eba9563fe15bd1392ce47e8288b73f7b0a6a`；参考工作区原有未提交修改未接管，探针从该 SHA 导出到被忽略的 `_tmp_refs/`。
- Calendar 固定 SHA：`bbdece91019ac67404cad5d600faeaf9be67a8cb`；本卡只检查入口源码，不调用其存储或真实打卡。
- 分发阶段：AstrBot 真实 `PipelineScheduler`、唤醒、插件 handler、命令路由和回复阶段；本地替身边界见 JSON。

## 实测结果

| 输入 | 原始 NIKKE handler | 业务查询 | 回复 | LLM spy | 结果 |
|---|---:|---:|---:|---:|---|
| 私聊 `/妮姬 日程 14 2` | 1 | 1 | 1 | 0 | 正式入口可达，参数为 horizon=14、page=2 |
| 私聊 `/妮姬 帮助` | 1 | 0 | 1 | 0 | 正式入口可达 |
| 私聊 `/尼基日程 14 2`（原始源码） | 0 | 0 | 0 | 1 | 不可达；NIKKE 未处理，输入继续到 LLM |
| 私聊 `/尼基日程 14 2`（B 单次 PoC） | 1 | 1 | 1 | 0 | 单次调用通过 |
| 定向群聊（消息含 @）`尼基日程 14 2`（原始源码） | 0 | 0 | 0 | 1 | 未识别，继续到 LLM |
| 定向群聊（消息含 @）`尼基日程 14 2`（B 单次 PoC） | 1 | 1 | 1 | 0 | 单次调用通过 |
| 同消息 ID 并发两次（B PoC） | 2 | 2 | 2 | 0 | 幂等失败，两次业务、两次回复 |
| 发送结果不明后重复（B PoC） | 2 | 2 | 2 次发送尝试 | 0 | 未知结果未终止重投 |
| 未唤醒群聊 `尼基日程 14 2` | 0 | 0 | 0 | 0 | 未激活 NIKKE handler，PASS |
| 插件禁用的私聊 `/妮姬 日程 14 2` | 0 | 0 | 0 | 1 | 无目标 handler，保持无插件路径 |
| `🦌` 群消息 | 0 | 0 | 0 | 0 | 未进入 NIKKE 日程/帮助业务 |

## 唤醒、过滤与传播

- 唤醒前缀 `/`；私聊不强制前缀；定向群聊使用本地 `@bot` 事件。无插件管理器参与，测试 registry 仅保留固定 NIKKE handler；完整插件加载顺序、Calendar 插件竞争过滤和真实卸载未测。
- 固定源注册：`nikke` (AdapterMessageEvent, priority=0, CommandFilter); `on_nikke_poke` (AdapterMessageEvent, priority=0, EventMessageTypeFilter)。
- 正式日程：唤醒=True，激活 handler=['nikke', 'on_nikke_poke']，发送操作=True，停止=False，LLM=0；ProcessStage 因发送操作跳过 LLM fallback。
- 原始错拼：唤醒=True，发送操作=False，停止=False，LLM=1；B PoC 错拼停止=True，回复=1，LLM=0。
- 路由计数来自 `NikkePlugin.nikke` 与 `NikkeCommandRuntime.nikke`；日程查询另由真实 `CalendarCommandHandler` 计数。全消息 `on_nikke_poke` 在 registry 中注册，但其语音下游由空应用替身替代，未验证真实戳一戳响应。

## A/B/C 判定

- `nikke.calendar`: **C**。A 缺受支持契约；B PoC 的一次路由正确，但同 ID 并发和未知发送结果重投未通过。
- `nikke.help`: **C**。A 同上；B 的单次帮助路由通过，但它与日程共用的入口没有幂等/未知结果保护，因此整体 B 门禁不成立。
- C 下 Arcana 不自动执行 NIKKE 功能。原命令由 NIKKE 保持所有权；错拼暂不宣称有提示能力。

## 探测命令及退出码

- `C:\Users\September\AppData\Local\Programs\Python\Python314\python.exe -X utf8 -m tests.route_probe.host_runner --mode baseline`：退出码 `0`。
- `C:\Users\September\AppData\Local\Programs\Python\Python314\python.exe -X utf8 -m tests.route_probe.host_runner --mode b-poc`：退出码 `0`。
- `git apply --check --unidiff-zero docs\evidence\phase0\nikke-b-poc.patch`：退出码 `0`。

详细输入、预期/实际计数、来源版本、替身范围和 B PoC 差异见本目录下的 `route_probe.json` 与 `nikke-b-poc.patch`。
