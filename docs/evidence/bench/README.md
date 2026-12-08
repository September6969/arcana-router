# S05 Lite 本机基准

## 可复现命令

在仓库根目录运行：

```powershell
python scripts/benchmark.py --mode lite --samples 1000
```

脚本将原始 JSON 写到 `docs/evidence/bench/s05-local-smoke.json`。可用 `--output <路径>` 保留多次运行的独立记录。最少采集 1000 条暖态短消息，最多 100000 条。

## 测量边界

- 冷启动分成 Python 入口到插件就绪，以及 HostStub 加载插件入口两项。进程启动时间包含当前运行器已导入的标准库，不代表 AstrBot 冷启动。
- 暖态样本经 `tests.host_stub.HostStub.dispatch` 调用正式插件入口，输入为固定正例“早安”，每条使用合成的独立用户和消息 ID。记录逐条纳秒耗时、P50/P95/P99、均值、吞吐和本 Python 进程 CPU 时间。分位数采用 nearest-rank。
- 突发阶段通过 `asyncio.gather` 并发提交 32 条替身事件；它不代表 AstrBot、NapCat 或平台调度器的并发行为。
- 故障阶段临时注入一次 `_context_for` 异常，然后恢复该方法并验证下一条事件可回复。热重载与关停只测 HostStub 生命周期。
- RSS 是整个 Python 进程的工作集，不是插件的内存增量；Windows 的 `private_bytes` 是进程私有提交量，不等于 USS。Linux 如可读 `/proc/self/smaps_rollup`，会记录 USS。脚本不采集进程树。
- Linux 时读取 `/proc/meminfo` 的 `MemAvailable`，按 `/proc/self/cgroup` 与 mountinfo 定位当前进程的 cgroup v1/v2，再读取内存/CPU 限额、用量和峰值。只有实际可读到 2 GiB 内存限额与 2 个 CPU 配额才标记 `target_2h2g_verified=true`；它不会创建、猜测或修改限额。
- 没有运行真实 AstrBot 与 NapCat 共载，没有访问业务插件、网络或图片服务，也没有连接真实 VPS 或发送 QQ 消息。语义模式未提供，因为 S03 的限额运行仍处于隔离状态。

## 判读

本机 Lite dispatch P95 只描述当前机器、当前 Python 版本和宿主替身上的结果。它不能证明 Linux 2H2G 资源目标、AstrBot 共载增量 ≤30 MiB、真实宿主的暖态规则 P95 ≤5 ms，或 VPS/QQ 端到端表现。上述目标须在真实受限 Linux 宿主上单独采集，且共载基线、进程树及 cgroup 峰值均需要对应原始记录。

当 cgroup 限额能力不可读时，结果只作为本机 smoke 和后续复现记录，S05 按计划隔离。原始记录中的样本延迟列表用于复核统计值；它不包含真实用户消息或身份数据。

## 本次 Windows smoke

记录文件：[`s05-local-smoke.json`](s05-local-smoke.json)，生成日期 2026-12-07。环境为 Windows 11、Python 3.14.10、24 个逻辑处理器。

| 指标 | 结果 |
|---|---:|
| 正向暖态样本 | 1000/1000 回复 |
| 替身 dispatch P50 / P95 / P99 | 0.1185 / 0.1304 / 0.1980 ms |
| 本机进程暖态 CPU / 墙钟 | 0.109375 / 0.122687 s |
| 32 条替身 burst | 32/32 回复，4.6516 ms |
| 故障注入后恢复 | 捕获异常，后续 1 条正常回复 |
| 替身重载 / 关停 | 8.7578 / 0.0484 ms；重载后 1 个 handler |
| 当前进程 RSS（暖态前 → 后） | 35,098,624 → 37,707,776 bytes |
| 暖态期间 RSS 差值 | 2,609,152 bytes；包含解释器、替身和合成状态，不能视作插件增量 |
| cgroup 2 vCPU / 2 GiB | 未验证；Windows 没有 Linux cgroup 数据 |
| AstrBot/NapCat 共载、真实 VPS | 未测 |

本机替身 dispatch P95 低于 5 ms 仅是本机样本观察值；它没有满足真实宿主与目标限额的验收口径。没有 AstrBot 同负载基线，RSS 差值不能与 30 MiB 常驻增量门槛比较。

## 验证过程

计划命令第一次运行退出码为 1：结果组装处误读了 `DispatchReceipt.sent_results`，而替身返回字段为 `sent_texts`。修正字段后使用同一命令重跑，退出码为 0，1000 条暖态样本及脚本内的回复、LLM/业务调用、故障恢复、重载和关停断言均通过。初次失败是 S05 脚本的字段拼写错误；没有修改或降低业务断言，`strikes` 保持 0。
