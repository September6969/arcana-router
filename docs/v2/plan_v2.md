# Arcana Router v2 实施计划

本文是唯一的技术规范、任务队列和验收标准。下文命令是夜间要实现并运行的验收入口，目前仓库只有规划文档。P0 交付默认无模型的可安装插件；P1 的改动不得破坏可检出的 P0 存档。

## 仓库、产物与证据

所有相对路径以 Arcana 仓库根为准。入口采用固定版本 AstrBot 的实际插件布局，插件标识为 `astrbot_plugin_arcana`。不要求为目录预建空壳。

| 位置 | 职责 |
|---|---|
| main.py、metadata.yaml、_conf_schema.json、requirements.txt、README.md | 注册、配置、启停、Lite 依赖、安装与本地复验 |
| core/、command/、dialogue/ | 纯决策、能力描述与原文参数、语料选择及有界状态 |
| data/personas/arcana/、data/commands/、adapters/ | 版本化角色包、已核验能力、窄适配契约 |
| requirements-semantic.txt、semantic/、scripts/ | 可选环境、离线模型与索引准备、测量工具 |
| tests/、tests/gold/、patches/ | 可重复测试、独立标注集、面向参考 SHA 的最小 diff |
| docs/evidence/、docs/adr/route.md | 带版本、路径行号、命令、退出码、计数及替身边界的证据；按能力的路线决定 |
| docs/TASK_STATE.json、docs/BLOCKERS.md、docs/MORNING_REPORT.md | 恢复入口、隔离原因、终态报告；实际运行时生成 |

参考仓 `E:/Nikke_Plugin`、`E:/Calender_Plugin` 只读。用 `git show <SHA>:<路径>` 读取已提交源码。需要跑目标测试或试补丁时，仅将固定 SHA 的源码导出至项目内 `_tmp_refs/<仓库名>/`，记录来源 SHA，忽略整个临时目录。缺源时可只读获取 AstrBotDevs/AstrBot、September6969/astrbot_plugin_nikke、September6969/astrbot_plugin_checkin_calendar 的可复现版本。已知本机路径见评审。测试加载固定提交或对应的发行包并记录对应关系。不得读取生产凭据或搬入业务数据。仅使用测试身份、本地平台事件、封闭下游及临时存储。

## Phase 0 自动决策树

逐能力、逐事件形态记录可达性，最先验证日程，再验帮助。记录版本/SHA、唤醒配置、私聊/定向群聊、插件加载顺序、过滤/优先级、停止传播与 LLM 发起点；沿 NIKKE 正式入口检查原消息尾参恢复、账号/权限、隐私、功能开关及回复消费位置。源码存在仅作候选证据。

1. **if A**：固定源码有受支持的跨插件发现/注册及卸载契约，目标方可提供版本化窄入口；运行最小 PoC 经真实 AstrBot 分发器分别注入正式、错拼和负例，证明下述矩阵通过，选择 A。只在公开边界内复用目标服务。
2. **else if B**：记录 A 缺哪一项。目标方可用其受支持的自有薄入口识别错拼并与正式入口共用参数解析后的业务服务；一次匹配、单一所有者，Arcana 不在另一入口执行。对干净目标副本应用最小改动并重跑同一矩阵，全部通过才选 B。目标插件在未安装 Arcana 时仍可独立运行，纠错按开关关闭。
3. **else C**：记录 A/B 的失败或不可测条件，附实际探测命令、结果和最小 PoC 工件（缺依赖记录未运行步骤）。真实分发下可证明安全接管时仅给正式命令建议；其他输入 PASS。错拼不可达就不宣称有提示。关闭所有未证明的执行能力，仍交付独立 Lite、明确可达的日常应答和 dry-run。

**PoC 判据**　使用目标原业务入口计数，允许替换网络、时钟、平台发送端和 LLM 传输；绕过分发器或以假业务替换真实权限/解析入口的用例只算单测。分别运行原命令、错拼：A/B 各进同一受保护业务入口一次，身份/会话和原文参数一致、回复一次、LLM 请求零次。未经授权或功能关闭时业务副作用零次。未唤醒与 PASS 和无插件基线比较；正向控制能实际观测到原 handler 及 LLM 探针。验证并发重复、禁用/卸载和发送结果不明。每个能力保留输入、预期/实际计数、固定 SHA、行号与复验命令。C 分开记录独立逻辑验证与真实框架验证。ADR 一经写入立即解锁相应实现分支；不等待人工签字。

