"""在不加载宿主的情况下验证已解析只读请求的投递契约。"""

import asyncio
import unittest
from contextlib import asynccontextmanager

from core.idempotency import IdempotencyKey, IdempotencyStore
from routing.readonly import ReadonlyMessage, ReadonlyService, dispatch_readonly


class ReadonlyDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.trace = []
        self.store = IdempotencyStore(retry_window_s=5)
        self.service = ReadonlyService("fixture", frozenset({"read"}), self.query)
        self.match = ("fixture", "read", ("synthetic",))
        self.reply = None
        self.fail_image = None
        self.message = ReadonlyMessage(
            discover=lambda: self.see("discover", self.service),
            timestamp=lambda: self.see("timestamp", 1000),
            key=lambda: self.see("key", IdempotencyKey("p", "b", "c", "m")),
            claim=lambda: self.trace.append("claim"),
            send_text=self.send_text, send_image=self.send_image,
        )

    def see(self, label, value):
        self.trace.append(label)
        return value

    async def query(self, capability, args):
        self.trace.append(("query", capability, args))
        return self.reply

    async def send_text(self, text):
        self.trace.append(("text", text))

    async def send_image(self, image):
        self.trace.append(("image", image))
        if image == self.fail_image:
            raise OSError("synthetic delivery failure")

    @asynccontextmanager
    async def budget(self, label):
        self.trace.append(label + ".enter")
        try:
            yield
        finally:
            self.trace.append(label + ".exit")

    async def dispatch(self):
        return await dispatch_readonly(
            self.match, self.message, store=self.store, accept_after=lambda: 995,
            now=lambda: self.see("now", 1000), query_budget=lambda: self.budget("query"),
            send_budget=lambda: self.budget("send"),
            record=lambda dimension, reason: self.trace.append((dimension, reason)),
        )

    async def test_images_and_text_share_one_budget_after_claim(self):
        def images():
            yield "first"
            self.trace.append("consume.second")
            yield "second"

        self.reply = {"images": images(), "text": "caption"}
        self.assertTrue(await self.dispatch())
        self.assertEqual(self.trace, [
            "discover", "timestamp", "now", "key", ("idempotency", "RESERVED"), "claim",
            "query.enter", ("query", "read", ("synthetic",)), "query.exit", "send.enter",
            ("image", "first"), "consume.second", ("image", "second"), ("text", "caption"),
            "send.exit", ("dispatch", "EXECUTED"),
        ])
        self.assertEqual((await self.store.counts())["completed"], 1)

    async def test_not_this_provider_or_not_advertised_passes(self):
        for owner, capability in (("other", "read"), ("fixture", "not-advertised")):
            with self.subTest(owner=owner, capability=capability):
                self.trace.clear()
                self.match = owner, capability, ()
                self.assertFalse(await self.dispatch())
                self.assertEqual(self.trace, [
                    "discover", ("policy", "READONLY_SERVICE_UNAVAILABLE"), "timestamp", "key",
                    ("idempotency", "EVENT_NOT_PROVEN_NEW"),
                ])

    async def test_partial_send_and_newly_absent_provider_cannot_replay(self):
        self.fail_image = "second"
        self.reply = {"images": ["first", "second"], "text": "never sent"}
        self.assertTrue(await self.dispatch())
        self.assertIn(("dispatch", "READONLY_SEND_FAILED"), self.trace)
        self.assertNotIn(("text", "never sent"), self.trace)
        self.assertEqual((await self.store.counts())["unknown"], 1)
        self.service = None
        self.trace.clear()
        self.assertTrue(await self.dispatch())
        self.assertEqual(self.trace, [
            "discover", ("policy", "READONLY_SERVICE_UNAVAILABLE"), "timestamp", "key",
            ("idempotency", "UNKNOWN_RESULT"), "claim",
        ])

    async def test_cancelling_query_preserves_unknown_and_propagates(self):
        entered = asyncio.Event()

        async def wait_query(_capability, _args):
            entered.set()
            await asyncio.Event().wait()

        self.service = ReadonlyService("fixture", frozenset({"read"}), wait_query)
        task = asyncio.create_task(self.dispatch())
        try:
            await asyncio.wait_for(entered.wait(), 2)
        finally:
            task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((await self.store.counts())["unknown"], 1)
        self.assertNotIn(("dispatch", "READONLY_SEND_FAILED"), self.trace)
        self.assertNotIn("send.enter", self.trace)
