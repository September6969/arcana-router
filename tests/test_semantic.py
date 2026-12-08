"""验证语义资源门禁、并发退出及同一对话选择路径。"""

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from dialogue.schema import load_persona
from dialogue.selector import DialogueContext, select_dialogue
from dialogue.state import DialogueStateStore
from semantic.runtime import SemanticRuntime


PERSONA = load_persona(Path("data/personas/arcana/seed.json"))


class SemanticRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_artifact_falls_back(self):
        with tempfile.TemporaryDirectory() as root:
            runtime = SemanticRuntime(Path(root), Path(root), PERSONA, available=lambda: 600)
            try:
                self.assertIsNone(await runtime.classify("今天真把我累坏了"))
                self.assertEqual(runtime.status, "unavailable")
            finally:
                await runtime.close()

    async def test_pressure_and_recovery_hysteresis(self):
        clock = SimpleNamespace(now=1.0, memory=700.0)
        model = SimpleNamespace(classify=lambda _: "comfort.tired")
        runtime = SemanticRuntime(
            Path("."), Path("."), PERSONA, available=lambda: clock.memory,
            clock=lambda: clock.now, load=lambda *_: model,
        )
        try:
            self.assertEqual(await runtime.classify("今天真把我累坏了"), "comfort.tired")
            clock.now = 3
            clock.memory = 249
            self.assertIsNone(await runtime.classify("今天真把我累坏了"))
            clock.memory = 520
            clock.now = 4
            self.assertIsNone(await runtime.classify("今天真把我累坏了"))
            clock.now = 63
            self.assertIsNone(await runtime.classify("今天真把我累坏了"))
            clock.now = 64
            self.assertEqual(await runtime.classify("今天真把我累坏了"), "comfort.tired")
        finally:
            await runtime.close()

    async def test_late_worker_holds_slot_and_close_awaits_it(self):
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def classify(text):
            calls.append(text)
            entered.set()
            release.wait(5)
            return "comfort.tired"

        runtime = SemanticRuntime(
            Path("."), Path("."), PERSONA, available=lambda: 650,
            load=lambda *_: SimpleNamespace(classify=classify),
        )
        first = asyncio.create_task(runtime.classify("今天真把我累坏了"))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            rest = [asyncio.create_task(runtime.classify("今天真把我累坏了啊")) for _ in range(6)]
            self.assertIsNone(await first)
            self.assertEqual(await asyncio.gather(*rest), [None] * 6)
            self.assertEqual(len(calls), 1)
            closing = asyncio.create_task(runtime.close())
            await asyncio.sleep(0)
            self.assertFalse(closing.done())
        finally:
            release.set()
            await runtime.close()
        await closing
        self.assertEqual(runtime.status, "closed")

    async def test_semantic_dialogue_preserves_state_and_gate_order(self):
        calls = []

        async def classify(text):
            calls.append(text)
            return "comfort.tired"

        state = DialogueStateStore()
        event = DialogueContext("qq", "bot", "conversation", "user", "event", "private", True)
        result = await select_dialogue("今天真把我累坏了", PERSONA, event, state, semantic=classify)
        self.assertEqual(result.decision.intent_id, "comfort.tired")
        self.assertEqual(result.decision.method, "SEMANTIC")
        duplicate = await select_dialogue("今天真把我累坏了", PERSONA, event, state, semantic=classify)
        self.assertEqual(duplicate.state_status, "DUPLICATE_MESSAGE")
        negative = await select_dialogue("我累得快晕倒了", PERSONA, event, state, semantic=classify)
        self.assertEqual(negative.decision.kind, "PASS")
        self.assertEqual(calls, ["今天真把我累坏了"] * 2)
