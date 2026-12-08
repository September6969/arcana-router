# 离线语义、宿主测量与发布记录

## 真实 Linux 限额

`ssh serv` 的 KVM 内存条为 2 GB，Linux 启动日志记录约 411 MiB 内核预留，实际 `MemTotal` 为 1,685,917,696 字节。测试容器实际读得 cgroup v2 的 `memory.max=2147483648` 和 2.0 核 CPU 限额。生产容器与隔离基准分别计量。

- [模型试验 JSON](s03-linux.json) 使用固定 BGE-small-zh-v1.5 INT8、AstrBot 4.27.5 同一镜像的 Python 3.12 与预备发布依赖。1000 条暖态推理 P95 为 4.223 ms，冷启动为 820.86 ms，进程 RSS 增加 86.71 MiB，容器总峰值 145.00 MiB。
- 独立 [质量集](../../../tests/gold/semantic.json) 有 24 正例和 26 反例。12 TP、0 FP、12 FN，precision 为 100%、recall 为 50%、coverage 为 24%。这些值只描述该集合。所有低置信或不符合门禁的句子退出语义，保留宿主原流程。
- [宿主对照](../bench/s05-serv-host.json) 在同一真实 AstrBot 分发实现、同一 1000 条短消息、同一插件源码及相同 cgroup 配额下运行。Lite 的 Arcana handler P95 为 0.349 ms。两次进程 RSS 基线约 217.82 MiB、Lite 约 217.34 MiB，差值在测量波动内。另一次 real-host fixture 验证了 Calendar 只读零写入、正式命令、重复发送和正向语义回复。平台发送使用 spy，业务快照使用夹具。
- [Lite 限额探针](../bench/s05-serv-lite-smoke.json) 在相同 cgroup 配额下覆盖冷启动、1000 条暖消息、burst、故障恢复、热重载与关停。该探针使用宿主替身。真实 NapCat 恢复连接是独立线上证据，业务网络与出图共载的同负载基线仍待测。

加上管理员试判入口后，本机含可选模型依赖的全套回归通过 112 项。Lite 环境使用相同的路由入口并依旧不用安装模型组件。S03 使用已固定模型和索引，运行时没有下载路径。

## 生产灰度

- 当前容器内存上限从 640 MiB 在线调至 1024 MiB，保留 640 MiB 交换额度。更新时 AstrBot 的启动时间未变，面板返回 200。现有容器重启后仍保留上限，容器重建时需重新设置。
- 2026-12-08 09:26（服务器时间）换包并冷重载 AstrBot。NapCat 未重启，09:26:30 恢复 OneBot 连接。线上目录仅开启原单账号私聊的只读和对话范围，语义模式为 `auto`。生产 AstrBot 进程已映射已部署的 ONNX Runtime 本地组件。普通群聊未启用 Arcana 对话。
- 生产阶段沿用只读归属与幂等保护。语义只选择日常对话候选。QQ 客户端上重载后的真实只读、语义和旧打卡三项验收仍待测。
- 09:36 发布管理员试判和启动日志补丁。最终 Linux [宿主探针](host-final.json) 增加了试判零业务调用观测。线上日志于 09:36:30 确认语义模型已加载，09:36:31 确认 OneBot 重连。之后管理面板 HTTP 200，打卡数据库 `quick_check` 为 `ok`，AstrBot 占用约 376.3 MiB。
- 09:39 在仍运行 NIKKE、Calendar 与 Arcana 的正式 AstrBot 容器中，使用线上 CalendarRenderer、Chromium、月历模板和临时样本完成了 [真实月历出图](../bench/s05-serv-calendar-render.json)。冷浏览器 3.575 秒，复用浏览器 1.158 秒，两张 PNG 均通过校验。共享 AstrBot cgroup 抽样峰值 838.56 MiB，配额 1024 MiB。此样本测的是生产容器共载下的渲染阶段，QQ 图片交付、业务网络和禁用 Arcana 的同负载对照仍待测。
- 服务端暂存目录 `/opt/nikke-bot/deploy-staging/arcana-semantic.A6Th0tN2` 保存现网换包前的插件和设置。放入该目录的 `release.py rollback` 可恢复之前的 Lite 灰度版本及配置，打卡数据库保留。先前的跨插件代码回滚独立留在只读暂存目录。
