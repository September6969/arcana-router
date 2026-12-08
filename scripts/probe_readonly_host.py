"""在隔离的 AstrBot 进程中复验跨插件查询，不连接平台。"""

import argparse
import asyncio
import hashlib
import inspect
import json
import math
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from unittest.mock import patch

from astrbot.core import sp
from astrbot.core.pipeline.context import PipelineContext
from astrbot.core.pipeline.process_stage.stage import ProcessStage
from astrbot.core.pipeline.process_stage.method.star_request import StarRequestSubStage
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.pipeline.waking_check.stage import WakingCheckStage
from astrbot.core.star.context import Context
from astrbot.core.star.star import StarMetadata, star_map, star_registry

from arcana_router_lite.main import Main
from arcana_router_lite.scripts.benchmark import _linux_cgroup_info, _linux_memory_info, _process_memory_info
from arcana_router_lite.tests.route_probe.host_runner import create_local_event
from astrbot_plugin_checkin_calendar.main import CheckinCalendarPlugin
from astrbot_plugin_checkin_calendar.store import MonthSnapshot
from astrbot_plugin_nikke.features.calendar.application import CalendarApplication, CalendarScheduleSnapshot
from astrbot_plugin_nikke.main import NikkePlugin


def register(plugin, name, handler_names):
    from astrbot.core.star.star_handler import star_handlers_registry

    module = type(plugin).__module__
    metadata = StarMetadata(name=name, star_cls=plugin, star_cls_type=type(plugin))
    star_map[module] = metadata
    star_registry.append(metadata)
    selected = []
    for handler in star_handlers_registry._handlers:
        if handler.handler_module_path == module and handler.handler_name in handler_names:
            handler.handler = getattr(plugin, handler.handler_name)
            selected.append(handler)
    assert len(selected) == len(handler_names), (name, handler_names, selected)
    return metadata, selected


def process_tree():
    processes = []
    for status in Path("/proc").glob("[0-9]*/status"):
        try:
            fields = dict(row.split(":", 1) for row in status.read_text(encoding="utf-8").splitlines() if ":" in row)
            processes.append({
                "pid": int(status.parent.name), "ppid": int(fields["PPid"].strip()),
                "name": fields["Name"].strip(), "rss_kib": int(fields.get("VmRSS", "0").split()[0]),
            })
        except (OSError, UnicodeError, ValueError, KeyError):
            continue
    return sorted(processes, key=lambda row: row["pid"])


class CalendarBenchmark:
    """以同一份真实月历模板提供两次离线截图负载。"""

    def __init__(self, output):
        from astrbot_plugin_checkin_calendar.presentation import payload
        from astrbot_plugin_checkin_calendar.rendering import CalendarRenderer

        now = datetime(2026, 12, 8, tzinfo=ZoneInfo("Asia/Shanghai")).date()
        snapshot = MonthSnapshot("2026-12", {1: 2, 4: 1, 7: 3}, 6, 3)
        self._data = payload(snapshot, "渲染验收", now, "Asia/Shanghai")
        plugin_root = Path(inspect.getfile(CheckinCalendarPlugin)).parent
        self._template = (plugin_root / "templates/calendar.html").read_text(encoding="utf-8")
        self._renderer = CalendarRenderer(output)
        self.results = []

    async def run(self):
        from PIL import Image

        started = time.perf_counter()
        path = Path(await asyncio.wait_for(
            self._renderer.render(self._template, self._data, {"compact_png": True}), timeout=30,
        ))
        with Image.open(path) as image:
            assert image.format == "PNG" and image.width >= 600 and image.height >= 300
            dimensions = list(image.size)
            image.verify()
        self.results.append({
            "duration_ms": (time.perf_counter() - started) * 1000, "bytes": path.stat().st_size,
            "dimensions": dimensions, "process_tree": process_tree(),
        })

    async def close(self):
        await self._renderer.close()


