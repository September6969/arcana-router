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
from astrbot_plugin_checkin_calendar.store import CalendarStore, MonthSnapshot
from astrbot_plugin_nikke.adapters.astrbot.command_runtime import NikkeCommandRuntime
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

    class ObservedStore(CalendarStore):
        def readonly_snapshot(self, *args, **kwargs):
            counters["calendar"] += 1
            return super().readonly_snapshot(*args, **kwargs)

    async def no_close():
        pass

    nikke = NikkePlugin.__new__(NikkePlugin)
    nikke._arcana_readonly = True
    nikke.handlers = SimpleNamespace(arena=None)
    nikke.services = SimpleNamespace(calendar_application=ObservedSchedule(None))
    nikke._command_runtime = NikkeCommandRuntime(adapters=None, handlers=nikke.handlers)
    nikke.config = {}
    calendar = CheckinCalendarPlugin.__new__(CheckinCalendarPlugin)
    calendar._arcana_readonly = True
    calendar._arcana_query_lock = asyncio.Lock()
    calendar.timezone = ZoneInfo("Asia/Shanghai")
    calendar.timezone_name = calendar.timezone.key
    calendar.calendar_renderer = SimpleNamespace(close=no_close)
    host = Context.__new__(Context)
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
    _, nikke_handlers = register(nikke, "astrbot_plugin_nikke", {"nikke"})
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
        calendar.store = ObservedStore(path)
        calendar.runtime = SimpleNamespace(
            store=calendar.store, settings=SimpleNamespace(timezone=calendar.timezone),
            now=lambda: datetime.now(calendar.timezone), close=no_close,
        )
        now = datetime.now(calendar.timezone)
        actor = json.dumps(["local-platform", "local-bot", "local-user"], ensure_ascii=False)
        calendar.store.change(actor, "fixture", "add", now)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        month = event("查我的打卡月历", "1")
        status = event("查我的打卡状态", "2")
        for message in (month, status):
            await scheduler.execute(message)
            assert len(message.outbound) == 1 and message.call_llm and message.is_stopped(), vars(message)
        assert "当天 1 次" in status.outbound[0]
        assert counters["calendar"] == 2
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
        preview = event("/arcana试判 查询打卡状态", "12")
        await scheduler.execute(preview)
        assert len(preview.outbound) == 1 and "checkin.query" in preview.outbound[0]
        assert counters["calendar"] == 2 and hashlib.sha256(path.read_bytes()).hexdigest() == before
        assert sorted(p.name for p in path.parent.iterdir()) == [path.name]
        with closing(calendar.store._connect_readonly()) as connection:
            try:
                connection.execute("DELETE FROM entries")
            except sqlite3.OperationalError as error:
                assert error.sqlite_errorcode == sqlite3.SQLITE_READONLY
            else:
                raise AssertionError("只读连接接受了写入")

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
        for message in (help_alias, help_formal, checkin_formal):
            await scheduler.execute(message)
            assert len(message.outbound) == 1, vars(message)
        assert help_alias.outbound == help_formal.outbound
        group = event("查我的打卡状态", "7", group=True, mention=True)
        await scheduler.execute(group)
        assert not group.outbound and counters["calendar"] == 2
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
        await calendar.terminate()
        calendar_meta.activated = False
        disabled = event("查我的打卡状态", "8")
        await scheduler.execute(disabled)
        assert not disabled.outbound and counters["calendar"] == 2
    await arcana.terminate()
    print(json.dumps({
        "calendar_queries": counters["calendar"], "calendar_db_unchanged": True,
        "readonly_delete_rejected": True, "schedule_query_count_under_duplicate": 1,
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
