# Arcana Router：重构报告

**结果：P0 已完成并通过提交前独立审查。** 四个分支继续按原逻辑读取 cgroup，只把十字段报告和配额判定移到同一个私有函数。没有新增依赖或改变指令、路由、CLI 参数、JSON 协议；没有业务规则变更或顺带修复的 Bug。

| 提交 | 范围 |
| --- | --- |
| `d5611673c1083cca0496404231977d0ddacf2ee0` · refactor(benchmark): 统一 cgroup 资源报告组装 | `scripts/benchmark.py`，以及锁定现有输出的 `tests/test_benchmark_cgroup.py`。 |

| 验证 | 改前（fe2e43aa） | 改后（d561167） |
| --- | --- | --- |
| 全量 unittest | 112 个通过；另有 1 个可选真模型测试类在初始化时跳过 | 116 个通过；同一类跳过，原因仍是缺可选 ONNX 依赖 |
| 编译检查 | `compileall` 通过 | `compileall` 通过 |
| cgroup 特征测试 | 新增的 4 个测试先在旧实现上通过，覆盖 9 个场景 | 同样通过；另对新旧实现做了 1,411 组独立差分，十字段的键序、类型、值和文件访问顺序全部相同 |
| Lite CLI（宿主替身） | 暖态 1,000/1,000、突发 32/32 回复；故障后恢复 1 条、重载后 1 个 handler 和 1 条回复、卸载释放成功 | 同左；完整报告结构一致，LLM 和业务服务各 0 次调用。动态计时和内存读数不要求相等 |

在仓库根目录可复跑：

```sh
python -m unittest discover -s tests -v
python -m compileall -q main.py adapters command core dialogue scripts semantic tests
python scripts/benchmark.py --mode lite --samples 1000 --output /tmp/router-benchmark.json
```

仓库未声明单独的打包构建或 lint；语法编译不等于发布验收。没有验证真模型、真实 QQ 投递或 AstrBot/NapCat 共载，也不据此宣称在 2 核 / 2 GiB 机器上的性能。未触发两次失败熔断。计划中的 P2 跨脚本拆分未实施；本轮不需要动它。

**回滚此次代码和特征测试**（在包含此提交的干净分支上执行，无需强推）：

```sh
git revert d5611673c1083cca0496404231977d0ddacf2ee0
```
