# ADR：NIKKE 日程与帮助路由

## 状态

已决定：`nikke.calendar=C`、`nikke.help=C`。自动业务接管关闭。

## 证据检查点

- AstrBot 本机发行包：`4.28.0`，路径 `C:\Users\September\AppData\Roaming\Python\Python314\site-packages\astrbot`。
- 固定 NIKKE 源码：`E:\Nikke_Plugin` @ `55e6eba9563fe15bd1392ce47e8288b73f7b0a6a`。
- 固定打卡月历源码：`E:\Calender_Plugin` @ `bbdece91019ac67404cad5d600faeaf9be67a8cb`。
- 可复跑矩阵：`python -m tests.route_probe --matrix --adr docs/adr/route.md`；原始计数见 [`route_probe.json`](../evidence/phase0/route_probe.json)，B 候选补丁见 [`nikke-b-poc.patch`](../evidence/phase0/nikke-b-poc.patch)。

## 源码位置

- `E:\Nikke_Plugin\main.py:210-223`：NIKKE 只注册正式统一命令别名，并把命令交给原路由器。
- `E:\Nikke_Plugin\main.py:225-232`：另有覆盖所有消息类型的 `on_nikke_poke` 语音 handler；其下游在探针中使用空应用替身。
- `E:\Nikke_Plugin\adapters\astrbot\command_runtime.py:168-184`：原帮助分支；`:216-225`：日程分支。
- `E:\Nikke_Plugin\application\commands\calendar.py:57-95`：真实日程 handler 的只读、订阅与刷新分支；`:79-84` 执行本次只读查询。
- `E:\Nikke_Plugin\adapters\astrbot\command_runtime.py:38-48`：管理员身份检查；`:216-225`：英文 schedule 的管理员管理分支与中文只读分支。
- `E:\Calender_Plugin\main.py:47,127-130`：独立 `🦌` 正则入口；本探针未调用打卡处理器。
- AstrBot `core/star/filter/command.py:191-205`：命令过滤要求唤醒且匹配注册命令前缀；`core/star/context.py:839-863`：动态命令注册方法已弃用。
- AstrBot `core/pipeline/process_stage/stage.py:33-65`：命令 handler 先运行；有发送操作时跳过 LLM fallback；否则唤醒消息可能进入 Agent 子阶段。`core/pipeline/process_stage/method/star_request.py:36-51`：按激活顺序执行 handler，停止标志阻止后续 handler。

## 权限与副作用范围

- 日程 PoC 只覆盖 `/妮姬 日程 14 2` 的未绑定只读路径；原消息 horizon/page 分别作为 `14`、`2` 进入 `CalendarCommandHandler`。`订阅`、`取消订阅`、`刷新` 分支（`calendar.py:60-77`）以及英文 `schedule:...` 管理分支（`command_runtime.py:217-224`）未执行。C 不调用这些路径。
- 帮助 PoC 使用非管理员测试身份；正式帮助通过 `_is_admin`（`command_runtime.py:38-40`）决定是否包含管理员内容。没有测试管理员命令或真实账号数据。
- 正式 NIKKE handler 实测后有一次发送操作、`stopped=false`、LLM fallback 为零；未识别错拼没有发送/停止，唤醒私聊进入 LLM。B PoC 单次路由后显式停止事件。引用文本、纯 @ 等负例未测，具体传播与多插件竞争留待宿主验证。

## A 判定：未选

AstrBot `4.28.0` 的公开 `astrbot.api.star` 导出插件基类、配置工具和注册装饰器；未发现跨插件服务发现、受支持的窄业务注册与卸载契约。`Context.register_commands` 已弃用且没有配套的公开注销 API，不能作为 A 的安全入口。

## B 判定：未选

干净固定源码副本上的最小 PoC 将 `/尼基日程` 与 `/尼基帮助` 注册为 NIKKE 自有精确别名，并复用原 `NikkeCommandRuntime.nikke`；单次私聊/定向群聊通过，日程参数、平台、用户和会话一致，目标业务入口一次、回复一次、LLM 请求零次；关闭修正开关时业务调用为零。

PoC 不满足重投门禁：同一消息 ID 并发两次时，正式命令和错拼命令各查询两次并回复两次；模拟发送结果不明后重复投递时再次查询两次并尝试发送两次。本地没有平台重投窗口或真实发送结果证据。继续 B 需要目标插件提供并实测有界原子幂等和未知结果终止契约，最小薄入口没有该保障。

## C 决策

- Arcana 对日程与帮助不调用 NIKKE 业务入口、不发送业务结果、不执行管理或写入操作。
- 原正式命令继续由 NIKKE 自身拥有：`/妮姬 日程 [7|14|30] [页码]`、`/妮姬 帮助`。实际分发矩阵确认两者各进原命令路由一次并回复一次；这不表示线上链路或完整宿主已验收。
- 原始固定插件不识别 `/尼基日程`、`/尼基帮助`；两者没有进入 NIKKE 业务入口，唤醒私聊会继续到 LLM。Arcana 不声称目前能为该错拼发送提示。
- 未唤醒普通群聊与 `🦌` 群消息在本矩阵中 PASS；引用文本、纯 @、其他插件命令、真实卸载和插件管理器加载顺序未测。C 分支不得拦截这些输入，后续实现仍须补相应断言。源码中 `🦌` 由独立打卡月历入口注册；本次只核验了 NIKKE 不把该事件路由到日程/帮助，没有执行真实打卡。
- 若后续只能做 C，管理 dry-run 可展示正式命令建议，但不执行、不发送业务结果、不占幂等状态；实时建议须另由真实分发测试证明唯一回复所有权后才能开启。

## 验证边界

探针通过 AstrBot `4.28.0` 的真实 `PipelineScheduler`、`WakingCheckStage`、`ProcessStage`、`StarRequestSubStage` 与 `RespondStage`，载入固定 NIKKE 装饰器和真实日程处理器。平台事件/发送、LLM 子阶段、只读日程快照、渲染器和会话临时存储使用本地替身。完整宿主进程、插件管理器启动、NapCat/QQ、线上发送、业务网络、平台重投窗口和 2H2G 均未测。
