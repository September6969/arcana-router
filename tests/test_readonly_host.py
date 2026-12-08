"""验证只读灰度入口的唯一查询、发送与失败关闭。"""

import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch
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

    async def test_nikke_expanded_readonly_and_unsafe_events(self):
        self.expose("astrbot_plugin_nikke", {
            "nikke.calendar", "nikke.pool", "nikke.announcement", "nikke.guide", "nikke.raid",
            "nikke.solo_raid", "nikke.cdk_available", "nikke.wishlist",
            "nikke.favorite_board", "nikke.portal", "nikke.roster",
            "nikke.synchro", "nikke.me", "nikke.checkin_status", "nikke.growth",
        })
        cases = [
            ("/尼基卡池 皮肤", "8", False, ("nikke.pool", ("皮肤",))),
            ("/尼基公告", "9", False, ("nikke.announcement", ())),
            ("/尼基攻略 竞技场 2", "10", False, ("nikke.guide", ("竞技场", "2"))),
            ("/尼基突袭", "11", False, ("nikke.raid", ())),
            ("/尼基单人突袭 我的", "12", False, ("nikke.solo_raid", ("我的",))),
            ("/尼基兑换码", "13", False, ("nikke.cdk_available", ())),
            ("/尼基愿望单 均衡", "14", False, ("nikke.wishlist", ("均衡",))),
            ("/尼基本命榜", "15", False, ("nikke.favorite_board", ())),
            ("/尼基工作台", "16", False, ("nikke.portal", ("workspace",))),
            ("/尼基练度 红莲", "17", True, ("nikke.roster", ("红莲",))),
            ("/尼基同步器 可升", "18", True, ("nikke.synchro", ("可升",))),
            ("/尼基我的", "19", True, ("nikke.me", ("me",))),
            ("/尼基签到状态", "20", True, ("nikke.checkin_status", ())),
            ("/尼基养成历史", "21", True, ("nikke.growth", ())),
            ("/妮姬日程14", "22", True, ("nikke.calendar", ("14",))),
            ("/妮姬练度红莲", "23", True, ("nikke.roster", ("红莲",))),
            ("/nikke卡池皮肤", "24", False, ("nikke.pool", ("皮肤",))),
            ("#妮姬我的", "25", True, ("nikke.me", ("me",))),
            ("/妮姬同步器可升", "26", False, ("nikke.synchro", ("可升",))),
        ]
        for text, mid, group, expected in cases:
            event = ReadonlyEvent(
                text, message_id=mid,
                private=not group, group_id="group-1" if group else "", targeted=True,
            )
            await self.run_handler(event)
            self.assertEqual(len(event.sent_results), 1, text)
            self.assertTrue(event.stopped, text)
            self.assertEqual(self.calls[-1], expected, text)

        stale = ReadonlyEvent("/尼基公告", message_id="30")
        stale.message_obj.raw_message["time"] -= 100
        unsafe = (
            stale,
            ReadonlyEvent("/尼基公告", message_id="31", user_id="someone-else"),
            ReadonlyEvent("/尼基公告", message_id="32", segments=[{"type": "reply"}]),
            ReadonlyEvent("🦌 状态", message_id="33"),
            ReadonlyEvent("查我的打卡状态", message_id="34"),
            ReadonlyEvent("/尼基日常", message_id="35"),
            ReadonlyEvent("/尼基练度", message_id="36", private=False, group_id="group-1", targeted=False),
        )
        before_calls = len(self.calls)
        for event in unsafe:
            with self.subTest(event=event.message_obj.message_id):
                await self.run_handler(event)
                self.assertFalse(event.stopped)
                self.assertFalse(event.sent_results)
        self.assertEqual(len(self.calls), before_calls)

    async def test_admin_status_and_help(self):
        self.expose("astrbot_plugin_nikke", {"nikke.calendar", "nikke.roster"})
        admin_event = ReadonlyEvent("/arcana状态", admin=True)
        status_replies = [r async for r in self.plugin.status(admin_event)]
        self.assertEqual(len(status_replies), 1)
        self.assertIn("已连接 NIKKE 只读能力（2）", status_replies[0].text)
        help_replies = [r async for r in self.plugin.help(admin_event)]
        self.assertEqual(len(help_replies), 1)
        self.assertIn("同步器", help_replies[0].text)

    async def test_reload_and_contract_validation(self):
        self.expose("astrbot_plugin_nikke", {"nikke.help", "foreign.write"})
        router = self.plugin._readonly
        self.assertEqual(router.available_capabilities(), {"nikke.help"})
        star = self.providers[0].star_cls
        query = AsyncMock(return_value=None)
        for value in [(True, frozenset({"nikke.help"}), query),
                      (1, frozenset({"nikke.help"}), None), None]:
            star.get_arcana_readonly_v1 = lambda: value
            self.assertFalse(router.available_capabilities())
        def broken():
            raise RuntimeError
        star.get_arcana_readonly_v1 = broken
        self.assertFalse(router.available_capabilities())
        star.get_arcana_readonly_v1 = lambda: (1, frozenset({"nikke.help"}), query)
        self.providers.append(self.providers[0])
        self.assertFalse(router.available_capabilities())
        self.providers.pop()
        event = ReadonlyEvent("/尼基帮助")
        await self.run_handler(event)
        query.assert_awaited_once_with(event, "nikke.help", ())
        self.assertFalse(event.sent_results)
        self.assertEqual(self.plugin._diagnostics.snapshot()["policy.PERMISSION_DENIED"], 1)

    async def test_timeout_drains_and_partial_send_does_not_replay(self):
        self.expose("astrbot_plugin_nikke", {"nikke.help"})
        star = self.providers[0].star_cls
        started = asyncio.Event()
        async def delayed(*args):
            started.set()
            await asyncio.Event().wait()
        star.get_arcana_readonly_v1 = lambda: (1, frozenset({"nikke.help"}), delayed)
        module = type(self.plugin._readonly).__module__
        with patch(module + "._QUERY_TIMEOUT_S", 0.03):
            task = asyncio.create_task(self.run_handler(ReadonlyEvent("/尼基帮助")))
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.wait_for(self.plugin._readonly.close(), 1)
            await task
        self.assertEqual(self.plugin._diagnostics.snapshot()["dispatch.READONLY_QUERY_TIMEOUT"], 1)

    async def test_partial_image_send(self):
        self.expose("astrbot_plugin_nikke", {"nikke.help"})
        query = AsyncMock(return_value={"images": ["fixture.png"], "text": "文字"})
        self.providers[0].star_cls.get_arcana_readonly_v1 = lambda: (1, frozenset({"nikke.help"}), query)
        event = ReadonlyEvent("/尼基帮助")
        event.image_result = lambda path: path
        event.send = AsyncMock(side_effect=[None, OSError()])
        await self.run_handler(event)
        await self.run_handler(event)
        self.assertEqual(event.send.await_count, 2)
        self.assertEqual(query.await_count, 1)
        self.assertEqual(self.plugin._diagnostics.snapshot()["dispatch.READONLY_SEND_FAILED"], 1)

    async def test_scope_and_rule_skip_semantic(self):
        self.expose("astrbot_plugin_nikke", {"nikke.help"})
        model = SimpleNamespace(classify_detail=AsyncMock(return_value=None), close=AsyncMock())
        self.plugin._semantic = model
        for event in (ReadonlyEvent("/尼基帮助"), ReadonlyEvent("查询卡池", user_id="other"),
                      ReadonlyEvent("查询卡池", private=False, group_id="group-1", targeted=False)):
            await self.run_handler(event)
        model.classify_detail.assert_not_awaited()
        await self.run_handler(ReadonlyEvent("当前卡池有谁", message_id="16"))
        model.classify_detail.assert_awaited_once()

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