## 跨卡共用的代码骨架

P02 在 `core/contracts.py` 定义下列类型。P03、P07、P08 直接导入。参数 span 是原文的 Python 字符下标，区间左闭右开；`event` 保留原宿主事件对象，勿序列化。

```python
from dataclasses import dataclass
from typing import Literal

@dataclass(frozen=True)
class RouteDecision:
    kind: Literal["PASS", "COMMAND", "DIALOGUE", "CLARIFY", "SUPPRESS", "REJECT"]
    intent_id: str | None
    method: str
    reason_code: str
    arg_spans: tuple[tuple[int, int], ...] = ()
    margin: float | None = None
    config_version: int = 1

@dataclass(frozen=True)
class CommandSpec:
    protocol_version: int
    intent_id: str
    owner: str
    canonical_command: str
    aliases: tuple[str, ...]
    parameters: tuple[str, ...]
    risk: Literal["R0", "R1", "R2", "R3"]
    allow_fuzzy: bool
    allow_semantic: bool

@dataclass(frozen=True)
class CommandRequest:
    protocol_version: int
    request_id: str
    intent_id: str
    args: tuple[str, ...]
    event: object

@dataclass(frozen=True)
class DispatchOutcome:
    status: Literal["OK", "DENIED", "UNAVAILABLE", "FAILED_BEFORE_EXEC", "UNKNOWN"]
    reply_owner: Literal["TARGET", "NONE"]
    reason_code: str
```

P04 的 schema、P05 的种子文件和 P06 的选择器使用同一 JSON 结构。下例是有效的小夹具。种子数量只在 P05 验收。`exact` 与 `patterns` 用于整句匹配；`time_windows` 为空表示全天。

```json
{
  "schema_version": 1,
  "persona_id": "arcana",
  "intents": [{
    "intent_id": "greeting.morning",
    "exact": ["早安"],
    "patterns": ["^早上好呀?$"],
    "positive": ["早上好呀"],
    "negative": ["早安，帮我查活动"],
    "scenes": ["private", "directed_group"],
    "time_windows": [],
    "cooldown_s": 30,
    "replies": [{
      "reply_id": "morning.01",
      "text": "早安。您今天起得真早。",
      "weight": 1,
      "source": "原创"
    }]
  }]
}
```

## Lite 运行契约

- 先检查事件所有权、唤醒和定向范围。精确原命令（含已注册别名、实际前缀）、其他插件命令、纯 @、戳一戳、🦌、抽卡、塔罗、转发等保持原流程。普通群聊 PASS。私聊/明确指令/定向呼唤才进入适用匹配器。引号内命令、否定、多意图、复杂请求先排除。
- 保留原组件、raw 文本和原文坐标。只对候选命令片段做 NFKC、大小写和空白归一化，用已知前缀和功能词拆连写。匹配顺序为显式别名、有限全拼、受限编辑距离；短词需要独立前缀证据，多音不确定或候选跨意图分差不足只建议。阈值用独立于金标准的开发集定标。签名从原文 span 切片，保留引号、前导零、空白、顺序，非法或多解参数不执行。
- 按目标声明装载 CommandSpec，未知、冲突或版本失配即禁用。本地策略只能收紧。PASS 无发送、拦截或改写。业务与回包归目标插件。
- **R0** 公开只读，可在门禁全通过时执行。**R1** 私人/绑定只读，另需定向、参数唯一，并由原插件当次复核权限、绑定、可见性和开关。**R2** 写入/消耗，**R3** 管理/删除/解绑，推断、确认和语义均无执行入口。原正式命令交还原所有者。首夜歧义只列正式指令，不保存待执行请求，不捕获群内数字。
- 以平台、机器人、会话、消息 ID 为键，在任何 await 执行前原子占位；有界 TTL 涵盖实测平台重投窗口。进行中的记录不得淘汰；无可靠键、窗口不可证明或容量满时关闭对应自动执行。结果不明保留标记并终止，不重试、不补答。重启丢失状态时对无法证明为新事件的重投只建议/PASS。发送、执行、冷却抑制和 PASS 各有明确所有者。
- 按上方 JSON 骨架读写角色包。校验唯一 ID、引用、正权重、有效模式、可达回复、重复与近重复、每意图反例。首批 10–15 意图、80–120 条精选回复；原创标原创，称呼「您」，短句、有区分度。逐意图审读。按平台/机器人/会话/用户隔离，容量与 TTL 有上限；时区可配置。过滤条件后按权重选，避开最近 3 条，候选不足优先最久未用。用户及会话冷却仅消费已确认的简单互动，零 LLM；复杂消息 PASS。
- 默认 Lite，可离线运行且不导入语义栈。正式管理入口按框架权限提供状态及 dry-run，不允许模糊管理；dry-run 不发送业务结果、不执行业务、不改对话或幂等状态。只记录聚合、原因码及延迟；默认不存全文、UID、私聊、凭据。无需写框架历史数据库。

