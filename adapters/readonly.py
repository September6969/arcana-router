"""跨插件只读服务和定向 QQ 灰度入口。"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Mapping

from ..core.idempotency import IdempotencyKey, IdempotencyStore


_NIKKE = "astrbot_plugin_nikke"
_CALENDAR = "astrbot_plugin_checkin_calendar"
_SCHEDULE = re.compile(r"[／/]尼基[ \t]*日程(?:[ \t]+(7|14|30)(?:[ \t]+([0-9]{1,6}))?)?")
_CHECKIN = re.compile(
    r"(?:请)?(?:查|查询|查看)(?:一下)?(?:我的|本人)?打卡"
    r"(?:(状态)|月历(?:[ \t]+((?!0000|9999)[0-9]{4}-(?:0[1-9]|1[0-2])))?)"
)
_DUPLICATE = {"DUPLICATE_IN_PROGRESS", "DUPLICATE_COMPLETED", "UNKNOWN_RESULT"}


def match_readonly(text, private):
    if text in {"/尼基帮助", "／尼基帮助", "/尼基 帮助", "／尼基 帮助"}:
        return _NIKKE, "nikke.help", ()
    match = _SCHEDULE.fullmatch(text)
    if match and (match[2] is None or int(match[2]) > 0):
        return _NIKKE, "nikke.calendar", tuple(value for value in match.groups() if value is not None)
    if private:
        match = _CHECKIN.fullmatch(text.rstrip("。？?"))
        if match:
            if match[1]:
                return _CALENDAR, "checkin.query", ("status",)
            args = ("month", match[2]) if match[2] else ("month",)
            return _CALENDAR, "checkin.query", args
    return None


class ReadonlyRouter:
    def __init__(self, host, diagnostics, scope, retry_window_s):
        self._host = host
        self._diagnostics = diagnostics
        self._scope = scope
        self._accept_after = int(time.time()) + 1
        self._closing = False
        self._pending = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._store = IdempotencyStore(
            ttl_s=max(300, retry_window_s),
            retry_window_s=retry_window_s or None,
        )

    def _service(self, name, capability):
        providers = [
            metadata for metadata in self._host.get_all_stars()
            if metadata.name == name and metadata.activated
        ]
        if len(providers) != 1:
            return None
        getter = getattr(providers[0].star_cls, "get_arcana_readonly_v1", None)
        if not callable(getter):
            return None
        service = getter()
        if (
            type(service) is tuple and len(service) == 3 and type(service[0]) is int
            and service[0] == 1 and type(service[1]) is frozenset
            and capability in service[1] and callable(service[2])
        ):
            return service[2]
        return None

    @staticmethod
    def _onebot_message(event, context):
        # 宿主 timestamp 是收到消息的时间。重投门禁使用 OneBot 原始消息时间。
        raw = getattr(event.message_obj, "raw_message", None)
        if not isinstance(raw, Mapping) or raw.get("post_type") != "message":
            return None, ""
        if str(raw.get("message_id")) != context.message_id:
            return None, ""
        segments = raw.get("message")
        if not isinstance(segments, list) or not segments:
            return None, ""
        parts = []
        for segment in segments:
            if not isinstance(segment, Mapping):
                return None, ""
            data = segment.get("data")
            if not isinstance(data, Mapping):
                return None, ""
            if segment.get("type") == "text" and isinstance(data.get("text"), str):
                parts.append(data["text"])
                continue
            if segment.get("type") != "at" or str(data.get("qq")) != context.bot:
                return None, ""
            parts.append(" ")
        # 唤醒阶段可能移除斜杠，匹配与参数切片均使用平台原文。
        return raw, "".join(parts).strip()

    async def dispatch(self, event, context):
        if self._closing or not self._scope or not context.targeted or not self._store.automation_ready:
            return False
        self._pending += 1
        self._idle.clear()
        try:
            return await self._dispatch(event, context)
        finally:
            self._pending -= 1
            if self._pending == 0:
                self._idle.set()

    async def close(self):
        self._closing = True
        await self._idle.wait()

    async def _dispatch(self, event, context):
        platform, bot, user, group = self._scope
        if (context.platform, context.bot, context.user_id) != (platform, bot, user):
            return False
        private = context.scene == "private"
        if not private and context.conversation != group:
            return False
        raw, text = self._onebot_message(event, context)
        if raw is None:
            return False
        match = match_readonly(text, private)
        if match is None:
            return False
        name, capability, args = match
        try:
            call = self._service(name, capability)
        except Exception:
            call = None
        if call is None:
            self._diagnostics.record("policy", "READONLY_SERVICE_UNAVAILABLE")
        timestamp = raw.get("time")
        fresh = (
            call is not None and type(timestamp) is int
            and timestamp >= self._accept_after
            and 0 <= int(time.time()) - timestamp <= self._store.retry_window_s
        )
        key = IdempotencyKey.from_values(platform, bot, context.conversation, context.message_id)
        reservation = await self._store.reserve(key, fresh_event_proven=fresh)
        self._diagnostics.record("idempotency", reservation.reason_code)
        if not reservation.reserved and reservation.status not in _DUPLICATE:
            return False
        event.should_call_llm(True)
        event.stop_event()
        if not reservation.reserved:
            return True
        outcome = "UNKNOWN"
        try:
            reply = await call(event, capability, args)
            if isinstance(reply, str) and reply:
                # 直接等待平台发送结果，未知时保留占位且禁止补发。
                async with asyncio.timeout(15):
                    await event.send(event.plain_result(reply))
                outcome = "OK"
                self._diagnostics.record("dispatch", "EXECUTED")
            elif reply is None:
                outcome = "DENIED"
                self._diagnostics.record("policy", "PERMISSION_DENIED")
        except Exception:
            self._diagnostics.record("dispatch", "EXECUTION_EXCEPTION")
        finally:
            await self._store.finish(reservation, outcome)
        return True
