"""冻结入站编排顺序、宿主发送所有权和跨 await 的卸载行为。"""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from types import SimpleNamespace

from core.contracts import RouteDecision
from dialogue.selector import DialogueContext, DialogueResult
from routing.inbound import InboundMessage, InboundRuntime, route_inbound
from tests.host_stub import HostStub
from tests.test_readonly_host import ReadonlyEvent


def selection(kind="PASS", reason="NO_MATCH", *, state="NOT_CHECKED", text=None):
    return DialogueResult(
        RouteDecision(kind, None, "TEST", reason),
        None if text is None else {"text": text},
        state,
    )


class InboundTrace:
    def __init__(self):
        self.context = DialogueContext("platform", "bot", "group", "user", "123", "directed_group", True)
        self.closed = False
        self.enabled = self.dialogue_enabled = True
        self.scope = ()
        self.readonly_scope = self.readonly_handled = self.match_handled = False
        self.model_available = False
        self.intent = None
        self.host_text, self.platform_text = "  ordinary text  ", ""
        self.lite, self.semantic = selection(), selection()
        self.pause_at = None
        self.entered, self.resume = asyncio.Event(), asyncio.Event()
        self.trace = []

    def visit(self, label, value, *details):
        self.trace.append((label, *details))
        return value

    async def pause(self, label):
        if self.pause_at == label:
            self.entered.set()
            await self.resume.wait()

    async def dispatch_readonly(self, _context):
        return self.visit("readonly", self.readonly_handled)

    async def dispatch_match(self, _context, match):
        return self.visit("semantic_command", self.match_handled, match)

    async def classify(self, text):
        self.visit("encode", None, text)
        await self.pause("encode")
        return None if self.intent is None else SimpleNamespace(intent=self.intent)

    async def select(self, text, _context, *, semantic=None):
        phase = "semantic" if semantic is not None else "lite"
        self.visit(phase, None, text)
        if semantic is not None:
            self.visit("cached_intent", None, await semantic("normalized text"))
        await self.pause(phase)
        return self.semantic if semantic is not None else self.lite

    async def run(self):
        return await route_inbound(
            InboundMessage(
                context=lambda: self.visit("context", self.context),
                text=lambda: self.visit("host_text", self.host_text),
                original_text=lambda _ctx: self.visit("platform_text", self.platform_text),
                dispatch_readonly=self.dispatch_readonly,
                dispatch_match=self.dispatch_match,
                suppress_model=lambda: self.visit("suppress", None),
            ),
            InboundRuntime(
                terminated=lambda: self.closed,
                enabled=lambda: self.enabled,
                dialogue_settings=lambda: (self.dialogue_enabled, self.scope),
                readonly_scope_allows=lambda _ctx: self.visit("readonly_scope", self.readonly_scope),
                select_dialogue=self.select,
                semantic_available=lambda: self.model_available,
                classify_detail=self.classify,
                record=lambda dimension, reason: self.visit("record", None, dimension, reason),
            ),
        )


class InboundRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_early_gates_do_not_read_messages(self):
        for setup, expected in (
            ({"closed": True}, []),
            ({"enabled": False}, [("record", "policy", "FEATURE_DISABLED")]),
            ({"context": None}, [("context",), ("record", "route", "EVENT_NOT_ELIGIBLE")]),
            (
                {"context": replace(InboundTrace().context, targeted=False)},
                [("context",), ("record", "route", "EVENT_NOT_ELIGIBLE")],
            ),
        ):
            with self.subTest(setup=setup):
                h = InboundTrace()
                vars(h).update(setup)
                self.assertIsNone(await h.run())
                self.assertEqual(h.trace, expected)

    async def test_readonly_first_then_native_platform_text_without_semantic(self):
        h = InboundTrace()
        h.model_available = h.readonly_handled = True
        h.platform_text = " /尼基帮助"
        self.assertIsNone(await h.run())
        self.assertEqual(h.trace, [("context",), ("readonly",)])

        for prefix in ("/", "／", "#", "🦌"):
            with self.subTest(prefix=prefix):
                h = InboundTrace()
                h.model_available = True
                h.platform_text = "  " + prefix + "妮姬 帮助"
                self.assertIsNone(await h.run())
                self.assertEqual(h.trace, [
                    ("context",), ("readonly",), ("platform_text",),
                    ("record", "route", "FORMAL_COMMAND"),
                ])

        h = InboundTrace()
        h.host_text = "  /host-only"
        self.assertIsNone(await h.run())
        self.assertEqual(h.trace[-2:], [("host_text",), ("record", "route", "FORMAL_COMMAND")])

    async def test_empty_dialogue_scope_allows_lite_but_does_not_open_readonly(self):
        h = InboundTrace()
        h.model_available = True
        h.lite = selection("DIALOGUE", "DIALOGUE_SELECTED", state="SELECTED", text="")
        self.assertEqual(await h.run(), "")
        self.assertEqual(h.trace[-3:], [
            ("lite", h.host_text), ("record", "route", "DIALOGUE_SELECTED"), ("suppress",),
        ])
        self.assertNotIn("encode", [call[0] for call in h.trace])

        h = InboundTrace()
        h.dialogue_enabled = False
        h.model_available = True
        self.assertIsNone(await h.run())
        self.assertEqual(h.trace[-1], ("readonly_scope",))
        self.assertNotIn("encode", [call[0] for call in h.trace])

    async def test_scoped_dialogue_private_group_and_global(self):
        for scene, group, scope, expected in (
            ("private", "any", ("platform", "bot", "user", "wildcard-is-not-needed"), "matched"),
            ("directed_group", "group", ("platform", "bot", "user", "group"), "matched"),
            ("directed_group", "other", ("platform", "bot", "user", "group"), None),
            ("directed_group", "other", ("*",), "matched"),
        ):
            with self.subTest(scene=scene, group=group, scope=scope):
                h = InboundTrace()
                h.context = replace(h.context, scene=scene, conversation=group)
                h.scope = scope
                h.lite = selection("DIALOGUE", "DIALOGUE_SELECTED", state="SELECTED", text="matched")
                self.assertEqual(await h.run(), expected)

    async def test_one_encode_and_cached_dialogue_preserves_duplicate_suppression_order(self):
        h = InboundTrace()
        h.model_available = True
        h.intent = "greeting.general"
        h.lite = h.semantic = selection("SUPPRESS", "DUPLICATE_MESSAGE", state="DUPLICATE_MESSAGE")
        self.assertIsNone(await h.run())
        self.assertEqual(h.trace, [
            ("context",), ("readonly",), ("platform_text",), ("host_text",), ("host_text",),
            ("lite", h.host_text), ("suppress",), ("host_text",), ("encode", "ordinary text"),
            ("host_text",), ("semantic", h.host_text), ("cached_intent", "greeting.general"),
            ("record", "route", "DUPLICATE_MESSAGE"), ("suppress",),
        ])

    async def test_semantic_command_resolution_does_not_become_dialogue(self):
        for dialogue, verdict, tail in (
            (True, False, [("record", "route", "PASS")]),
            (True, True, []),
            (False, True, []),
        ):
            with self.subTest(dialogue=dialogue, readonly_handled=verdict):
                h = InboundTrace()
                h.dialogue_enabled = dialogue
                h.readonly_scope = h.model_available = True
                h.match_handled = verdict
                h.intent = "cmd:nikke.help"
                self.assertIsNone(await h.run())
                expected = [("semantic_command", ("astrbot_plugin_nikke", "nikke.help", ())), *tail]
                self.assertEqual(h.trace[-len(expected):], expected)
                self.assertEqual(sum(call[0] == "encode" for call in h.trace), 1)
                self.assertNotIn("semantic", [call[0] for call in h.trace])

    async def test_termination_during_each_await_preserves_diagnostics_order(self):
        for phase, dialogue_allowed, records in (
            ("lite", True, []),
            ("encode", True, [("record", "route", "PASS")]),
            ("encode", False, []),
            ("semantic", True, [("record", "route", "DIALOGUE_SELECTED")]),
        ):
            with self.subTest(phase=phase, dialogue_allowed=dialogue_allowed):
                h = InboundTrace()
                h.pause_at = phase
                h.dialogue_enabled = dialogue_allowed
                h.readonly_scope = h.model_available = True
                h.intent = "greeting.general"
                h.semantic = selection("DIALOGUE", "DIALOGUE_SELECTED", state="SELECTED", text="stale reply")
                task = asyncio.create_task(h.run())
                try:
                    await asyncio.wait_for(h.entered.wait(), 2)
                    h.closed = True
                    h.resume.set()
                    self.assertIsNone(await asyncio.wait_for(task, 2))
                    self.assertEqual([call for call in h.trace if call[0] == "record"], records)
                    self.assertNotIn(("suppress",), h.trace)
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)


class InboundHostTests(unittest.IsolatedAsyncioTestCase):
    async def test_main_keeps_reply_ownership_and_native_pass(self):
        class OrderedEvent(ReadonlyEvent):
            def __init__(self, text, native_text, message_id):
                super().__init__(text, message_id=message_id, segments=[
                    {"type": "text", "data": {"text": native_text}},
                ])
                self.order = []

            def should_call_llm(self, disabled):
                self.order.append("suppress")
                super().should_call_llm(disabled)

            def stop_event(self):
                self.order.append("stop")
                super().stop_event()

            def plain_result(self, text):
                self.order.append("plain")
                return super().plain_result(text)

            async def send(self, result):
                self.order.append("send")
                await super().send(result)

        async def query(event, capability, args):
            self.assertEqual((capability, args), ("nikke.help", ()))
            event.order.append("query")
            return "readonly result"

        host = HostStub()
        await host.load({"readonly_scope": "*", "readonly_retry_window_s": 60})
        try:
            plugin = host.instance
            self.assertEqual(host.event_handler_count, 1)
            plugin._readonly._accept_after = 0
            plugin._readonly._host = SimpleNamespace(get_all_stars=lambda: [
                SimpleNamespace(
                    name="astrbot_plugin_nikke", activated=True,
                    star_cls=SimpleNamespace(get_arcana_readonly_v1=lambda: (1, frozenset({"nikke.help"}), query)),
                ),
            ])
            readonly = OrderedEvent("尼基帮助", "/尼基帮助", "a")
            self.assertEqual([r async for r in plugin.on_message(readonly)], [])
            self.assertEqual(readonly.order, ["suppress", "stop", "query", "plain", "send"])
            self.assertEqual([r.text for r in readonly.sent_results], ["readonly result"])

            native = OrderedEvent("妮姬 帮助", "/妮姬 帮助", "b")
            self.assertEqual([r async for r in plugin.on_message(native)], [])
            self.assertEqual(native.order, [])
            self.assertEqual(plugin._diagnostics.snapshot()["route.FORMAL_COMMAND"], 1)

            dialogue = OrderedEvent("早安", "早安", "c")
            self.assertEqual(len([r async for r in plugin.on_message(dialogue)]), 1)
            self.assertEqual(dialogue.order, ["suppress", "plain"])
            self.assertEqual(dialogue.sent_results, [])
        finally:
            await host.unload()
