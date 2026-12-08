"""P08：通过已注册 handler 验证 Lite 插件生命周期与事件路由。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.host_stub import HostStub, StubEvent


class LiteHostTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.host = HostStub(Path(__file__).resolve().parents[1])

    async def asyncTearDown(self) -> None:
        await self.host.unload()

    async def test_entry_metadata_config_and_private_reply_without_llm(self) -> None:
        await self.host.load({"conversation_cooldown_s": 0})
        self.assertEqual(self.host.metadata["name"], "arcana_router_lite")
        self.assertEqual(self.host.metadata["version"], "0.1.0")
        self.assertTrue(self.host.config["enabled"])
        self.assertEqual(self.host.event_handler_count, 1)

        event = StubEvent("早安", message_id="private-1")
        receipt = await self.host.dispatch(event)

        self.assertEqual(len(receipt.sent_texts), 1)
        morning = next(
            intent
            for intent in self.host.instance._persona["intents"]
            if intent["intent_id"] == "greeting.morning"
        )
        self.assertIn(
            receipt.sent_texts[0],
            {reply["text"] for reply in morning["replies"]},
        )
        self.assertEqual(receipt.llm_calls, 0)
        self.assertEqual(self.host.business_calls, 0)

    async def test_untargeted_group_passes_without_router_send(self) -> None:
        await self.host.load({"conversation_cooldown_s": 0})
        event = StubEvent(
            "早安",
            message_id="group-1",
            session_id="group-session-1",
            private=False,
            group_id="group-1",
            targeted=False,
        )
        receipt = await self.host.dispatch(event)

        self.assertEqual(receipt.sent_texts, ())
        self.assertEqual(receipt.llm_calls, 0)
        self.assertEqual(self.host.instance._diagnostics.snapshot()["route.EVENT_NOT_ELIGIBLE"], 1)
        self.assertEqual(self.host.business_calls, 0)

    async def test_reload_keeps_one_active_handler_and_replies_once(self) -> None:
        await self.host.load({"conversation_cooldown_s": 0})
        first = StubEvent("早安", message_id="before-reload", session_id="private-old")
        first_receipt = await self.host.dispatch(first)
        self.assertEqual(len(first_receipt.sent_texts), 1)

        await self.host.reload({"conversation_cooldown_s": 0})
        self.assertEqual(self.host.event_handler_count, 1)
        second = StubEvent("早安", message_id="after-reload", session_id="private-new")
        second_receipt = await self.host.dispatch(second)

        self.assertEqual(len(second_receipt.sent_texts), 1)
        self.assertEqual(second_receipt.llm_calls, 0)
        self.assertEqual(self.host.business_calls, 0)

    async def test_non_admin_diagnostic_is_denied_without_business(self) -> None:
        await self.host.load()
        event = StubEvent("/arcana诊断", message_id="diagnostic-1", admin=False)
        receipt = await self.host.dispatch(event)

        self.assertEqual(receipt.status, "DENIED")
        self.assertEqual(receipt.permission_denials, 1)
        self.assertEqual(receipt.sent_texts, ())
        self.assertEqual(receipt.llm_calls, 0)
        self.assertEqual(self.host.business_calls, 0)

    async def test_admin_preview_preserves_state_and_business(self) -> None:
        await self.host.load()
        event = StubEvent("/arcana试判 /尼基日程 14 001", message_id="preview", admin=True)
        receipt = await self.host.dispatch(event)
        self.assertIn("候选：nikke.calendar", receipt.sent_texts[0])
        self.assertNotIn("001", receipt.sent_texts[0])
        self.assertEqual((await self.host.instance._state.counts())["total"], 0)
        self.assertEqual(self.host.business_calls, 0)
        denied = await self.host.dispatch(StubEvent("/arcana试判 早安", message_id="denied"))
        self.assertEqual(denied.status, "DENIED")

    async def test_astrbot_object_schema_defaults_and_types(self) -> None:
        await self.host.load()
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(
            set(schema),
            {
                "enabled", "dialogue_enabled", "diagnostics_enabled", "conversation_cooldown_s", "timezone",
                "readonly_scope", "readonly_retry_window_s", "dialogue_scope",
                "semantic_mode", "semantic_model_dir", "semantic_index_dir",
            },
        )
        self.assertIs(type(self.host.config["enabled"]), bool)
        self.assertIs(self.host.config["dialogue_enabled"], True)
        self.assertIs(type(self.host.config["diagnostics_enabled"]), bool)
        self.assertIs(type(self.host.config["conversation_cooldown_s"]), int)
        self.assertIs(type(self.host.config["timezone"]), str)
        self.assertEqual(self.host.config["readonly_scope"], "")
        self.assertEqual(self.host.config["readonly_retry_window_s"], 0)


if __name__ == "__main__":
    unittest.main()
