"""已解析只读请求的投递编排；宿主对象只留在适配器。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import cast

if __package__ == "routing":
    from core.contracts import DispatchStatus
    from core.idempotency import IdempotencyKey, IdempotencyStore
else:
    from ..core.contracts import DispatchStatus
    from ..core.idempotency import IdempotencyKey, IdempotencyStore


Query = Callable[[str, tuple[str, ...]], Awaitable[object]]
Budget = Callable[[], AbstractAsyncContextManager[object]]
_DUPLICATE = {"DUPLICATE_IN_PROGRESS", "DUPLICATE_COMPLETED", "UNKNOWN_RESULT"}


@dataclass(frozen=True, slots=True)
class ReadonlyService:
    """仅本次发现的已验证契约；query 已由适配器绑定到当前消息。"""

    owner: str
    capabilities: frozenset[str]
    query: Query


@dataclass(frozen=True, slots=True)
class ReadonlyMessage:
    """延迟读取原始时间与来源键，接管与投递不暴露宿主事件。"""

    discover: Callable[[], ReadonlyService | None]
    timestamp: Callable[[], object]
    key: Callable[[], IdempotencyKey | None]
    claim: Callable[[], None]
    send_text: Callable[[object], Awaitable[object]]
    send_image: Callable[[object], Awaitable[object]]


async def dispatch_readonly(
    match: tuple[str, str, tuple[str, ...]],
    message: ReadonlyMessage,
    *,
    store: IdempotencyStore,
    accept_after: Callable[[], int],
    now: Callable[[], float],
    query_budget: Budget,
    send_budget: Budget,
    record: Callable[[str, str], None],
) -> bool:
    """返回是否已接管；提供方失联时，已经占过槽的重复消息仍须静默。"""
    owner, capability, args = match
    service = message.discover()
    query = None
    if service is not None and owner == service.owner and capability in service.capabilities:
        query = service.query
    if query is None:
        record("policy", "READONLY_SERVICE_UNAVAILABLE")

    timestamp = message.timestamp()
    fresh = (
        query is not None and type(timestamp) is int and timestamp >= accept_after()
        and 0 <= int(now()) - timestamp <= cast(float, store.retry_window_s)
    )
    reservation = await store.reserve(message.key(), fresh_event_proven=fresh)
    record("idempotency", reservation.reason_code)
    if not reservation.reserved and reservation.status not in _DUPLICATE:
        return False
    message.claim()
    if not reservation.reserved:
        return True

    outcome: DispatchStatus = "UNKNOWN"
    try:
        try:
            # 新槽只能在本次有可用 query、且消息足够新时取得。
            async with query_budget():
                reply = await cast(Query, query)(capability, args)
        except TimeoutError:
            record("dispatch", "READONLY_QUERY_TIMEOUT")
            return True
        except Exception:
            record("dispatch", "EXECUTION_EXCEPTION")
            return True
        outcome = await _send_reply(reply, message, send_budget)
        if outcome == "OK":
            record("dispatch", "EXECUTED")
        elif outcome == "DENIED":
            record("policy", "PERMISSION_DENIED")
    except Exception:
        record("dispatch", "READONLY_SEND_FAILED")
    finally:
        # 取消向上冒泡；包括半送在内的不确定交付仍登记为 UNKNOWN。
        await store.finish(reservation, outcome)
    return True


async def _send_reply(reply: object, message: ReadonlyMessage, budget: Budget) -> DispatchStatus:
    if isinstance(reply, str) and reply:
        async with budget():
            await message.send_text(reply)
        return "OK"
    if isinstance(reply, Mapping) and (reply.get("images") or reply.get("text")):
        # 整批图文共用一个发送期限，先图片后文字；不预消费提供方的序列。
        async with budget():
            for image in reply.get("images") or ():
                await message.send_image(image)
            if reply.get("text"):
                await message.send_text(reply["text"])
        return "OK"
    return "DENIED" if reply is None else "UNKNOWN"
