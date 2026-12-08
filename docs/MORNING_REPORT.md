# Arcana Router 晨间报告

日期：2026-12-07（America/Chicago）

项目：`E:\Arcana Router`

开发分支：`arcana/luna-run`

## 结论

- **P0：P00–P10 全部 DONE。** P10 Lite 本机交付封存 SHA（`p0_sha`）：`0ba9007d5f2010a00671a595795c2c8b4bc2ce18`。
- **P1/S 卡：S02、S04 DONE；S01、S03、S05 QUARANTINED。** 没有未处理的可推进卡。隔离卡不作为通过项。
- **Lite 本机交付通过；真实宿主验证未测（PENDING_HOST）。** 没有真实平台分发、NapCat 共载、QQ 端到端或线上零 LLM 验证。
- **Linux 2 vCPU / 2 GiB 未验证。** S05 仅完成 Windows 本机 smoke 并保留工具与原始结果；没有据此宣称通过 2H2G 或 ≤30 MiB 常驻增量目标。

## 仓库与提交

| 仓库 | 分支 | SHA / 状态 |
| --- | --- | --- |
| `E:\Arcana Router` | `arcana/luna-run` | 报告提交前 HEAD：`024143ab3f38640f200c4b5bfbe41c2dd996c042`；P0 seal：`0ba9007d5f2010a00671a595795c2c8b4bc2ce18` |
| `E:\Nikke_Plugin`（只读参考） | `codex/nikke-arena-integration` | `55e6eba9563fe15bd1392ce47e8288b73f7b0a6a`；工作区有原先未提交语音改动，已保留未触碰 |
| `E:\Calender_Plugin`（只读参考） | `redesign/ui-v2` | `bbdece91019ac67404cad5d600faeaf9be67a8cb`；工作区干净 |

S05 工具与隔离证据提交：`4dd4061d63e920abac72aaead326d3f944bf7da6`。S05 账本提交：`024143ab3f38640f200c4b5bfbe41c2dd996c042`。报告本身另行提交。P00–P10 与 S01–S05 的逐卡状态、提交指针和路线见 [`TASK_STATE.json`](TASK_STATE.json)；P0 seal 前提及基线见 [`baseline.md`](evidence/baseline.md)。

## P0 状态与验证

P00–P10 均为 DONE。Lite 交付使用干净 Python 3.14.10 venv，不安装 AstrBot、模型或业务包；Windows 仅安装 `requirements.txt` 中固定的 `tzdata==2026.3`。

- P10 命令：`python -m pip install -r requirements.txt`；`python -m unittest discover -s tests -v`。结果：95 项通过，退出码 0。分项 spy 覆盖本地回复、LLM、业务调用、写入、并发重复、异常恢复、原命令、专属消息、未唤醒/PASS 和管理员诊断，详见 [`delivery.md`](evidence/phase0/delivery.md)。
- P01 固定源码探针的 baseline、B PoC 与 `git apply --check` 均退出码 0；但 B PoC 在并发重复和发送结果未知重试下不安全，因此 `nikke.calendar` 与 `nikke.help` 保留 C 路线。固定来源、计数和探针边界见 [`route_probe.md`](evidence/phase0/route_probe.md)。
- P09 冻结金标准：`python -m unittest -v tests.test_gold`，6 项通过。正式命令转交 7/7；日常样本 24 TP、0 FP、0 FN。单字替换/插入子集 24 TP、1 FP、0 FN（precision 96%、recall 100%）；若把短词删除/截断也算正例，宽口径 recall 为 75%。没有把建议当成执行或宣称泛化率，详见 [`report.md`](evidence/quality/report.md)。
- 真实宿主启动尝试只启动了隔离 AstrBot 4.28.0 核心，未加载平台账号，也未执行真实事件分发；完整插件共存、真实并发和 QQ 端到端仍为 **真实宿主验证未测（PENDING_HOST）**。

## P1/S 卡状态