## 资源、质量与发布口径

P0 测干净 Lite 环境安装/加载、无模型无网络处理、启动/暖态规则开销；本机数据带环境标签。发布目标为 Linux 2 vCPU / 2 GiB：相同负载 AstrBot 基线的 Lite 常驻增量 ≤30 MiB、暖态规则 P95 ≤5 ms。记录冷启动、样本数、CPU、RSS/可用时 USS、进程树与 cgroup 峰值。微基准、限额实验、AstrBot/NapCat/插件共载分栏；缺目标环境标未测，不阻塞本地 Lite 存档，阻止宣称 2H2G 发布通过。已实测超预算保留失败，不能改阈值放绿。

金标准按意图/模板族与开发集隔离，先冻结样本及期望再调参，不以全拒绝通过。原命令回归及覆盖格式变体 100%；单字纠正 ≥95%，自然语言只读、日常各自自动接受 precision ≥95%，必须有正向接受样本，分别列 TP/FP/FN、recall、coverage、歧义数和反例错误。把识别正确、建议、真实执行分开计；C 禁用项列适用性及零执行，不能把建议算实调。零误执行、零重复、零未唤醒误触和本地已接管零 LLM 以冻结测试集实计。缺席的必测路径、零收集、无理由 skip/xfail 均不可充当通过。

P1 模型固定 bge-small-zh-v1.5 的可信 INT8 ONNX 版本、来源/许可、实际文件大小与 SHA256，验证量化算子/权重、tokenizer、输入输出、pooling、归一化、中文参考输出容差。分离离线准备与运行依赖；禁止运行时下载或引入 PyTorch/Transformers、Redis、独立常驻服务。离线索引绑定模型、语料哈希、维度及示例 ID。指令/对话共享编码器，每消息最多编码一次，按不同 intent 校准 top1 和分差。模型、依赖、网络或测量缺失均保持 Lite。可选 balanced/auto 也必须过资源守卫。
 
单线程推理、单实际任务、队列上限 4、超 64 token 拒绝、总等待 300 ms、候选缓存 1024（版本失效、不存私密参数）。主循环非阻塞；超时后实际任务结束才还槽，迟到结果无副作用。关停停止接单，清队列并验证实际工作结束；重载不得双模型并存。取 MemAvailable 与 cgroup v1/v2 有效剩余较小值，未知则 Lite；加载至少 500 MiB，低于 250 MiB 停接，回升超过 500 MiB 持续冷却 60 s 才恢复。停接不算释放内存。语义增量常驻 ≤200 MiB、峰值 ≤300 MiB、暖态 P95 ≤150 ms；未获限额测量证据不启用。基准覆盖至少 1000 条暖态短消息、冷启动、突发、故障、热重载及关停，业务网络与图片耗时单列。

## 原子任务与依赖

按下列顺序挑选依赖已 DONE 的首项。隔离项不满足依赖。全部 P0 DONE 并验证封存提交后才扫描 P1；P1 各项直接从此基线获取最小依赖。命令在当前项目根、唯一开发分支 `arcana/luna-run` 执行。P08 和 P10 共用一个宿主判定：真实宿主可用就实测；无法获取或因环境无法启动时，执行兼容替身套件，标注「真实宿主验证未测（PENDING_HOST）」。该标记允许本地封存；已观测到的插件缺陷必须修复。下列 tests 模块由相应卡负责建立；unittest 命令须实际收集断言。PoC 与跨仓测试另运行固定源码中发现的原生测试命令并记退出码。脚本按约定提供 CLI；不得用只检查工件存在的测试冒充行为验收。文档型卡和 C 分支的验收见对应卡。

### P00 启动与基线（前置：无）