async def run(args):
    config = {
        "wake_prefix": ["/"],
        "admins_id": ["local-user"],
        "plugin_set": ["arcana_router_lite", "astrbot_plugin_nikke", "astrbot_plugin_checkin_calendar"],
        "disable_builtin_commands": False,
        "provider_settings": {"enable": True, "prompt_prefix": "", "identifier": "probe", "wake_prefix": ""},
        "platform_settings": {
            "no_permission_reply": True, "friend_message_needs_wake_prefix": False,
            "ignore_bot_self_message": False, "ignore_at_all": False, "unique_session": False,
            "reply_with_mention": False, "reply_with_quote": False,
            "segmented_reply": {
                "enable": False, "only_llm_result": False, "interval": "1,2",
                "interval_method": "random", "log_base": 2.0,
            },
        },
    }
    context_args = {"astrbot_config": config, "plugin_manager": None, "astrbot_config_id": "readonly-probe"}
    if "db_helper" in inspect.signature(PipelineContext).parameters:
        context_args["db_helper"] = None
    context = PipelineContext(**context_args)
    waking = WakingCheckStage()
    await waking.initialize(context)
    recorder = getattr(waking, "_umo_auto_name_recorder", None)
    if recorder is not None:
        recorder.schedule = lambda _event: None
    process = ProcessStage()
    process.ctx = context
    process.config = config
    process.plugin_manager = None
    process.star_request_sub_stage = StarRequestSubStage()
    await process.star_request_sub_stage.initialize(context)
    counters = {"llm": 0, "calendar": 0, "nikke_schedule": 0}

    class LocalLLM:
        async def process(self, _event):
            counters["llm"] += 1
            if False:
                yield None

    process.agent_sub_stage = LocalLLM()
    respond = RespondStage()
    await respond.initialize(context)
    scheduler = PipelineScheduler(context)
    scheduler.stages = [waking, process, respond]

    class ObservedSchedule(CalendarApplication):
        def query_schedule(self, horizon):
            counters["nikke_schedule"] += 1
            return CalendarScheduleSnapshot(
                context=SimpleNamespace(
                    now=datetime.now(timezone.utc), events=(), freshness="FRESH",
                    coverage="COMPLETE", source_health={},
                ),
                horizon_days=int(horizon or 7), has_snapshot=True, activity_count=0,
                data_quality="FIXTURE", last_updated_at=None, sync_warning="",
            )

    host = Context.__new__(Context)
    # 隔离验收保留真实处理器，跳过外部同步和定时推送。
    with patch("astrbot_plugin_nikke.adapters.astrbot.runtime.AstrBotRuntimeAdapter.start"):
        nikke = NikkePlugin(host, {"arcana_readonly": True})
    # 数据目录属于隔离进程，使用固定日程快照。
    nikke.services.calendar_application = ObservedSchedule(None)
    calls = []
    original_query = nikke._query_arcana_readonly

    async def observed_query(message, capability, parameters):
        calls.append((message, capability, parameters))
        return await original_query(message, capability, parameters)

    nikke._query_arcana_readonly = observed_query
    calendar = CheckinCalendarPlugin.__new__(CheckinCalendarPlugin)
    calendar._arcana_readonly = True
    calendar._arcana_query_lock = asyncio.Lock()

    def calendar_contract():
        counters["calendar"] += 1
        raise AssertionError("Router 不得访问月历服务")

    calendar.get_arcana_readonly_v1 = calendar_contract
    settings = {
        "readonly_scope": "local-platform|local-bot|local-user|local-group",
        "readonly_retry_window_s": 10,
    }
    if args.model_dir and args.index_dir:
        settings.update(semantic_mode="auto", semantic_model_dir=args.model_dir, semantic_index_dir=args.index_dir)
    arcana = None if args.bench == "baseline" else Main(host, settings)
    if arcana is not None:
        await arcana.initialize()
    await asyncio.sleep(1.1)
    handler_names = {"on_message"} if args.bench else {"on_message", "preview"}
    arcana_handlers = [] if arcana is None else register(arcana, "arcana_router_lite", handler_names)[1]
    nikke_meta, nikke_handlers = register(nikke, "astrbot_plugin_nikke", {"nikke"})
    calendar_meta, calendar_handlers = register(calendar, "astrbot_plugin_checkin_calendar", {"checkin"})
    from astrbot.core.star.star_handler import star_handlers_registry
    star_handlers_registry._handlers = nikke_handlers + calendar_handlers + arcana_handlers
    star_handlers_registry.star_handlers_map = {
        handler.handler_full_name: handler for handler in star_handlers_registry._handlers
    }

    async def empty_session(**_kwargs):
        return {}

    sp.get_async = empty_session

    def event(text, tag, *, group=False, mention=False, failure=False):
        message = create_local_event(
            text, scene="group" if group else "private", message_id=tag,
            mention=mention, send_unknown=failure,
        )
        message.message_obj.raw_message = {
            "post_type": "message", "time": int(time.time()), "message_id": tag,
            "message": [{"type": "text", "data": {"text": text}}],
        }
        return message

    if args.bench:
        from astrbot.core import logger

        logger.setLevel("CRITICAL")
        handler_times = []
        if arcana is not None:
            original = arcana_handlers[0].handler

            async def measured(message):
                start = time.perf_counter_ns()
                try:
                    async for response in original(message):
                        yield response
                finally:
                    handler_times.append(time.perf_counter_ns() - start)

            arcana_handlers[0].handler = measured
        pipeline = []
        replies = 0
        renders = []
        with tempfile.TemporaryDirectory(prefix="arcana-host-bench-") as temporary:
            browser = CalendarBenchmark(temporary) if args.render else None
            rendering = None
            try:
                for n in range(args.samples + 20):
                    if browser is not None and n in (20, 20 + args.samples // 2):
                        if rendering is not None:
                            await rendering
                        rendering = asyncio.create_task(browser.run())
                    message = event("早安" if n % 4 == 0 else "随便说一句用于基准", str(n))
                    message.message_obj.sender.user_id = f"bench-{n}"
                    message.session_id = f"bench-{n}"
                    start = time.perf_counter_ns()
                    await scheduler.execute(message)
                    if n >= 20:
                        pipeline.append(time.perf_counter_ns() - start)
                        replies += len(message.outbound)
                    if browser is not None:
                        await asyncio.sleep(0.003)
                if rendering is not None:
                    await rendering
                    renders = browser.results
                    assert len(renders) == 2
                snapshot = _process_memory_info()
                tree = process_tree()
            finally:
                if rendering is not None and not rendering.done():
                    rendering.cancel()
                    await asyncio.gather(rendering, return_exceptions=True)
                if browser is not None:
                    await browser.close()
        if arcana is not None:
            assert len(handler_times) == args.samples + 20
        expected = sum(n % 4 == 0 for n in range(20, args.samples + 20))
        assert replies == (expected if arcana is not None else 0), (replies, expected)
        if arcana is not None:
            await arcana.terminate()
        latency = lambda values: (sorted(values)[math.ceil(len(values) * 0.95) - 1] / 1e6) if values else None
        print(json.dumps({
            "mode": args.bench, "samples": len(pipeline), "replies": replies,
            "pipeline_p95_ms": latency(pipeline), "arcana_handler_p95_ms": latency(handler_times[20:]),
            "process": snapshot, "cgroup": _linux_cgroup_info(), "physical": _linux_memory_info(),
            "calendar_renders": renders, "process_tree": tree,
        }))
        return

    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "calendar.sqlite3"
        from astrbot_plugin_checkin_calendar.config import PluginSettings
        from astrbot_plugin_checkin_calendar.runtime import PluginRuntime
        from PIL import Image

        calendar.runtime = PluginRuntime(Path(root), PluginSettings.from_mapping({}))
        identity = json.dumps(["local-platform", "local-bot", "local-user"], ensure_ascii=False)
        now = calendar.runtime.now()
        month = now.strftime("%Y-%m")
        def total():
            return calendar.runtime.store.month(identity, month).total

        def database_snapshot():
            with closing(sqlite3.connect(path)) as db:
                return list(db.iterdump())

        for tag, command, expected in [("101", "🦌", 1), ("102", "🦌 月历", 1), ("103", "🦌 撤销", 0)]:
            before = database_snapshot()
            message = event(command, tag)
            sent = []
            send = message.send
            async def capture(chain):
                sent.extend(chain.chain)
                await send(chain)
            message.send = capture
            await scheduler.execute(message)
            assert len(message.outbound) == 1 and total() == expected, (command, message.outbound)
            paths = [item.file for item in sent if type(item).__name__ == "Image"]
            assert len(paths) == 1, (command, sent)
            with Image.open(str(paths[0]).removeprefix("file://")) as png:
                assert png.format == "PNG"
                png.verify()
            if command == "🦌 月历":
                assert database_snapshot() == before
            assert not calls and counters["calendar"] == 0
        preview = event("/arcana试判 查询打卡状态", "12")
        await scheduler.execute(preview)
        assert len(preview.outbound) == 1 and not calls
        a = event("/尼基日程 14 001", "3", failure=True)
        b = event("/尼基日程 14 001", "3")
        await asyncio.gather(scheduler.execute(a), scheduler.execute(b))
        assert a.send_attempts + b.send_attempts == 1 and counters["nikke_schedule"] == 1, (
            a.send_attempts, b.send_attempts, counters, arcana._diagnostics.snapshot(),
        )
        assert a.call_llm and b.call_llm and counters["llm"] == 0
        schedule = event("/尼基日程 14 001", "9")
        await scheduler.execute(schedule)
        assert len(schedule.outbound) == 1 and "未来 14 天" in schedule.outbound[0]
        assert schedule.call_llm and counters["nikke_schedule"] == 2 and counters["llm"] == 0
        help_alias = event("/尼基帮助", "4")
        help_formal = event("/妮姬 帮助", "5")
        checkin_formal = event("🦌 帮助", "6")
        prior = len(calls)
        for message in (help_alias, help_formal, checkin_formal):
            await scheduler.execute(message)
            assert len(message.outbound) == 1, vars(message)
        assert calls[prior:] == [(help_alias, "nikke.help", ())]
        assert help_alias.outbound == help_formal.outbound
        group = event("查我的打卡状态", "7", group=True, mention=True)
        await scheduler.execute(group)
        assert not group.outbound and counters["calendar"] == 0
        # 记录真实业务入口及其收到的身份，执行原处理函数。
        seen_handlers = []
        for attr in ("announcement", "guide", "raid", "solo_raid", "cdk", "calc_tools", "favorite_grid",
                     "portal", "character", "profile", "account", "daily", "growth", "info_feeds"):
            handler = getattr(nikke.handlers, attr)
            original = handler.handle
            async def observe(ctx, entry=attr, target=original):
                seen_handlers.append((entry, ctx))
                return await target(ctx)
            handler.handle = observe
        cases = [
            ("卡池", "pool", (), "info_feeds"), ("公告", "announcement", (), "announcement"),
            ("攻略", "guide", (), "guide"), ("联盟突袭", "raid", (), "raid"),
            ("单人突袭 我的", "solo_raid", ("我的",), "solo_raid"),
            ("兑换码", "cdk_available", (), "cdk"), ("愿望单", "wishlist", (), "calc_tools"),
            ("本命榜", "favorite_board", (), "favorite_grid"), ("大厅", "portal", ("hall",), "portal"),
            ("练度 红莲", "roster", ("红莲",), "character"), ("同步器", "synchro", (), "calc_tools"),
            ("我的", "me", ("me",), "profile"), ("账号", "me", ("account",), "account"),
            ("签到状态", "checkin_status", (), "daily"), ("养成历史", "growth", (), "growth"),
        ]
        for idx, (cmd, capability, parameters, entry) in enumerate(cases):
            directed = capability in {"roster", "checkin_status", "me"}
            message = event("/尼基" + cmd, str(200 + idx), group=directed, mention=directed)
            count, handled = len(calls), len(seen_handlers)
            await scheduler.execute(message)
            assert calls[count:] == [(message, "nikke." + capability, parameters)], cmd
            assert len(seen_handlers) == handled + 1, cmd
            actual, ctx = seen_handlers[-1]
            assert (actual, ctx.actor_id, ctx.conversation_id) == (entry, message.get_sender_id(), message.unified_msg_origin)
            assert message.outbound and ctx.is_private_chat != directed, (cmd, message.outbound)
        assert len({cap for _, cap, _ in calls}) == 16 and not counters["calendar"]
        if args.model_dir:
            for _ in range(50):
                if arcana._semantic.status == "ready":
                    break
                await asyncio.sleep(0.1)
            assert arcana._semantic.status == "ready", arcana._semantic.status
            semantic = event("忙完这一天我精疲力竭", "10")
            await scheduler.execute(semantic)
            assert len(semantic.outbound) == 1 and semantic.call_llm
            blocked = event("我累到感觉胸口发紧", "11")
            await scheduler.execute(blocked)
            assert not blocked.outbound
        if args.model_dir:
            for tag, query, cap, parameters, directed in [
                ("330", "现在有什么卡池", "nikke.pool", (), False),
                ("331", "查一下红莲：暗影的练度", "nikke.roster", ("红莲：暗影",), True),
            ]:
                message = event(query, tag, group=directed, mention=directed)
                prior = len(calls)
                await scheduler.execute(message)
                assert calls[prior:] == [(message, cap, parameters)] and message.outbound, query
        plain_group = event("现在有什么卡池", "332", group=True)
        prior = len(calls)
        await scheduler.execute(plain_group)
        assert len(calls) == prior and not plain_group.outbound
        nikke_meta.activated = False
        assert not arcana._readonly.available_capabilities()
        missing = event("/尼基帮助", "333")
        await scheduler.execute(missing)
        assert len(calls) == prior and not missing.outbound
        nikke_meta.activated = True
        assert len(arcana._readonly.available_capabilities()) == 16
        await calendar.terminate()
        calendar_meta.activated = False
        disabled = event("查我的打卡状态", "8")
        await scheduler.execute(disabled)
        assert not disabled.outbound and counters["calendar"] == 0
    await arcana.terminate()
    await nikke.terminate()
    print(json.dumps({
        "calendar_queries": counters["calendar"], "calendar_query_db_unchanged": True, "verified_nikke_capabilities": 16,
        "native_add_query_undo_png": True, "schedule_query_count_under_duplicate": 1,
        "send_attempts_under_duplicate": a.send_attempts + b.send_attempts,
        "positive_schedule_replies": len(schedule.outbound),
        "formal_nikke_help_and_calendar_help": True, "group_calendar_query_blocked": True,
        "unloaded_provider_blocked": True, "test_transport": "local_spy",
        "admin_preview_without_business_calls": True,
        "semantic_positive_and_guard": bool(args.model_dir),
    }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench", choices=("baseline", "lite"))
    parser.add_argument("--samples", type=int, default=1000)
    parser.add_argument("--render", action="store_true", help="共载两次真实月历渲染。")
    parser.add_argument("--model-dir")
    parser.add_argument("--index-dir")
    arguments = parser.parse_args()
    if bool(arguments.model_dir) != bool(arguments.index_dir) or arguments.samples < 1:
        parser.error("模型和索引路径须同时提供，且样本数必须为正")
    if arguments.render and (not arguments.bench or arguments.samples < 2):
        parser.error("渲染对照需要至少两条短消息的宿主基准")
    asyncio.run(run(arguments))
