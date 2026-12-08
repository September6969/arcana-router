"""跨插件只读服务与定向 NIKKE 只读路由。"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Mapping

from ..core.idempotency import IdempotencyKey, IdempotencyStore


_NIKKE = "astrbot_plugin_nikke"
_PREFIX = r"[／/]尼基[ \t]*"
_SCHEDULE = re.compile(_PREFIX + r"日程(?:[ \t]+(7|14|30)(?:[ \t]+([0-9]{1,6}))?)?")
_POOL = re.compile(_PREFIX + r"卡池(?:[ \t]+(卡池|活动|皮肤|突袭))?")
_GUIDE = re.compile(_PREFIX + r"攻略(?:[ \t]+([^\s]+)(?:[ \t]+([0-9]{1,6}))?)?")
_SOLO_RAID = re.compile(_PREFIX + r"单人突袭(?:[ \t]+(赛季|我的))?")
_WISHLIST = re.compile(_PREFIX + r"愿望单(?:[ \t]+(收集|均衡|养成))?")
_ROSTER = re.compile(_PREFIX + r"(?:查询[ \t]+)?练度(?:[ \t]+(.+))?")
_SYNCHRO = re.compile(_PREFIX + r"同步器(?:[ \t]+(可升))?")
_DUPLICATE = {"DUPLICATE_IN_PROGRESS", "DUPLICATE_COMPLETED", "UNKNOWN_RESULT"}


def match_readonly(text: str, private: bool = True):
    """匹配明确的白名单 NIKKE 只读容错指令。"""
    del private
    cleaned = text.strip()
    if cleaned in {"/尼基帮助", "／尼基帮助", "/尼基 帮助", "／尼基 帮助"}:
        return _NIKKE, "nikke.help", ()
    match = _SCHEDULE.fullmatch(cleaned)
    if match and (match[2] is None or int(match[2]) > 0):
        return _NIKKE, "nikke.calendar", tuple(value for value in match.groups() if value is not None)
    match = _POOL.fullmatch(cleaned)
    if match:
        return _NIKKE, "nikke.pool", (match[1],) if match[1] else ()
    if cleaned in {"/尼基公告", "／尼基公告", "/尼基 公告", "／尼基 公告"}:
        return _NIKKE, "nikke.announcement", ()
    match = _GUIDE.fullmatch(cleaned)
    if match and (match[2] is None or int(match[2]) > 0):
        args = tuple(value for value in match.groups() if value is not None)
        return _NIKKE, "nikke.guide", args
    if cleaned in {"/尼基突袭", "／尼基突袭", "/尼基 突袭", "／尼基 突袭", "/尼基联盟突袭", "／尼基联盟突袭", "/尼基 联盟突袭", "／尼基 联盟突袭"}:
        return _NIKKE, "nikke.raid", ()
    match = _SOLO_RAID.fullmatch(cleaned)
    if match:
        return _NIKKE, "nikke.solo_raid", (match[1],) if match[1] else ("赛季",)
    if cleaned in {"/尼基兑换码", "／尼基兑换码", "/尼基 兑换码", "／尼基 兑换码", "/尼基可用兑换码", "／尼基可用兑换码", "/尼基 兑换 可用", "／尼基 兑换 可用"}:
        return _NIKKE, "nikke.cdk_available", ()
    match = _WISHLIST.fullmatch(cleaned)
    if match:
        return _NIKKE, "nikke.wishlist", (match[1],) if match[1] else ()
    if cleaned in {"/尼基本命榜", "／尼基本命榜", "/尼基 本命榜", "／尼基 本命榜"}:
        return _NIKKE, "nikke.favorite_board", ()
    if cleaned in {"/尼基新闻", "／尼基新闻", "/尼基 新闻", "／尼基 新闻"}:
        return _NIKKE, "nikke.portal", ("news",)
    if cleaned in {"/尼基大厅", "／尼基大厅", "/尼基 大厅", "／尼基 大厅"}:
        return _NIKKE, "nikke.portal", ("hall",)
    if cleaned in {"/尼基工作台", "／尼基工作台", "/尼基 工作台", "／尼基 工作台"}:
        return _NIKKE, "nikke.portal", ("workspace",)
    match = _ROSTER.fullmatch(cleaned)
    if match:
        name = match[1].strip() if match[1] else ""
        return _NIKKE, "nikke.roster", (name,) if name else ()
    match = _SYNCHRO.fullmatch(cleaned)
    if match:
        return _NIKKE, "nikke.synchro", (match[1],) if match[1] else ()
    if cleaned in {"/尼基我的", "／尼基我的", "/尼基 我的", "／尼基 我的"}:
        return _NIKKE, "nikke.me", ("me",)
    if cleaned in {"/尼基账号", "／尼基账号", "/尼基 账号", "／尼基 账号"}:
        return _NIKKE, "nikke.me", ("account",)
    if cleaned in {"/尼基签到状态", "／尼基签到状态", "/尼基 签到状态", "／尼基 签到状态", "/尼基 签到 状态", "／尼基 签到 状态"}:
        return _NIKKE, "nikke.checkin_status", ()
    if cleaned in {"/尼基养成历史", "／尼基养成历史", "/尼基 养成历史", "／尼基 养成历史"}:
        return _NIKKE, "nikke.growth", ()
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

    def scope_allows(self, context) -> bool:
        if not self._scope:
            return False
        if self._scope == ("*",):
            return True
        platform, bot, user, group = self._scope
        if (context.platform, context.bot, context.user_id) != (platform, bot, user):
            return False
        return context.scene == "private" or context.conversation == group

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

    def available_capabilities(self) -> frozenset[str]:
        providers = [
            metadata for metadata in self._host.get_all_stars()
            if metadata.name == _NIKKE and metadata.activated
        ]
        if len(providers) != 1:
            return frozenset()
        getter = getattr(providers[0].star_cls, "get_arcana_readonly_v1", None)
        if not callable(getter):
            return frozenset()
        service = getter()
        if type(service) is tuple and len(service) == 3 and service[0] == 1 and type(service[1]) is frozenset:
            return service[1]
        return frozenset()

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
            return await self._dispatch(event, context, preset=None)
        finally:
            self._pending -= 1
            if self._pending == 0:
                self._idle.set()

    async def dispatch_match(self, event, context, match):
        if self._closing or not self._scope or not context.targeted or not self._store.automation_ready:
            return False
        self._pending += 1
        self._idle.clear()
        try:
            return await self._dispatch(event, context, preset=match)
        finally:
            self._pending -= 1
            if self._pending == 0:
                self._idle.set()

    async def _dispatch(self, event, context, *, preset):
        if not self.scope_allows(context):
            return False
        raw, text = self._onebot_message(event, context)
        if raw is None:
            return False
        match = preset if preset is not None else match_readonly(text, context.scene == "private")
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
        key = IdempotencyKey.from_values(context.platform, context.bot, context.conversation, context.message_id)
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
                async with asyncio.timeout(15):
                    await event.send(event.plain_result(reply))
                outcome = "OK"
                self._diagnostics.record("dispatch", "EXECUTED")
            elif isinstance(reply, Mapping) and (reply.get("images") or reply.get("text")):
                async with asyncio.timeout(15):
                    for image in reply.get("images") or ():
                        await event.send(event.image_result(image))
                    if reply.get("text"):
                        await event.send(event.plain_result(reply["text"]))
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

    async def close(self):
        self._closing = True
        await self._idle.wait()
