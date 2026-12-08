"""验证只读灰度入口的唯一查询、发送与失败关闭。"""

import asyncio
import time
import unittest
from types import SimpleNamespace

from tests.host_stub import HostStub, StubEvent


class ReadonlyEvent(StubEvent):
    def __init__(self, text, *, message_id="7", segments=None, **kwargs):
        super().__init__(text, message_id=message_id, **kwargs)
        self.message_obj.raw_message = {
            "post_type": "message",
            "time": int(time.time()),
            "message_id": message_id,
            "message": segments if segments is not None else [{"type": "text", "data": {"text": text}}],
        }
        self.stopped = False
        self.fail_send = False

    def stop_event(self):
        self.stopped = True

    async def send(self, result):
        self.sent_results.append(result)
        if self.fail_send:
            raise TimeoutError


class ReadonlyHostTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.host = HostStub()
        await self.host.load({
            "readonly_scope": "stub-platform|stub-bot|user-1|group-1",
            "readonly_retry_window_s": 5,
            "dialogue_enabled": False,
        })
        self.plugin = self.host.instance
        self.plugin._readonly._accept_after = int(time.time())
        self.calls = []
        self.providers = []
        self.plugin._readonly._host = SimpleNamespace(get_all_stars=lambda: self.providers)

    async def asyncTearDown(self):
        await self.host.unload()

    def expose(self, name, capabilities, *, version=1):
        async def query(event, capability, args):
            self.calls.append((capability, args))
            await asyncio.sleep(0)
            return "查询结果"

        self.providers.append(SimpleNamespace(
            name=name, activated=True,
            star_cls=SimpleNamespace(
                get_arcana_readonly_v1=lambda: (version, frozenset(capabilities), query),
            ),
        ))

    async def run_handler(self, event):
        return [result async for result in self.plugin.on_message(event)]

    async def test_concurrent_duplicate_and_unknown_send(self):
        self.expose("astrbot_plugin_nikke", {"nikke.calendar"})
        first = ReadonlyEvent("/尼基日程 14 002")
        first.fail_send = True
        second = ReadonlyEvent("／尼基日程 14 002")
        await asyncio.gather(self.run_handler(first), self.run_handler(second))
        # 提供方卸载后，已经接管过的消息仍禁止重发或触发模型。
        self.providers.clear()
        third = ReadonlyEvent("/尼基日程 14 002")
        await self.run_handler(third)
        self.assertEqual(self.calls, [("nikke.calendar", ("14", "002"))])
        self.assertEqual(sum(len(e.sent_results) for e in (first, second, third)), 1)
        self.assertTrue(all(e.stopped and e.call_llm for e in (first, second, third)))

    async def test_calendar_scope_and_unsafe_events(self):
        self.expose("astrbot_plugin_checkin_calendar", {"checkin.query"})
        good = ReadonlyEvent("查我的打卡月历 2026-12")
        await self.run_handler(good)
        self.assertEqual(self.calls, [("checkin.query", ("month", "2026-12"))])
        self.assertEqual(len(good.sent_results), 1)
        status = ReadonlyEvent("查询打卡状态", message_id="8")
        month = ReadonlyEvent("查询打卡月历 2026-12", message_id="9")
        for event in (status, month):
            await self.run_handler(event)
            self.assertEqual(len(event.sent_results), 1)
        self.assertEqual(self.calls[1:], [
            ("checkin.query", ("status",)), ("checkin.query", ("month", "2026-12")),
        ])
        stale = ReadonlyEvent("查我的打卡状态", message_id="10")
        stale.message_obj.raw_message["time"] -= 100
        events = (
            stale,
            ReadonlyEvent("查我的打卡月历 2026-99", message_id="11"),
            ReadonlyEvent("查我的打卡状态", message_id="12", user_id="someone-else"),
            ReadonlyEvent("查我的打卡状态", message_id="13", private=False, group_id="group-1", targeted=True),
            ReadonlyEvent("查我的打卡状态", message_id="14", segments=[{"type": "reply"}]),
            ReadonlyEvent("🦌 状态", message_id="15"),
            ReadonlyEvent("查询他人的打卡状态", message_id="16"),
            ReadonlyEvent("查询打卡状态", message_id="17", private=False, group_id="group-1", targeted=True),
        )
        for event in events:
            with self.subTest(event=event.message_obj.message_id):
                await self.run_handler(event)
                self.assertFalse(event.stopped)
                self.assertFalse(event.sent_results)
        self.assertEqual(len(self.calls), 3)

    async def test_mismatch_and_formal_command_pass(self):
        self.expose("astrbot_plugin_nikke", {"nikke.help"}, version=2)
        event = ReadonlyEvent("/尼基帮助")
        await self.run_handler(event)
        self.assertFalse(event.stopped)
        self.providers.clear()
        self.expose("astrbot_plugin_nikke", {"nikke.help"})
        formal = ReadonlyEvent("/妮姬 帮助")
        await self.run_handler(formal)
        self.assertFalse(formal.stopped)
        self.assertEqual(self.calls, [])

    async def test_readonly_pilot_preserves_existing_dialogue(self):
        event = ReadonlyEvent("早安")
        self.assertEqual(await self.run_handler(event), [])
        self.assertFalse(event.call_llm)
        self.assertFalse(event.stopped)
