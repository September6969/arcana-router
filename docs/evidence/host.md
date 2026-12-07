# P08 宿主与入口证据

日期：2026-12-07（本机时区 America/Chicago）

## 固定版本接口核对

- 本机 AstrBot CLI 与 Python 包版本均为 4.28.0。
- astrbot.api 导出 star；astrbot.api.event 导出 AstrMessageEvent 与 filter。插件入口采用 class Main(star.Star)，构造器兼容 (context, config)；Star.__init_subclass__ 会注册插件类，initialize() 与 terminate() 是激活及卸载钩子。
- 4.28.0 的插件元数据必填 name、author、desc、version。PluginManager._load_plugin_metadata 以 UTF-8 读取 YAML；_load_plugin_config_schema 以 UTF-8-SIG 读取 JSON。AstrBot 内置插件使用 @filter.event_message_type(filter.EventMessageType.ALL) 和 @filter.command(...)；管理员限制使用 @filter.permission_type(filter.PermissionType.ADMIN, raise_error=False)。
- 固定源码中的 E:\Calender_Plugin\_conf_schema.json 与 E:\Nikke_Plugin\_conf_schema.json 使用顶层字段映射，每个字段含 description、type、default 等属性。本插件沿用该格式。
- 4.28.0 的 AstrMessageEvent.should_call_llm(True) 会设置 event.call_llm=True；ProcessStage 只会在该值为 false 时为唤醒消息进入默认 LLM 分支。路由器只在选择器确认回复后设置此标记，并以 event.plain_result(...) 产生单条结果。
- 通过已安装 AstrBot 4.28.0 的 PluginManager._load_plugin_metadata 与 _load_plugin_config_schema 实际解析本插件文件，并用 _validate_importable_name 校验插件名。随后按 data.plugins.arcana_router_lite.main 的命名空间导入完整入口；元数据、4 个配置字段、正常 AstrBot 导入和 Star 子类注册均通过。该导入 smoke 不启动平台，也不等同于完整插件生命周期或消息分发。
- 包路径检查发现插件管理器以 data.plugins.<插件名>.main 导入。为兼容该路径，入口使用包内相对导入；dialogue.selector 同时保留独立单测所需的顶层导入路径。宿主替身也按插件包路径加载，避免仓库根目录让顶层 core/dialogue 导入意外成功。

## 真实宿主启动尝试

使用全新隔离根目录 E:\Arcana Router\_tmp_refs\host_attempt，未复用用户配置，也没有配置平台账号：

    Set-Location 'E:\Arcana Router\_tmp_refs\host_attempt'
    python -m astrbot.cli init -y
    python -m astrbot.cli run --port 0

退出码：初始化为 0；run 进程持续运行直到手动 Ctrl+C。AstrBot 4.28.0 核心完成启动并只加载内置插件；未启动任何消息平台。隔离运行仍触发默认的 T2I endpoint 与 models.dev 元数据查询，已停止该进程，没有保留临时仪表板凭据。控制台 GBK 编码导致少量 emoji/中文日志编码错误，不影响核心启动。

真实宿主验证未测（PENDING_HOST）：真实平台事件分发、平台插件共存与 QQ 端到端未验证。本卡的消息分发和生命周期由下方替身用例覆盖；替身不模拟框架内部全部阶段、并发调度或平台发送实现。

## 替身覆盖与验证

tests/host_stub.py 临时注入 astrbot.api 的最小 Star、事件过滤器与权限过滤器；按装饰器元数据发现并分发已注册 handler，执行生命周期钩子，收集 plain_result，并模拟默认 LLM 分支。配置按 AstrBot 对象式 schema 套用默认值和类型检查。插件生产入口仍正常导入 AstrBot API。

命令：python -m unittest -v tests.test_lite_host

覆盖：完整入口导入、子类注册、必填元数据、配置 schema、私聊“早安”单条回复且 LLM spy 为 0、未定向群聊 PASS 且路由器发送为 0、卸载重载后单一活动消息 handler 与新会话单条回复、非管理员诊断拒绝且业务调用为 0。
