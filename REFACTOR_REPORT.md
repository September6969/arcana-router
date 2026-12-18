# Arcana Router 架构重构：入站路由验收

**第一段完成。** `Main.on_message` 从 96 行降到 23 行（不计装饰器）。它现在把事件接到框架无关的 `routing/inbound.py`，保留 AstrBot 注册和本地回复 `yield`。入站顺序由编排层决定，不再依赖 AstrBot 或 `Main`。只读适配器继续负责其回复的停止与发送，编排层不会再发一次。

- 代码提交：`cf4e75816d6cc36bdca7f5e513cb8cec0aa08fb2` · `refactor(routing): 拆分入站编排与 AstrBot 适配`。
- 父提交：`fe2e43aadecafa126cd576ec46aee7bdb7ff30b1`，直接从主线分出，不叠在 PR #1 上。
- 只动入口、两个路由模块文件和一份测试。配置、角色包、规则、语义工件、注册名称、状态容量与生命周期实现未改。

| 验证 | 结果 |
| --- | --- |
| 既有全量 unittest | 基线 112 项通过；改后 120 项通过，含新增 8 项。前后均另有一组可选模型测试缺 ONNX 跳过 |
| 独立时序与事件差分 | 44 组完整轨迹一致，含 4 组跨 await 卸载；核对了诊断、抑制模型、停止、发送和 `yield` |
| 真实 AstrBot 4.30.5 SDK 合成夹具 | 30 案、16 个合成只读能力，与冻结的主线和 PR #1 轨迹相同 |
| Lite 宿主替身基准 | 1,000 和 4,000 条均通过，保留故障注入及重载检查。本机 P95 分别约 0.267 和 0.332 毫秒，不代表真实 2 核 / 2 GiB 主机 |
| 语法与依赖边界 | 编译检查通过；编排模块不需要 AstrBot 或语义模型就能导入 |

验证只使用合成事件与假服务，无真实 QQ、账号数据、模型权重或生产部署。基线在 5,000 条不同会话时触及原有 4,096 状态上限，本段不改这个容量。路由的配置装配和服务生命周期重构不在本段范围。

可在仓库根目录复跑：

```sh
python -m unittest -v tests.test_inbound
python -m unittest discover -s tests -v
python -m compileall -q main.py adapters command core dialogue routing scripts semantic tests
python scripts/benchmark.py --mode lite --samples 1000 --output /tmp/arcana-inbound-smoke.json
```

回滚代码和测试（在包含该提交的干净分支上执行，不用强推）：

```sh
git revert cf4e75816d6cc36bdca7f5e513cb8cec0aa08fb2
```
