"""用固定源码和真实 AstrBot 分发阶段核验 NIKKE 日程、帮助入口。"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import importlib
import importlib.util
import json
import pathlib
import subprocess
import sys
import tarfile
from types import SimpleNamespace

ROOT = pathlib.Path.cwd()
NIKKE_REPO = pathlib.Path(r"E:\Nikke_Plugin")
NIKKE_SHA = "55e6eba9563fe15bd1392ce47e8288b73f7b0a6a"
SOURCE_DIR = ROOT / "_tmp_refs" / "route_probe_source"
ARCHIVE_PATH = ROOT / "_tmp_refs" / "route_probe_source.tar"


def _read_utf8(path: pathlib.Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as stream:
        return stream.read()


def _write_utf8(path: pathlib.Path, content: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(content)


def _replace_once(content: str, old: str, new: str, path: str) -> str:
    newline = "\r\n" if "\r\n" in content else "\n"
    old = old.replace("\n", newline)
    new = new.replace("\n", newline)
    if content.count(old) != 1:
        raise RuntimeError(f"PoC 锚点在 {path} 中不是唯一匹配")
    return content.replace(old, new, 1)


def export_fixed_source() -> None:
    """只从参考仓固定提交导出源码到被忽略的项目临时目录。"""
    if not NIKKE_REPO.is_dir():
        raise RuntimeError(f"缺少参考仓：{NIKKE_REPO}")
    actual = subprocess.run(
        ["git", "-C", str(NIKKE_REPO), "rev-parse", NIKKE_SHA],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    if actual != NIKKE_SHA:
        raise RuntimeError(f"参考提交不匹配：{actual}")
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(NIKKE_REPO),
            "archive",
            "--format=tar",
            f"--output={ARCHIVE_PATH}",
            NIKKE_SHA,
        ],
        check=True,
    )
    try:
        with tarfile.open(ARCHIVE_PATH, "r:") as archive:
            archive.extractall(SOURCE_DIR, filter="data")
    finally:
        ARCHIVE_PATH.unlink(missing_ok=True)
    marker = SOURCE_DIR / "SOURCE_SHA.txt"
    _write_utf8(marker, f"{NIKKE_SHA}\n")


def apply_b_poc() -> str:
    """只在临时源码副本中尝试 target-owned 精确别名入口。"""
    main_path = SOURCE_DIR / "main.py"
    config_path = SOURCE_DIR / "_conf_schema.json"
    before_main = _read_utf8(main_path)
    after_main = _replace_once(
        before_main,
        '    @filter.command("妮姬", alias={"nikke", "#妮姬", "#nikke"})\n',
        '    @filter.command(\n'
        '        "妮姬",\n'
        '        alias={"nikke", "#妮姬", "#nikke", "尼基日程", "尼基帮助"},\n'
        '    )\n',
        "main.py",
    )
    after_main = _replace_once(
        after_main,
        '        """保留历史统一命令注册并薄委托给命令路由器。"""\n'
        '        if command.casefold() in {"日常", "daily", "routine"} and arg1 == "任务" and arg3:\n',
        '        """保留历史统一命令注册并薄委托给命令路由器。"""\n'
        '        typo_commands = {"尼基日程": "日程", "尼基帮助": "帮助"}\n'
        '        raw_command = str(getattr(event, "message_str", "") or "").split(maxsplit=1)\n'
        '        if raw_command and raw_command[0] in typo_commands:\n'
        '            if not bool(self.config.get("enable_arcana_typo_correction", False)):\n'
        '                return\n'
        '            command, arg1, arg2 = typo_commands[raw_command[0]], command, arg1\n'
        '        if command.casefold() in {"日常", "daily", "routine"} and arg1 == "任务" and arg3:\n',
        "main.py",
    )
    after_main = _replace_once(
        after_main,
        '        async for result in self.command_runtime.nikke(event, command, arg1, arg2):\n'
        '            yield result\n',
        '        async for result in self.command_runtime.nikke(event, command, arg1, arg2):\n'
        '            yield result\n'
        '            event.stop_event()\n',
        "main.py",
    )

    before_config = _read_utf8(config_path)
    after_config = _replace_once(
        before_config,
        '{\n  "enable_arena": {',
        '{\n  "enable_arcana_typo_correction": {\n'
        '    "description": "允许准确纠正 Arcana 指定的日程和帮助命令错拼",\n'
        '    "type": "bool",\n'
        '    "default": false\n'
        '  },\n'
        '  "enable_arena": {',
        "_conf_schema.json",
    )
    _write_utf8(main_path, after_main)
    _write_utf8(config_path, after_config)
    return "".join(
        [
            *difflib.unified_diff(
                before_main.splitlines(keepends=True),
                after_main.splitlines(keepends=True),
                fromfile="a/main.py",
                tofile="b/main.py",
                n=0,
            ),
            *difflib.unified_diff(
                before_config.splitlines(keepends=True),
                after_config.splitlines(keepends=True),
                fromfile="a/_conf_schema.json",
                tofile="b/_conf_schema.json",
                n=0,
            ),
        ],
    ).replace("\r\n", "\n")


def _load_nikke_main():
    package_dir = SOURCE_DIR
    spec = importlib.util.spec_from_file_location(
        "astrbot_plugin_nikke",
        package_dir / "__init__.py",
        submodule_search_locations=[str(package_dir)],
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("无法载入固定 NIKKE 源码")
    package = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)
    return importlib.import_module("astrbot_plugin_nikke.main")


def create_local_event(text: str, *, scene: str, message_id: str, mention: bool, send_unknown: bool):
    from astrbot.core.message.components import At, Plain
    from astrbot.core.platform.astr_message_event import AstrMessageEvent
    from astrbot.core.platform.astrbot_message import AstrBotMessage, Group, MessageMember
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata

    message = AstrBotMessage()
    message.type = MessageType.FRIEND_MESSAGE if scene == "private" else MessageType.GROUP_MESSAGE
    message.self_id = "local-bot"
    message.sender = MessageMember(user_id="local-user", nickname="probe")
    message.group = None if scene == "private" else Group(group_id="local-group")
    message.message_id = message_id
    message.message_str = text
    message.raw_message = text
    message.message = [At(qq="local-bot"), Plain(text)] if mention else [Plain(text)]
    event = AstrMessageEvent(
        text,
        message,
        PlatformMetadata(name="aiocqhttp", description="local probe", id="local-platform"),
        "local-session",
    )
    event.outbound = []
    event.send_attempts = 0
    event.send_unknown = send_unknown

    async def local_send(chain):
        event.send_attempts += 1
        event._has_send_oper = True
        if event.send_unknown:
            raise TimeoutError("PoC 中模拟发送结果不明")
        event.outbound.append(chain.get_plain_text())

    event.send = local_send
    return event


def _context_record(context) -> dict:
    return {
        "platform": context.platform_name,
        "actor": context.actor_id,
        "private": context.is_private_chat,
        "conversation": context.conversation_id,
        "parameters": dict(context.parameters),
    }


async def run_scenario(main_module, *, text: str, scene: str = "private", mention: bool = False,
                       plugin_enabled: bool = True, correction_enabled: bool = False,
                       message_id: str = "probe-message", repeat: int = 1,
                       concurrent: bool = False, send_unknown: bool = False) -> dict:
    from astrbot.core import sp
    from astrbot.core.pipeline.context import PipelineContext
    from astrbot.core.pipeline.process_stage.stage import ProcessStage
    from astrbot.core.pipeline.process_stage.method.star_request import StarRequestSubStage
    from astrbot.core.pipeline.respond.stage import RespondStage
    from astrbot.core.pipeline.scheduler import PipelineScheduler
    from astrbot.core.pipeline.waking_check.stage import WakingCheckStage
    from astrbot.core.star.star import StarMetadata, star_map
    from astrbot.core.star.star_handler import star_handlers_registry
    from astrbot.core import logger

    logger.setLevel("CRITICAL")
    from astrbot_plugin_nikke.adapters.astrbot.command_adapter import AstrBotCommandAdapter
    from astrbot_plugin_nikke.adapters.astrbot.collections import AstrBotAdapterCollection, PluginCommandHandlers
    from astrbot_plugin_nikke.adapters.astrbot.command_runtime import NikkeCommandRuntime
    from astrbot_plugin_nikke.adapters.astrbot.voice_adapter import AstrBotVoiceAdapter
    from astrbot_plugin_nikke.application.commands.calendar import CalendarCommandHandler
    from astrbot_plugin_nikke.features.voice.application import VoiceApplication

    counters = {"queries": 0, "refreshes": 0, "llm": 0, "calendar_contexts": [], "runtime": []}

    class LocalCalendarApplication:
        def query_schedule(self, horizon):
            counters["queries"] += 1
            return SimpleNamespace(
                service_available=True,
                has_snapshot=True,
                fallback_text=f"schedule:{horizon}",
                horizon_days=14,
                sync_warning="",
            )

        async def refresh_schedule(self):
            counters["refreshes"] += 1
            raise AssertionError("日程只读 PoC 不应刷新")

    class CountCalendar(CalendarCommandHandler):
        async def handle(self, context):
            counters["calendar_contexts"].append(_context_record(context))
            return await super().handle(context)

    async def render_no_image(_payload):
        return None

    calendar = CountCalendar(
        application=LocalCalendarApplication(),
        payload_builder=SimpleNamespace(
            build=lambda snapshot: {"pages": [], "fallback_text": snapshot.fallback_text},
        ),
        render=render_no_image,
        start_background_refresh=lambda: counters.__setitem__("refreshes", counters["refreshes"] + 1),
    )
    handlers = PluginCommandHandlers(
        calendar=calendar,
        account=SimpleNamespace(_session_handler=None),
        daily=SimpleNamespace(_extra_automation=None),
    )

    class CountRuntime(NikkeCommandRuntime):
        async def nikke(self, event, command="", arg1="", arg2=""):
            counters["runtime"].append(
                {
                    "command": command,
                    "arg1": arg1,
                    "arg2": arg2,
                    "actor": event.get_sender_id(),
                    "conversation": event.unified_msg_origin,
                },
            )
            async for result in super().nikke(event, command, arg1, arg2):
                yield result

    runtime = CountRuntime(
        adapters=AstrBotAdapterCollection(command=AstrBotCommandAdapter()),
        handlers=handlers,
    )
    plugin = object.__new__(main_module.NikkePlugin)
    plugin._command_runtime = runtime
    plugin.config = {"enable_arcana_typo_correction": correction_enabled}
    voice_app = VoiceApplication(
        store=None,
        character_resolver=None,
        costume_registry=None,
        audio_cache=None,
        mapping_registry=None,
        dynamic_enabled=False,
    )
    plugin.adapters = AstrBotAdapterCollection(
        command=AstrBotCommandAdapter(),
        voice=AstrBotVoiceAdapter(voice_app),
    )

    module_path = main_module.__name__
    handlers_for_plugin = [
        handler
        for handler in star_handlers_registry._handlers
        if handler.handler_module_path == module_path
    ]
    star_handlers_registry._handlers = handlers_for_plugin
    star_handlers_registry.star_handlers_map = {
        handler.handler_full_name: handler for handler in handlers_for_plugin
    }
    for handler in handlers_for_plugin:
        handler.handler = getattr(plugin, handler.handler_name)
    star_map[module_path] = StarMetadata(
        name="astrbot_plugin_nikke",
        star_cls=plugin,
        star_cls_type=main_module.NikkePlugin,
    )

    config = {
        "wake_prefix": ["/"],
        "admins_id": [],
        "plugin_set": ["astrbot_plugin_nikke"] if plugin_enabled else [],
        "disable_builtin_commands": False,
        "provider_settings": {
            "enable": True,
            "prompt_prefix": "",
            "identifier": "phase0-probe",
            "wake_prefix": "",
        },
        "platform_settings": {
            "no_permission_reply": True,
            "friend_message_needs_wake_prefix": False,
            "ignore_bot_self_message": False,
            "ignore_at_all": False,
            "unique_session": False,
            "reply_with_mention": False,
            "reply_with_quote": False,
            "segmented_reply": {
                "enable": False,
                "only_llm_result": False,
                "interval_method": "random",
                "log_base": 2.0,
                "interval": "1,2",
            },
        },
    }
    context = PipelineContext(
        astrbot_config=config,
        plugin_manager=None,
        astrbot_config_id="phase0-probe",
        db_helper=None,
    )
    waking = WakingCheckStage()
    await waking.initialize(context)
    waking._umo_auto_name_recorder.schedule = lambda _event: None

    process = ProcessStage()
    process.ctx = context
    process.config = config
    process.plugin_manager = None
    process.star_request_sub_stage = StarRequestSubStage()
    await process.star_request_sub_stage.initialize(context)

    class LLMProbe:
        async def process(self, _event):
            counters["llm"] += 1
            if False:
                yield None

    process.agent_sub_stage = LLMProbe()
    respond = RespondStage()
    await respond.initialize(context)
    scheduler = PipelineScheduler(context)
    scheduler.stages = [waking, process, respond]
    events = [
        create_local_event(
            text,
            scene=scene,
            message_id=message_id,
            mention=mention,
            send_unknown=send_unknown,
        )
        for _ in range(repeat)
    ]
    original_get_async = sp.get_async

    async def local_store(**_kwargs):
        return {}

    sp.get_async = local_store
    try:
        if concurrent:
            await asyncio.gather(*(scheduler.execute(event) for event in events))
        else:
            for event in events:
                await scheduler.execute(event)
    finally:
        sp.get_async = original_get_async

    return {
        "input": {
            "text": text,
            "scene": scene,
            "mention": mention,
            "message_id": message_id,
            "repeat": repeat,
            "concurrent": concurrent,
            "send_unknown": send_unknown,
        },
        "dispatch_setup": {
            "wake_prefix": config["wake_prefix"],
            "friend_message_needs_wake_prefix": config["platform_settings"]["friend_message_needs_wake_prefix"],
            "plugin_set": list(config["plugin_set"]),
            "provider_enabled": config["provider_settings"]["enable"],
            "plugin_manager_injected": False,
            "registry_scope": "只保留固定 NIKKE 源码的 handler；未启动完整插件管理器或打卡月历插件",
            "registered_handlers": [
                {
                    "name": handler.handler_name,
                    "event_type": handler.event_type.name,
                    "priority": handler.extras_configs.get("priority", 0),
                    "filters": [type(event_filter).__name__ for event_filter in handler.event_filters],
                }
                for handler in star_handlers_registry._handlers
                if handler.handler_module_path == module_path
            ],
        },
        "counters": counters,
        "events": [
            {
                "sent": event.outbound,
                "send_attempts": event.send_attempts,
                "has_send_operation": event._has_send_oper,
                "is_at_or_wake_command": event.is_at_or_wake_command,
                "call_llm": event.call_llm,
                "active_handlers": [
                    handler.handler_name
                    for handler in event.get_extra("activated_handlers", [])
                ],
                "stopped": event.is_stopped(),
            }
            for event in events
        ],
    }


def _assert_single_route(row: dict, *, expected_command: str, expected_args: tuple[str, str]) -> None:
    counters = row["counters"]
    assert len(counters["runtime"]) == 1, row
    assert counters["runtime"][0]["command"] == expected_command, row
    assert (counters["runtime"][0]["arg1"], counters["runtime"][0]["arg2"]) == expected_args, row
    assert counters["llm"] == 0, row
    assert len(row["events"]) == 1 and len(row["events"][0]["sent"]) == 1, row


async def run_matrix(mode: str) -> dict:
    export_fixed_source()
    patch_diff = apply_b_poc() if mode == "b-poc" else ""
    main_module = _load_nikke_main()
    rows = {}

    rows["formal_calendar"] = await run_scenario(
        main_module, text="/妮姬 日程 14 2", correction_enabled=False,
    )
    rows["formal_help"] = await run_scenario(
        main_module, text="/妮姬 帮助", correction_enabled=False,
    )
    rows["typo_calendar"] = await run_scenario(
        main_module,
        text="/尼基日程 14 2",
        correction_enabled=(mode == "b-poc"),
    )
    rows["typo_help"] = await run_scenario(
        main_module,
        text="/尼基帮助",
        correction_enabled=(mode == "b-poc"),
    )
    rows["directed_group_typo"] = await run_scenario(
        main_module,
        text="尼基日程 14 2",
        scene="group",
        mention=True,
        correction_enabled=(mode == "b-poc"),
    )
    rows["ordinary_group"] = await run_scenario(
        main_module,
        text="尼基日程 14 2",
        scene="group",
        correction_enabled=(mode == "b-poc"),
    )
    rows["deer_event"] = await run_scenario(
        main_module,
        text="🦌",
        scene="group",
        correction_enabled=(mode == "b-poc"),
    )
    rows["plugin_disabled"] = await run_scenario(
        main_module,
        text="/妮姬 日程 14 2",
        plugin_enabled=False,
        correction_enabled=(mode == "b-poc"),
    )
    rows["correction_disabled"] = await run_scenario(
        main_module,
        text="/尼基日程 14 2",
        correction_enabled=False,
    )
    rows["llm_positive_control"] = await run_scenario(
        main_module, text="/未注册命令", correction_enabled=(mode == "b-poc"),
    )
    rows["formal_concurrent_duplicate"] = await run_scenario(
        main_module,
        text="/妮姬 日程 14 2",
        correction_enabled=(mode == "b-poc"),
        message_id="same-formal-id",
        repeat=2,
        concurrent=True,
    )
    rows["typo_concurrent_duplicate"] = await run_scenario(
        main_module,
        text="/尼基日程 14 2",
        correction_enabled=(mode == "b-poc"),
        message_id="same-typo-id",
        repeat=2,
        concurrent=True,
    )
    rows["typo_unknown_send"] = await run_scenario(
        main_module,
        text="/尼基日程 14 2",
        correction_enabled=(mode == "b-poc"),
        message_id="unknown-send-id",
        repeat=2,
        send_unknown=True,
    )

    expected_outcomes = {
        "formal_calendar": {"runtime_calls": 1, "queries": 1, "send_attempts": 1, "llm": 0},
        "formal_help": {"runtime_calls": 1, "queries": 0, "send_attempts": 1, "llm": 0},
        "typo_calendar": (
            {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 1}
            if mode == "baseline"
            else {"runtime_calls": 1, "queries": 1, "send_attempts": 1, "llm": 0}
        ),
        "typo_help": (
            {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 1}
            if mode == "baseline"
            else {"runtime_calls": 1, "queries": 0, "send_attempts": 1, "llm": 0}
        ),
        "directed_group_typo": (
            {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 1}
            if mode == "baseline"
            else {"runtime_calls": 1, "queries": 1, "send_attempts": 1, "llm": 0}
        ),
        "ordinary_group": {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 0},
        "deer_event": {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 0},
        "plugin_disabled": {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 1},
        "correction_disabled": {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 1},
        "llm_positive_control": {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 1},
        "formal_concurrent_duplicate": {"runtime_calls": 1, "queries": 1, "send_attempts": 1, "llm": 0},
        "typo_concurrent_duplicate": (
            {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 2}
            if mode == "baseline"
            else {"runtime_calls": 1, "queries": 1, "send_attempts": 1, "llm": 0}
        ),
        "typo_unknown_send": (
            {"runtime_calls": 0, "queries": 0, "send_attempts": 0, "llm": 2}
            if mode == "baseline"
            else {"runtime_calls": 1, "queries": 1, "send_attempts": 1, "llm": 0}
        ),
    }
    for name, expected in expected_outcomes.items():
        rows[name]["expected_gate"] = expected
        rows[name]["actual_gate"] = {
            "runtime_calls": len(rows[name]["counters"]["runtime"]),
            "queries": rows[name]["counters"]["queries"],
            "send_attempts": sum(event["send_attempts"] for event in rows[name]["events"]),
            "llm": rows[name]["counters"]["llm"],
        }

    _assert_single_route(rows["formal_calendar"], expected_command="日程", expected_args=("14", "2"))
    assert rows["formal_calendar"]["counters"]["calendar_contexts"] == [
        {
            "platform": "aiocqhttp",
            "actor": "local-user",
            "private": True,
            "conversation": "local-platform:FriendMessage:local-session",
            "parameters": {"horizon": "14", "page": "2"},
        },
    ]
    assert len(rows["formal_help"]["counters"]["runtime"]) == 1
    assert rows["formal_help"]["counters"]["llm"] == 0
    assert len(rows["formal_help"]["events"][0]["sent"]) == 1
    assert rows["formal_help"]["counters"]["runtime"][0]["command"] == "帮助"
    assert rows["llm_positive_control"]["counters"]["llm"] == 1
    assert rows["ordinary_group"]["counters"]["runtime"] == []
    assert rows["ordinary_group"]["counters"]["queries"] == 0
    assert rows["ordinary_group"]["counters"]["llm"] == 0
    assert rows["deer_event"]["counters"]["queries"] == 0
    assert rows["deer_event"]["counters"]["runtime"] == []
    assert rows["plugin_disabled"]["counters"]["queries"] == 0
    assert rows["plugin_disabled"]["counters"]["runtime"] == []

    if mode == "baseline":
        for key in ("typo_calendar", "typo_help"):
            assert rows[key]["counters"]["runtime"] == [], rows[key]
            assert rows[key]["counters"]["queries"] == 0, rows[key]
            assert rows[key]["counters"]["llm"] == 1, rows[key]
        assert rows["formal_concurrent_duplicate"]["counters"]["queries"] == 2
        assert sum(len(event["sent"]) for event in rows["formal_concurrent_duplicate"]["events"]) == 2
        route = "C"
        reason = "A 缺少公开跨插件发现/注册/卸载契约；原 NIKKE 精确命令入口不匹配错拼。B 单次入口虽可打通，但固定宿主未提供可依赖的平台重投窗口证据，基线同消息 ID 并发造成两次查询和两次回复，未达到自动执行门槛。"
    else:
        _assert_single_route(rows["typo_calendar"], expected_command="日程", expected_args=("14", "2"))
        _assert_single_route(rows["typo_help"], expected_command="帮助", expected_args=("", ""))
        _assert_single_route(rows["directed_group_typo"], expected_command="日程", expected_args=("14", "2"))
        assert rows["typo_calendar"]["counters"]["calendar_contexts"] == rows["formal_calendar"]["counters"]["calendar_contexts"]
        assert rows["typo_calendar"]["counters"]["runtime"][0]["actor"] == rows["formal_calendar"]["counters"]["runtime"][0]["actor"]
        assert rows["typo_calendar"]["counters"]["runtime"][0]["conversation"] == rows["formal_calendar"]["counters"]["runtime"][0]["conversation"]
        assert rows["correction_disabled"]["counters"]["runtime"] == []
        assert rows["correction_disabled"]["counters"]["queries"] == 0
        assert rows["correction_disabled"]["counters"]["llm"] == 1
        assert rows["typo_concurrent_duplicate"]["counters"]["queries"] == 2
        assert sum(len(event["sent"]) for event in rows["typo_concurrent_duplicate"]["events"]) == 2
        assert rows["typo_unknown_send"]["counters"]["queries"] == 2
        assert sum(event["send_attempts"] for event in rows["typo_unknown_send"]["events"]) == 2
        route = "C"
        reason = "B PoC 的精确错拼别名能复用目标解析与业务入口，但同一消息 ID 并发仍触发两次业务和两次回复；模拟发送结果不明后的重复投递再次触发两次业务/发送。缺少可靠重投窗口证据，B 不满足门禁，关闭自动接管。"

    return {
        "mode": mode,
        "astrbot_version": "4.28.0",
        "nikke_sha": NIKKE_SHA,
        "selected_route": route,
        "reason": reason,
        "plugin_load_order": "未测：探针将固定 NIKKE handler 装入隔离 registry；未启动 AstrBot 插件管理器或同时加载 Calender 插件",
        "b_poc_diff": patch_diff,
        "scenarios": rows,
        "boundary": {
            "dispatcher": "AstrBot 4.28.0 的真实 PipelineScheduler、WakingCheckStage、ProcessStage、StarRequestSubStage、RespondStage",
            "target_entry": "固定提交导出的 NikkePlugin.nikke 与 NikkeCommandRuntime.nikke；日程使用真实 CalendarCommandHandler",
            "replaced": ["本地消息平台事件与发送端", "LLM Agent 子阶段", "日程只读快照数据", "日程图片渲染器", "会话临时存储", "不在本卡验证的语音应用下游"],
            "not_run": ["完整 AstrBot 进程/插件管理器启动", "真实 NapCat/QQ 事件", "真实发送结果与平台重投窗口", "生产网络与业务数据"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("baseline", "b-poc"), required=True)
    args = parser.parse_args()
    result = asyncio.run(run_matrix(args.mode))
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