- Goal：建立可恢复的本地项目基线。
- Scope（读写边界）：读根目录、Git 状态与仓库约定；写 `arcana/luna-run`、`.gitignore`、`docs/TASK_STATE.json` 和 `docs/evidence/baseline.md`。
- Constraints：按执行提示词启动协议；原稿和既有改动只读。
- Verification：`git status --short --branch`
- DoD：在当前项目建立本地基线，记录参考 SHA、可用解释器/依赖与缺失源；`_tmp_refs/` 和测试缓存已忽略。
- Reasoning Effort：low

### P01 源码、PoC 与路线 ADR（前置：P00）

- Goal：为每项候选能力作出自动可复核的 A/B/C 决定。
- Scope（读写边界）：读固定提交的框架/插件；写 tests/route_probe、docs/evidence/phase0、ADR；临时参考代码仅在 `_tmp_refs/` 运行。
- Constraints：只做上文最小矩阵；缺源/缺依赖落 C，保留失败证据。
- Verification：`python -m tests.route_probe --matrix --adr docs/adr/route.md`
- DoD：命令逐能力复核 ADR 与测得/不可测证据，输出路线；A/B 缺任何实证即失败。C 有可重跑探测和禁用断言。
- Reasoning Effort：high

### P02 Lite 匹配器（前置：P00）

- Goal：从定向输入得到可解释候选和无损参数。
- Scope（读写边界）：创建 `core/contracts.py`、`command/matcher.py`、`tests/test_match.py`。
- Constraints：原始 span 和精确入口优先；不得访问框架/模型或执行业务。
- Verification：`python -m unittest -v tests.test_match`
  - 样例：精确 `/妮姬 日程` → PASS；定向 `／尼基日程`（测试能力已开启）→ COMMAND、intent_id 为 `nikke.calendar`；测试签名接收一个参数，输入 `/尼基 查 ００７` → 从原文切片得到 `００７`。
- DoD：连写、全角、全拼、受限距离、冲突、多音、UID、引号与否定均有正反断言。
- Reasoning Effort：high

### P03 安全策略与 dry-run（前置：P02）

- Goal：保证一次决策只产生一个合法所有者。
- Scope（读写边界）：创建 `core/policy.py`、`core/idempotency.py`、`core/diagnostics.py`、`tests/test_policy.py`。
- Constraints：落实风险与容量约束，未知结果不重放；纯 dry-run 不占槽。
- Verification：`python -m unittest -v tests.test_policy`
  - 样例：同一消息 ID 并发提交两次 → 业务 spy 为 1；R2 模糊候选 → 执行数 0；dry-run 输入可执行 R0 → 返回 COMMAND 诊断，业务、发送、占位计数均为 0。
- DoD：权限变化、并发重投、未知 ID、满容量、结果不明、R2/R3 与诊断均通过计数断言。
- Reasoning Effort：high

### P04 语料 Schema 与校验器（前置：P00）

- Goal：为独立角色包提供可验证的数据契约。
- Scope（读写边界）：创建 `dialogue/schema.py`、`data/personas/arcana/schema.json`、`tests/test_schema.py`。
- Constraints：离线校验；错误需定位到意图/回复 ID。
- Verification：`python -m unittest -v tests.test_schema`
  - 样例：上方 JSON → 校验通过；把 `morning.01` 的 weight 改为 0 → 报错并定位 `morning.01`；复制同一回复两次 → 报重复 ID `morning.01`。
- DoD：合法夹具可载入，重复、空回复、坏权重、来源缺失、坏模式与悬空引用均失败。
- Reasoning Effort：medium

### P05 种子语料（前置：P04）

- Goal：交付可审阅的首批阿尔卡娜意图和精选回复。
- Scope（读写边界）：创建 `data/personas/arcana/seed.json`、`docs/evidence/seed-review.md`、`tests/test_seed.py`。
- Constraints：遵守种子数量、来源、风格与反例契约，不搬运无授权台词。
- Verification：`python -m unittest -v tests.test_seed`
  - 样例：加载种子包查 `早安` → 正例归 `greeting.morning`；查 `早安，帮我查活动` → 列入该意图反例；逐条检查 reply_id 和 source → 重复 ID 数 0、来源缺失数 0。
- DoD：真实包过 schema；按意图列数量、抽看样例、列近重复处置，全部意图有独立表达与边界例。
- Reasoning Effort：medium