| 卡 | 状态 | 结果或隔离原因 |
| --- | --- | --- |
| S01 打卡只读查询 | QUARANTINED | 固定版 Calendar 插件没有可核验的跨插件只读服务；初始化会迁移/写库，普通查询路径会写昵称。未创建旁路适配器，`tests.test_checkin` 未运行。 |
| S02 模型与离线索引 | DONE | 固定 BGE-small-zh-v1.5 工件与 SHA、tokenizer/ONNX 契约、CPU 对照和离线索引已记录。模型验证测试 5 项通过；完整可选依赖套件 100 项通过，Lite 环境 95 项通过（S02 可选测试组跳过）。模型仍未接入运行路径。 |
| S03 受限语义运行 | QUARANTINED | Windows 没有 Linux `MemAvailable`/cgroup；Docker 不可用，`wsl.exe --status` 退出码 50。`tests.test_semantic` 未运行，语义目录未接入，默认保持 Lite。 |
| S04 语料扩充 | DONE | 增加 10 条短词/近邻拒绝探针，全部 PASS、0 新增误接。`tests.test_expansion tests.test_gold` 9 项通过；`tests.test_seed` 6 项通过；Lite 全套 98 项通过、1 组可选 S02 测试跳过；含模型依赖全套 103 项通过。原有宽口径删除型 recall 仍为 75%。 |
| S05 2H2G 基准工具 | QUARANTINED | 保留 `scripts/benchmark.py`、原始结果和复现说明；Windows 本机 smoke 通过，但目标 cgroup 能力、真实宿主共载与 VPS 未测。隔离记录见 [`BLOCKERS.md`](BLOCKERS.md)，详细数据见 [`bench/README.md`](evidence/bench/README.md)。 |

S02 的 INT8 ONNX 为 23,903,394 bytes，SHA256 `b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5`；FP32 参考为 94,851,877 bytes，SHA256 `69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a`。上游 BAAI 模型卡标注 MIT；Xenova 转换仓没有单独的 license 元数据。4 条中文参考对照的最小余弦相似度 0.963682、最大坐标绝对差 0.043109，达到卡片阈值。实际工件和索引留在用户缓存，不入库。

## 路线、宿主与资源边界

- 路线账本：`nikke.calendar=C`、`nikke.help=C`、`checkin.query=C`。C 表示 Arcana 不自动执行业务；原命令仍由 NIKKE/Calendar 所有者处理。本次没有调用真实业务插件、查询生产数据库或发送真实 QQ 消息。
- **本机 P0：通过。** 95 项干净 Lite 套件通过，P10 seal 固定在 `p0_sha`。
- **真实 AstrBot/平台：未测。** 本地宿主替身验证插件入口与交付计数，不代表插件共存或平台行为；保留 `PENDING_HOST`。
- **2H2G：未测，不是通过。** 本机 Windows 11、Python 3.14.10、24 个逻辑处理器。S05 命令 `python scripts/benchmark.py --mode lite --samples 1000` 最终退出码 0：1000/1000 正例回复，替身 dispatch P50/P95/P99 为 0.1185/0.1304/0.1980 ms；32 条 burst 回复 32/32；故障捕获后恢复 1 条回复；热重载后仅 1 个 handler；替身卸载 0.0484 ms。当前 Python 进程 RSS 暖态前后为 35,098,624/37,707,776 bytes，增量包括解释器、替身和合成状态，不能归因给插件。
- cgroup 2 vCPU / 2 GiB、Linux `MemAvailable`、目标 cgroup 峰值、进程树、AstrBot 同负载基线、AstrBot/NapCat/业务插件共载、网络/图片耗时及真实 VPS 均未测。Windows 本机 P95 仅是替身观察值，不证明目标 P95 ≤5 ms；当前 RSS 也不能与 AstrBot 基线比较，所以 ≤30 MiB 常驻增量仍未验证。完整 1000 条延迟见 [`s05-local-smoke.json`](evidence/bench/s05-local-smoke.json)。

## 后续所需条件

1. S01 需要目标方提供可复核的窄只读查询接口，且初始化与查询不得写现存数据库或昵称；否则继续保持隔离。
2. S03/S05 需要可读取真实 `MemAvailable` 与 cgroup v1/v2 的 Linux 环境，并在实际 2 vCPU / 2 GiB 限额下验证。S05 还需记录 AstrBot 同负载基线、插件共载进程树/cgroup 峰值；真实 VPS 结果单独填写，不能用本机替身代替。
3. 在发布或生产接入前，需单独完成人工批准的真实 AstrBot/NapCat 共载、真实平台事件与 QQ 端到端验证；本轮未进行这些操作。

本报告将所有计划卡的终态与未测边界一并封存；后续复测应保留当前 `p0_sha`，并只在具备相应外部条件后重开对应隔离卡。
