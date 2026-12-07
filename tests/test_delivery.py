"""P10：验证 Lite 交付边界、宿主回退和本地副作用计数。"""

from __future__ import annotations

import ast
import asyncio
import unittest
from dataclasses import dataclass
from pathlib import Path

from tests.host_stub import HostStub, StubEvent


ROOT = Path(__file__).resolve().parents[1]


@dataclass
class DeliverySpies:
    """分开累计宿主 LLM 回退与插件可见副作用。"""

    llm_fallbacks: int = 0
    plugin_llm: int = 0
    business: int = 0
    writes: int = 0
    replies: int = 0
    llm_suppressions: int = 0


class _ReplySpyList(list):
    """只在宿主真正收集到事件结果时累计回复。"""

    def __init__(self, spies: DeliverySpies) -> None:
        super().__init__()
        self._spies = spies

    def append(self, value) -> None:
        self._spies.replies += 1
        super().append(value)


class DeliveryEvent(StubEvent):
    """在最小宿主事件上记录 LLM 抑制和回复交付。"""

    def __init__(self, text: str, spies: DeliverySpies, **kwargs) -> None:
        super().__init__(text, **kwargs)
        self._spies = spies
        self.sent_results = _ReplySpyList(spies)

    def should_call_llm(self, disabled: bool) -> None:
        if disabled:
            self._spies.llm_suppressions += 1
        super().should_call_llm(disabled)


class SideEffectContext:
    """提供可计数的副作用陷阱；Lite 不应访问任何方法。"""

    def __init__(self, spies: DeliverySpies) -> None:
        self._spies = spies

    def request_llm(self) -> None:
        self._spies.plugin_llm += 1
        raise AssertionError("Lite 路由不应请求插件内 LLM")

    def call_business(self) -> None:
        self._spies.business += 1
        raise AssertionError("Lite 路由不应调用业务插件")

    def write_data(self) -> None:
        self._spies.writes += 1
        raise AssertionError("Lite 路由不应写入业务数据")


class DeliveryHarness:
    """将入口替身、事件与四类调用计数集中在一处。"""

    def __init__(self) -> None:
        self.spies = DeliverySpies()
        self.host = HostStub(ROOT)

    async def load(self) -> None:
        await self.host.load({"conversation_cooldown_s": 0})
        self.host.instance.context = SideEffectContext(self.spies)

    def event(self, text: str, *, message_id: str, **kwargs) -> DeliveryEvent:
        return DeliveryEvent(text, self.spies, message_id=message_id, **kwargs)

    async def dispatch(self, event: DeliveryEvent):
        receipt = await self.host.dispatch(event)
        self.spies.llm_fallbacks += receipt.llm_calls
        return receipt

    async def unload(self) -> None:
        await self.host.unload()


class LiteDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.harness = DeliveryHarness()
        await self.harness.load()

    async def asyncTearDown(self) -> None:
        await self.harness.unload()

    def assert_no_plugin_side_effects(self) -> None:
        self.assertEqual(self.harness.spies.plugin_llm, 0)
        self.assertEqual(self.harness.spies.business, 0)
        self.assertEqual(self.harness.spies.writes, 0)

    def test_lite_has_no_model_dependency(self) -> None:
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertEqual(
            [line.strip() for line in requirements.splitlines() if line.strip() and not line.lstrip().startswith("#")],
            ['tzdata==2026.3; platform_system == "Windows"'],
        )
        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        imported_roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported_roots.add(node.module.split(".", 1)[0])
        self.assertFalse(
            imported_roots
            & {"openai", "torch", "transformers", "sentence_transformers", "onnxruntime"}
        )

    async def test_local_reply_has_zero_llm_business_and_write_calls(self) -> None:
        event = self.harness.event("早安", message_id="delivery-morning")

        receipt = await self.harness.dispatch(event)

        self.assertEqual(len(receipt.sent_texts), 1)
        self.assertEqual(self.harness.spies.replies, 1)
        self.assertEqual(self.harness.spies.llm_fallbacks, 0)
        self.assertEqual(self.harness.spies.llm_suppressions, 1)
        self.assert_no_plugin_side_effects()

    async def test_concurrent_duplicate_delivers_at_most_one_local_reply(self) -> None:
        first = self.harness.event("早安", message_id="delivery-duplicate")
        duplicate = self.harness.event("早安", message_id="delivery-duplicate")

        receipts = await asyncio.gather(
            self.harness.dispatch(first),
            self.harness.dispatch(duplicate),
        )

        self.assertEqual(sum(len(receipt.sent_texts) for receipt in receipts), 1)
        self.assertEqual(self.harness.spies.replies, 1)
        self.assertEqual(self.harness.spies.llm_fallbacks, 1)
        self.assertEqual(self.harness.spies.llm_suppressions, 1)
        self.assert_no_plugin_side_effects()

    async def test_handler_exception_has_no_side_effect_and_next_event_recovers(self) -> None:
        class BrokenEvent(DeliveryEvent):
            def get_message_str(self) -> str:
                raise RuntimeError("本地异常探针")

        broken = BrokenEvent("早安", self.harness.spies, message_id="delivery-error")
        with self.assertRaisesRegex(RuntimeError, "本地异常探针"):
            await self.harness.dispatch(broken)

        self.assertEqual(self.harness.spies.replies, 0)
        self.assertEqual(self.harness.spies.llm_fallbacks, 0)
        self.assert_no_plugin_side_effects()

        recovered = self.harness.event("早安", message_id="delivery-after-error")
        receipt = await self.harness.dispatch(recovered)
        self.assertEqual(len(receipt.sent_texts), 1)
        self.assertEqual(self.harness.spies.replies, 1)
        self.assertEqual(self.harness.spies.llm_fallbacks, 0)
        self.assert_no_plugin_side_effects()

    async def test_original_nikke_commands_pass_without_router_reply(self) -> None:
        for index, command in enumerate(("/妮姬 日程 14 2", "/妮姬 帮助")):
            with self.subTest(command=command):
                event = self.harness.event(command, message_id=f"delivery-command-{index}")
                receipt = await self.harness.dispatch(event)
                self.assertEqual(receipt.status, "PASS")
                self.assertEqual(receipt.sent_texts, ())

        self.assertEqual(self.harness.spies.replies, 0)
        self.assertEqual(self.harness.spies.llm_fallbacks, 0)
        self.assert_no_plugin_side_effects()

    async def test_checkin_event_and_unwoken_group_are_not_taken_over(self) -> None:
        checkin = self.harness.event(
            "🦌",
            message_id="delivery-checkin",
            session_id="group-checkin-session",
            private=False,
            group_id="group-checkin",
            targeted=False,
        )
        unwoken = self.harness.event(
            "早安",
            message_id="delivery-unwoken",
            session_id="group-unwoken-session",
            private=False,
            group_id="group-unwoken",
            targeted=False,
        )

        checkin_receipt = await self.harness.dispatch(checkin)
        unwoken_receipt = await self.harness.dispatch(unwoken)

        self.assertEqual(checkin_receipt.sent_texts, ())
        self.assertEqual(unwoken_receipt.sent_texts, ())
        self.assertEqual(self.harness.host.instance._diagnostics.snapshot()["route.EVENT_NOT_ELIGIBLE"], 2)
        self.assertEqual(self.harness.spies.replies, 0)
        self.assertEqual(self.harness.spies.llm_fallbacks, 0)
        self.assert_no_plugin_side_effects()

    async def test_targeted_pass_falls_through_without_business_or_reply(self) -> None:
        event = self.harness.event("早安，帮我查活动", message_id="delivery-pass")

        receipt = await self.harness.dispatch(event)

        self.assertEqual(receipt.sent_texts, ())
        self.assertEqual(self.harness.host.instance._diagnostics.snapshot()["route.OTHER"], 1)
        self.assertEqual(self.harness.spies.llm_fallbacks, 1)
        self.assertEqual(self.harness.spies.replies, 0)
        self.assert_no_plugin_side_effects()

    async def test_admin_diagnostic_owns_one_reply_without_business(self) -> None:
        event = self.harness.event(
            "/arcana诊断",
            message_id="delivery-diagnostic",
            admin=True,
        )

        receipt = await self.harness.dispatch(event)

        self.assertEqual(receipt.status, "HANDLED")
        self.assertEqual(len(receipt.sent_texts), 1)
        self.assertTrue(receipt.sent_texts[0].startswith("Arcana Router Lite\n"))
        self.assertEqual(self.harness.spies.replies, 1)
        self.assertEqual(self.harness.spies.llm_fallbacks, 0)
        self.assert_no_plugin_side_effects()


if __name__ == "__main__":
    unittest.main()
