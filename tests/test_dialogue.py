"""对话选择、冷却隔离和有界状态行为测试。"""

import copy
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dialogue.schema import load_persona
from dialogue.selector import DialogueContext, select_dialogue
from dialogue.state import DialogueStateStore


SEED_PATH = Path(__file__).parents[1] / "data" / "personas" / "arcana" / "seed.json"
BASE_TIME = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)


def _context(
    message_id: str,
    *,
    platform: str = "test-platform",
    bot: str = "test-bot",
    conversation: str = "private-user-1",
    user_id: str = "user-1",
    scene: str = "private",
    targeted: bool = True,
    states: frozenset[str] = frozenset(),
) -> DialogueContext:
    return DialogueContext(
        platform=platform,
        bot=bot,
        conversation=conversation,
        user_id=user_id,
        message_id=message_id,
        scene=scene,
        targeted=targeted,
        states=states,
    )


class DialogueSelectorTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.persona = load_persona(SEED_PATH)

    def setUp(self):
        self.monotonic = [100.0]
        self.store = DialogueStateStore(clock=lambda: self.monotonic[0])

    async def select(self, text, context, **kwargs):
        return await select_dialogue(
            text,
            kwargs.pop("persona", self.persona),
            context,
            kwargs.pop("state_store", self.store),
            clock=kwargs.pop("clock", lambda: BASE_TIME),
            random_value=kwargs.pop("random_value", lambda: 0.0),
            **kwargs,
        )

    async def test_private_morning_selects_once_then_user_cooldown_suppresses(self):
        first = await self.select("早安", _context("message-1"))
        repeated = await self.select("早安", _context("message-2"))

        self.assertEqual(first.decision.kind, "DIALOGUE")
        self.assertEqual(first.decision.intent_id, "greeting.morning")
        self.assertEqual(first.reply["reply_id"], "morning.01")
        self.assertEqual(repeated.decision.kind, "SUPPRESS")
        self.assertEqual(repeated.decision.reason_code, "USER_COOLDOWN")
        self.assertIsNone(repeated.reply)

    async def test_cooldown_expires_and_allows_a_new_message(self):
        await self.select("早安", _context("message-1"))
        self.monotonic[0] = 129.9
        still_cooling = await self.select("早安", _context("message-2"))
        self.monotonic[0] = 130.0
        expired = await self.select("早安", _context("message-3"))

        self.assertEqual(still_cooling.decision.kind, "SUPPRESS")
        self.assertEqual(expired.decision.kind, "DIALOGUE")

    async def test_another_user_in_a_separate_private_conversation_is_independent(self):
        first = await self.select("早安", _context("message-1"))
        second = await self.select(
            "早安",
            _context("message-2", conversation="private-user-2", user_id="user-2"),
        )

        self.assertEqual(first.decision.kind, "DIALOGUE")
        self.assertEqual(second.decision.kind, "DIALOGUE")
        self.assertEqual((await self.store.counts())["user_states"], 2)

    async def test_platform_bot_conversation_and_user_are_all_in_the_state_key(self):
        cases = (
            _context("base", platform="platform-a"),
            _context("platform-change", platform="platform-b"),
            _context("bot-change", platform="platform-a", bot="bot-b"),
            _context("conversation-change", platform="platform-a", conversation="private-user-2"),
            _context("user-change", platform="platform-a", user_id="user-2"),
            _context("group-one", platform="platform-a", conversation="group-1", scene="directed_group"),
            _context("group-two", platform="platform-a", conversation="group-2", scene="directed_group"),
        )

        results = [
            await self.select("早安", context, conversation_cooldown_s=0)
            for context in cases
        ]

        self.assertTrue(all(result.decision.kind == "DIALOGUE" for result in results))
        self.assertEqual((await self.store.counts())["user_states"], len(cases))

    async def test_complex_mixed_message_passes_without_consuming_state(self):
        result = await self.select("早安，帮我查活动", _context("message-1"))

        self.assertEqual(result.decision.kind, "PASS")
        self.assertEqual(result.decision.reason_code, "NEGATIVE_EXAMPLE")
        self.assertIsNone(result.reply)
        self.assertEqual((await self.store.counts())["total"], 0)

    async def test_untargeted_or_unsupported_scene_passes(self):
        untargeted = await self.select(
            "早安",
            _context("message-1", scene="directed_group", targeted=False),
        )
        unsupported_scene = await self.select(
            "早安",
            _context("message-2", scene="ordinary_group", targeted=True),
        )

        self.assertEqual(untargeted.decision.kind, "PASS")
        self.assertEqual(unsupported_scene.decision.kind, "PASS")
        self.assertEqual((await self.store.counts())["total"], 0)

    async def test_directed_group_is_supported_and_conversation_cooldown_is_shared(self):
        first = await self.select(
            "早安",
            _context("group-message-1", conversation="group-1", scene="directed_group"),
        )
        second = await self.select(
            "早安",
            _context(
                "group-message-2",
                conversation="group-1",
                user_id="user-2",
                scene="directed_group",
            ),
        )

        self.assertEqual(first.decision.kind, "DIALOGUE")
        self.assertEqual(second.decision.kind, "SUPPRESS")
        self.assertEqual(second.decision.reason_code, "CONVERSATION_COOLDOWN")

    async def test_same_message_id_is_suppressed_even_without_cooldown(self):
        persona = copy.deepcopy(self.persona)
        persona["intents"][0]["cooldown_s"] = 0
        context = _context("same-message")

        first = await self.select("早安", context, persona=persona, conversation_cooldown_s=0)
        duplicate = await self.select("早安", context, persona=persona, conversation_cooldown_s=0)

        self.assertEqual(first.decision.kind, "DIALOGUE")
        self.assertEqual(duplicate.decision.kind, "SUPPRESS")
        self.assertEqual(duplicate.decision.reason_code, "DUPLICATE_MESSAGE")

    async def test_concurrent_duplicate_message_has_one_selection(self):
        context = _context("concurrent-message")
        first, second = await asyncio.gather(
            self.select("早安", context),
            self.select("早安", context),
        )
        decisions = (first, second)

        self.assertEqual(sum(result.decision.kind == "DIALOGUE" for result in decisions), 1)
        suppressed = [result for result in decisions if result.decision.kind == "SUPPRESS"]
        self.assertEqual(len(suppressed), 1)
        self.assertEqual(suppressed[0].decision.reason_code, "DUPLICATE_MESSAGE")

    async def test_reply_history_avoids_three_recent_and_falls_back_to_lru(self):
        persona = copy.deepcopy(self.persona)
        intent = persona["intents"][0]
        intent["cooldown_s"] = 0
        intent["replies"] = intent["replies"][:3]
        results = []

        for index in range(4):
            results.append(
                await self.select(
                    "早安",
                    _context(f"history-{index}"),
                    persona=persona,
                    conversation_cooldown_s=0,
                )
            )

        reply_ids = [result.reply["reply_id"] for result in results]
        self.assertEqual(reply_ids, ["morning.01", "morning.02", "morning.03", "morning.01"])

    async def test_weighted_choice_uses_injected_random_value(self):
        persona = copy.deepcopy(self.persona)
        intent = persona["intents"][0]
        intent["cooldown_s"] = 0
        intent["replies"] = intent["replies"][:2]
        intent["replies"][0]["weight"] = 1
        intent["replies"][1]["weight"] = 9

        result = await self.select(
            "早安",
            _context("weighted"),
            persona=persona,
            conversation_cooldown_s=0,
            random_value=lambda: 0.95,
        )

        self.assertEqual(result.reply["reply_id"], "morning.02")

    async def test_state_capacity_fails_closed_without_evicting_existing_state(self):
        store = DialogueStateStore(capacity=1, clock=lambda: self.monotonic[0])
        first = await self.select("早安", _context("first"), state_store=store, conversation_cooldown_s=0)
        full = await self.select(
            "早安",
            _context("second", conversation="private-user-2", user_id="user-2"),
            state_store=store,
            conversation_cooldown_s=0,
        )

        self.assertEqual(first.decision.kind, "DIALOGUE")
        self.assertEqual(full.decision.kind, "SUPPRESS")
        self.assertEqual(full.decision.reason_code, "STATE_CAPACITY_FULL")
        self.assertEqual((await store.counts())["user_states"], 1)

    async def test_expired_state_is_removed_and_can_be_created_again(self):
        store = DialogueStateStore(capacity=8, ttl_s=10, clock=lambda: self.monotonic[0])
        persona = copy.deepcopy(self.persona)
        persona["intents"][0]["cooldown_s"] = 0
        first = await self.select(
            "早安", _context("first"), persona=persona, state_store=store, conversation_cooldown_s=0
        )
        self.monotonic[0] = 111.0
        second = await self.select(
            "早安", _context("second"), persona=persona, state_store=store, conversation_cooldown_s=0
        )

        self.assertEqual(first.decision.kind, "DIALOGUE")
        self.assertEqual(second.decision.kind, "DIALOGUE")
        self.assertEqual((await store.counts())["total"], 1)
        self.assertEqual(second.reply["reply_id"], "morning.01")

    async def test_cooldown_longer_than_ttl_fails_closed(self):
        store = DialogueStateStore(capacity=8, ttl_s=10, clock=lambda: self.monotonic[0])
        result = await self.select("早安", _context("short-ttl"), state_store=store)

        self.assertEqual(result.decision.kind, "PASS")
        self.assertEqual(result.decision.reason_code, "INVALID_COOLDOWN")
        self.assertEqual((await store.counts())["total"], 0)

    async def test_timezone_windows_and_state_requirements_gate_selection(self):
        persona = copy.deepcopy(self.persona)
        persona["states"] = ["state.ready"]
        intent = persona["intents"][0]
        intent["time_windows"] = [{"start": "09:00", "end": "12:00"}]
        intent["state_refs"] = ["state.ready"]
        context = _context("window", states=frozenset({"state.ready"}))
        utc_clock = lambda: datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
        local_timezone = timezone(timedelta(hours=-6))

        missing_state = await self.select(
            "早安",
            _context("missing-state"),
            persona=persona,
            clock=utc_clock,
            local_timezone=local_timezone,
        )
        selected = await self.select(
            "早安",
            context,
            persona=persona,
            clock=utc_clock,
            local_timezone=local_timezone,
        )

        self.assertEqual(missing_state.decision.reason_code, "STATE_REQUIREMENT_MISSING")
        self.assertEqual(selected.decision.kind, "DIALOGUE")

    async def test_out_of_window_and_ambiguous_intents_pass(self):
        persona = copy.deepcopy(self.persona)
        persona["intents"][0]["time_windows"] = [{"start": "09:00", "end": "12:00"}]
        before_window = await self.select(
            "早安",
            _context("too-early"),
            persona=persona,
            clock=lambda: datetime(2026, 12, 7, 14, 59, tzinfo=timezone.utc),
            local_timezone=timezone(timedelta(hours=-6)),
        )

        ambiguous = copy.deepcopy(self.persona)
        duplicate_intent = copy.deepcopy(ambiguous["intents"][0])
        duplicate_intent["intent_id"] = "greeting.alternate"
        duplicate_intent["replies"] = [
            {**reply, "reply_id": reply["reply_id"].replace("morning.", "alternate.")}
            for reply in duplicate_intent["replies"]
        ]
        ambiguous["intents"].append(duplicate_intent)
        double_match = await self.select("早安", _context("ambiguous"), persona=ambiguous)

        self.assertEqual(before_window.decision.kind, "PASS")
        self.assertEqual(before_window.decision.reason_code, "TIME_WINDOW_CLOSED")
        self.assertEqual(double_match.decision.kind, "PASS")
        self.assertEqual(double_match.decision.reason_code, "AMBIGUOUS_INTENT")


if __name__ == "__main__":
    unittest.main()
