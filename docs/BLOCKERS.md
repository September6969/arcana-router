# 隔离与阻塞记录

## S01：打卡只读查询集成 — QUARANTINED

- 开卡回退 SHA：`0c6ccc4d8cd642bdb23587296ca6bbb0634ce3b8`
- 参考仓：`E:\Calender_Plugin`，固定提交 `bbdece91019ac67404cad5d600faeaf9be67a8cb`
- 参考仓检查时位于 `redesign/ui-v2`，HEAD 与固定提交相同，工作区干净。本卡没有修改参考仓，也没有读取或导出生产数据库。
- `git -C E:\Calender_Plugin status --short --branch`、`git -C E:\Calender_Plugin rev-parse HEAD` 确认固定快照；源码检查使用 `git -C E:\Calender_Plugin grep -n -E 'sqlite|connect|CREATE|INSERT|UPDATE|DELETE|commit|query|read|select' bbdece91019ac67404cad5d600faeaf9be67a8cb -- '*.py'` 并以 UTF-8 阅读对应文件。

### 阻塞依据

1. `main.py:68-83` 的插件构造过程调用 `StarTools.get_data_dir`、创建 `CalendarStore`，随后创建 `GachaRepository`。`store.py:134-189` 会创建父目录，打开 SQLite，执行 `BEGIN IMMEDIATE`、建表/索引、迁移历史并 `commit()`；`gacha/repository.py:314-321` 也会创建目录、初始化招募表并提交。因此不能把插件初始化当成只读查询。
2. 普通月历、状态和排行路径在 `main.py:167-179` 先调用 `store.save_name`。`store.py:434-440` 使用 `INSERT ... ON CONFLICT DO UPDATE` 写昵称并提交。该隐藏写入发生在月历/状态查询之前。
3. `CalendarStore.month/risk/history/ranking` 中有 SELECT 查询，但它们属于目标插件的内部存储实现；本固定源码没有跨插件只读服务契约。绕过插件入口直接依赖 SQLite 私有路径/表结构会变成未受支持的旁路，无法满足本卡“安全只读路径”和原入口回归门禁。
4. P01 已确认 AstrBot 4.28.0 没有受支持的跨插件窄服务发现/注册与卸载契约；固定检查点也没有目标插件公开的只读查询 API。A 不成立，无法在不改参考仓的前提下证明 B。

### A/B/C 判定

- **A：不成立。** AstrBot 4.28.0 没有已核验的目标方只读服务发现与卸载契约。
- **B：不成立。** 固定目标源码没有目标自有只读查询入口；现存自然语言/命令路径包含上述写操作。目标仓只读，不能用未验证的运行时 monkey patch 代替支持契约。
- **C：保留原所有者并隔离。** Arcana 不声明打卡查询能力，`🦌` 与管理命令继续由打卡插件处理。

### 处置

- 根据 S01 DoD 的“无安全只读路径则隔离”降级，`strikes=0`：这是源码和接口边界直接判定，不是一次失败的测试修复。
- 未创建适配器或 `tests/test_checkin.py`；S01 验证命令 `python -m unittest -v tests.test_checkin` 未运行，因为没有实现可安全验收的入口，不能将其记为通过。
- `🦌`、打卡、管理命令继续由 `E:\Calender_Plugin` 原入口独占；Arcana 不接管、不调用其业务，也不读写其数据库。
- 只有目标方提供可复核、现存数据库只读、无初始化/昵称写回/渲染写入的公开窄查询接口，或出现受支持的跨插件服务契约后，才具备重新评估条件。

## S03：受限语义运行 — QUARANTINED

- 开卡回退 SHA：`5ec2ca66a533d939147eba7f2dcda68fa72bf572`；检查时分支 `arcana/luna-run`，HEAD 仍为该 SHA，工作区干净。

### 阻塞依据

1. 本卡 DoD 要求真实模型正例、独立精度、资源限额测量，以及过载/缺件/迟到/卸载路径全部通过。全局资源契约要求读取 Linux `MemAvailable` 与 cgroup v1/v2 有效剩余值，2 vCPU / 2 GiB 限额测量是启用语义的门槛。
2. `python -c "import platform; print(platform.platform()); print(platform.system(), platform.release())"` 显示 `Windows-11-10.0.26100-SP0` / `Windows 11`，不是 Linux 测量目标。
3. PowerShell `Test-Path '/sys/fs/cgroup'`、`Test-Path '/sys/fs/cgroup/memory.max'`、`Test-Path '/sys/fs/cgroup/cpu.max'` 均为 `False`；因此没有可读取的 cgroup 限额或峰值数据。
4. `Get-Command docker` 未找到 Docker 命令。`wsl.exe --status` 返回退出码 50，当前无法进入 Linux/WSL 运行真实 cgroup 测量。

### 处置

- 按 S03 DoD 的“无内存证据则隔离”降级，`strikes=0`。未以 Windows RSS、伪造 cgroup 数据或模型替身冒充 2H2G 限额验收。
- 未创建 `semantic/`、模式配置或 `tests/test_semantic.py`；`python -m unittest -v tests.test_semantic` 未运行，因为没有接入语义运行时。不能将缺失路径记为通过。
- Arcana 维持 Lite 默认；模型与索引只做 S02 的离线工件验收，不启用语义路由。
- 要继续 S03，需提供能真实读取 `MemAvailable` 与 cgroup v1/v2 的 Linux 环境，并在目标 2 vCPU / 2 GiB 限额下完成卡片列出的完整运行与资源验收。