### P06 有界对话状态（前置：P03、P05）

- Goal：让已确认的单意图得到一次符合场景的回复。
- Scope（读写边界）：创建 `dialogue/selector.py`、`dialogue/state.py`、`tests/test_dialogue.py`。
- Constraints：可注入时钟/随机源；应用冷却、防重复、容量和复杂请求门禁。
- Verification：`python -m unittest -v tests.test_dialogue`
  - 样例：同用户私聊首次 `早安` → DIALOGUE 并选出一条早安回复；冷却内用新消息 ID 再发 `早安` → SUPPRESS、发送数 0；另一用户在自己私聊发 `早安` → DIALOGUE；`早安，帮我查活动` → PASS。
- DoD：跨群、跨机器人、用户隔离、过期、重复、候选耗尽、混合请求与抑制均有断言。
- Reasoning Effort：medium

### P07 NIKKE 只读接入（前置：P01、P03）

- Goal：按 ADR 兑现日程与帮助各自的路线。
- Scope（读写边界）：创建 `adapters/nikke.py`、`data/commands/nikke.json`、`tests/test_nikke.py`；仅在需要时生成 `patches/nikke-readonly.patch`。
- Constraints：A 窄接口，B 目标自有入口，C 禁止执行；缺目标源码不凭空生成 diff。
- Verification：`python -m unittest -v tests.test_nikke`
  - 样例：正式 `/妮姬 日程` → 路由器 PASS，真实宿主可用时原入口计数 1；错拼 `/尼基日程` → A/B 原业务执行 1 次，C 执行 0 次；`不要查日程` → PASS、执行 0 次；成员权限撤销后提交 R1 测试请求 → 执行 0 次。
- DoD：A/B 通过真实链与目标原测试；有补丁时在 `_tmp_refs/nikke/` 的固定 SHA 原始导出上执行 `git apply --check`，应用后跑原仓测试。C 验证零调用和建议/PASS，明确未接通。
- Reasoning Effort：high

### P08 可安装的 Lite 插件（前置：P06、P07；真实宿主可选）

- Goal：把决策挂入可验证的 AstrBot 生命周期。
- Scope（读写边界）：创建 `main.py`、`metadata.yaml`、`_conf_schema.json`、`requirements.txt`、`README.md`、`tests/host_stub.py`、`tests/test_lite_host.py`、`docs/evidence/host.md`。
- Constraints：按固定版本的可查插件规范或已提交参考插件核对入口签名、元数据及配置格式，证据记入 host.md。先尝试启动真实宿主。若环境不可用，仅由测试注入最小宿主替身（注册、事件、发送、卸载）；生产 main.py 仍走正常 AstrBot 导入。缺宿主时 P01 选 C，未获证实的自动执行保持关闭。
- Verification：`python -m unittest -v tests.test_lite_host`
  - 样例：加载入口并在测试配置下发私聊 `早安` → 回复 1、LLM spy 为 0；未定向群聊 `早安` → PASS、路由器发送 0；卸载再加载后用全新会话发 `早安` → 有效 handler 只有一份、回复 1；非管理员调用诊断 → 拒绝且业务执行 0。
- DoD：两条路径都要加载完整入口、解析元数据与配置、实际执行上述测试。真实宿主另测共存和分发；环境不可用时，记录尝试命令、错误、替身覆盖边界及「真实宿主验证未测（PENDING_HOST）」。替身用例全绿即 DONE；插件导入、注册或测试本身失败仍须修复。
- Reasoning Effort：high

### P09 边界金标准（前置：P03、P06）

- Goal：冻结独立样本和可计算的质量评估。
- Scope（读写边界）：写 tests/gold/、tests/test_gold.py、docs/evidence/quality；可修对应纯模块。
- Constraints：冻结后保留版本/哈希；修逻辑用开发样本，报告重复评估局限。
- Verification：`python -m unittest -v tests.test_gold`
- DoD：覆盖上述指标和场景；含「不要查日程」「‘/尼基日程’是什么意思」「早安，帮我查活动」「我一点都不累」及正向配对，逐类报分母。
- Reasoning Effort：high

### P10 P0 总验收与封存（前置：P00–P09 全部 DONE；接受 P08 的 PENDING_HOST 路径）

- Goal：留下可独立检出的全绿 Lite 存档。
- Scope（读写边界）：写 tests/test_delivery.py、P0 证据、安装/回滚说明。
- Constraints：在当前开发分支用干净 Lite Python 环境运行完整回归。沿用 P08 实测或替身路径，不要求重新获取缺失宿主。
- Verification：`python -m unittest discover -s tests -v`
- DoD：无模型安装与所选路径的生命周期可复验。spy 分别统计 LLM、业务、写入和回复，覆盖并发、异常、原命令、专属事件、未唤醒和 PASS。全部 P0 本地必测全绿后提交，记 p0_sha 并解锁 P1。若走替身，证据及晨报写「真实宿主验证未测（PENDING_HOST）」；真实共存、线上零 LLM 和发布验证保留未测。
- Reasoning Effort：high

### S01 打卡只读查询（前置：P10）

- Goal：只接入源码证明无写操作的查询。
- Scope（读写边界）：读打卡仓库；写独立适配、补丁及 tests/test_checkin.py。
- Constraints：单独执行同一 A/B/C 判据，核查隐式初始化/写库；保护 🦌、打卡与管理原入口。
- Verification：`python -m unittest -v tests.test_checkin`
- DoD：真实查询有正向执行一次、零写入和原入口回归；无安全只读路径则隔离。
- Reasoning Effort：high

### S02 模型与离线索引（前置：P10）

- Goal：固定并核验可复现的 INT8 工件。
- Scope（读写边界）：写离线准备/索引脚本、可选依赖、tests/test_model_artifact.py；大文件在外部缓存。
- Constraints：需实际可信模型和参考输出；校验失败、网络不可达直接隔离。
- Verification：`python -m unittest -v tests.test_model_artifact`
- DoD：在隔离环境实际跑 CPU smoke、比对参考输出；索引哈希/维度一致，损坏可检出，Lite 仍可独立运行。
- Reasoning Effort：high

### S03 受限语义运行（前置：S02）

- Goal：在门禁内接入共享编码器并安全降级。
- Scope（读写边界）：写 semantic/、模式配置和 tests/test_semantic.py。
- Constraints：执行资源与质量契约，默认 Lite；不得用假向量验收模型。
- Verification：`python -m unittest -v tests.test_semantic`
- DoD：实模型正例、独立精度、限额测量、过载/缺件/晚到/卸载全部通过；无内存证据或超预算隔离。
- Reasoning Effort：high

### S04 语料扩充（前置：P10）

- Goal：依据冻结集的具体漏判扩充表达。
- Scope（读写边界）：写扩展包、开发集和 tests/test_expansion.py；保留可单独验收的种子包。
- Constraints：优先覆盖不同表达；不改冻结集，不重复凑数。
- Verification：`python -m unittest -v tests.test_expansion tests.test_gold`
- DoD：有可审查的新增覆盖与前后指标，原反例保持通过。
- Reasoning Effort：medium

### S05 2H2G 基准工具（前置：P10）

- Goal：生成可复跑的限额测量与共载对照。
- Scope（读写边界）：写 scripts/benchmark.py、测量说明及 docs/evidence/bench。
- Constraints：独立于模型；可选语义只测已完成项，明确环境和未测项。
- Verification：`python scripts/benchmark.py --mode lite --samples 1000`
- DoD：有实跑原始结果与可复验命令；无 Linux 限额仅记录本机 smoke，限额能力未验证则隔离并保留复现记录；缺真实 VPS 单列。
- Reasoning Effort：medium

## 恢复账本

`docs/TASK_STATE.json` 用 UTF-8 普通覆写。P00 为每个任务建一条记录。下例仅展示一张卡。

```json
{
  "route": {"nikke.calendar": null, "nikke.help": null},
  "p0_sha": null,
  "tasks": {
    "P00": {"status": "TODO", "strikes": 0, "commit": null}
  }
}
```

- route 按能力填 A/B/C。p0_sha 填通过 P10 的任务提交 SHA。
- status 只取 TODO、IN_PROGRESS、DONE、QUARANTINED。依赖阻塞保持 TODO。
- strikes 记录同一根因的连续修复失败次数。复现命令和根因写入测试记录。
- commit 初始为 null。全绿卡填任务提交 SHA；隔离卡保持 null，隔离记录由 Git 日志定位。
- 先提交本卡验证过的文件，再填入实际 SHA 并提交账本。中断时从带卡号的提交恢复。下一卡直接按上面的依赖顺序选取。
