"""有界、进程内的重复提交保护。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .contracts import DispatchStatus


ReservationStatus = Literal[
    "RESERVED",
    "DUPLICATE_IN_PROGRESS",
    "DUPLICATE_COMPLETED",
    "UNKNOWN_RESULT",
    "UNSAFE_KEY",
    "EVENT_NOT_PROVEN_NEW",
    "WINDOW_UNVERIFIED",
    "CAPACITY_FULL",
]
EntryState = Literal["IN_PROGRESS", "COMPLETED", "UNKNOWN"]


@dataclass(frozen=True)
class IdempotencyKey:
    """由平台、机器人、会话和原始消息 ID 组成的内存键。"""

    platform: str
    bot: str
    conversation: str
    message_id: str

    @classmethod
    def from_values(
        cls,
        platform: object,
        bot: object,
        conversation: object,
        message_id: object,
    ) -> IdempotencyKey | None:
        values = (platform, bot, conversation, message_id)
        if any(value is None or not str(value).strip() for value in values):
            return None
        return cls(*(str(value) for value in values))

    @property
    def is_complete(self) -> bool:
        return all(value.strip() for value in (self.platform, self.bot, self.conversation, self.message_id))


@dataclass(frozen=True)
class Reservation:
    """幂等槽申请结果；只在 RESERVED 时可完成。"""

    status: ReservationStatus
    reason_code: str
    key: IdempotencyKey | None = None
    token: int | None = None

    @property
    def reserved(self) -> bool:
        return self.status == "RESERVED" and self.key is not None and self.token is not None


@dataclass
class _Entry:
    token: int
    state: EntryState
    expires_at: float


class IdempotencyStore:
    """为通过已测重投窗口的请求原子占位，结果不明时禁止重放。"""

    def __init__(
        self,
        *,
        capacity: int = 1024,
        ttl_s: float = 300.0,
        retry_window_s: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if capacity < 1:
            raise ValueError("capacity 必须大于零")
        if ttl_s <= 0:
            raise ValueError("ttl_s 必须大于零")
        if retry_window_s is not None and retry_window_s < 0:
            raise ValueError("retry_window_s 不能为负数")
        self.capacity = capacity
        self.ttl_s = float(ttl_s)
        self.retry_window_s = retry_window_s
        self._clock = clock or time.monotonic
        self._entries: dict[IdempotencyKey, _Entry] = {}
        self._lock = asyncio.Lock()
        self._next_token = 1

    @property
    def automation_ready(self) -> bool:
        """只有 TTL 覆盖已知的正重投窗口时才允许占位。"""
        return (
            self.retry_window_s is not None
            and self.retry_window_s > 0
            and self.ttl_s >= self.retry_window_s
        )

    async def reserve(
        self,
        key: IdempotencyKey | None,
        *,
        fresh_event_proven: bool = False,
    ) -> Reservation:
        """在任何业务 await 前占槽；未知键、重投窗口或旧事件均失败关闭。"""
        if key is None or not key.is_complete:
            return Reservation("UNSAFE_KEY", "UNSAFE_IDEMPOTENCY_KEY")
        if not self.automation_ready:
            return Reservation("WINDOW_UNVERIFIED", "RETRY_WINDOW_UNVERIFIED")

        async with self._lock:
            now = self._clock()
            self._purge_expired(now)
            existing = self._entries.get(key)
            if existing is not None:
                if existing.state == "IN_PROGRESS":
                    return Reservation("DUPLICATE_IN_PROGRESS", "DUPLICATE_IN_PROGRESS")
                if existing.state == "UNKNOWN":
                    return Reservation("UNKNOWN_RESULT", "UNKNOWN_RESULT")
                return Reservation("DUPLICATE_COMPLETED", "DUPLICATE_COMPLETED")
            if not fresh_event_proven:
                return Reservation("EVENT_NOT_PROVEN_NEW", "EVENT_NOT_PROVEN_NEW")
            if len(self._entries) >= self.capacity:
                return Reservation("CAPACITY_FULL", "IDEMPOTENCY_CAPACITY_FULL")

            token = self._next_token
            self._next_token += 1
            self._entries[key] = _Entry(
                token=token,
                state="IN_PROGRESS",
                expires_at=now + self.ttl_s,
            )
            return Reservation("RESERVED", "RESERVED", key=key, token=token)

    async def finish(self, reservation: Reservation, outcome: DispatchStatus) -> bool:
        """将槽置为终态；结果不明保留为 UNKNOWN，不能再执行。"""
        if not reservation.reserved:
            return False
        assert reservation.key is not None
        assert reservation.token is not None
        async with self._lock:
            entry = self._entries.get(reservation.key)
            if entry is None or entry.token != reservation.token or entry.state != "IN_PROGRESS":
                return False
            entry.state = "UNKNOWN" if outcome == "UNKNOWN" else "COMPLETED"
            entry.expires_at = self._clock() + self.ttl_s
            return True

    async def counts(self) -> dict[str, int]:
        """返回聚合槽计数，不暴露消息键。"""
        async with self._lock:
            self._purge_expired(self._clock())
            in_progress = sum(entry.state == "IN_PROGRESS" for entry in self._entries.values())
            completed = sum(entry.state == "COMPLETED" for entry in self._entries.values())
            unknown = sum(entry.state == "UNKNOWN" for entry in self._entries.values())
            return {
                "in_progress": in_progress,
                "completed": completed,
                "unknown": unknown,
                "total": len(self._entries),
            }

    def _purge_expired(self, now: float) -> None:
        expired = [
            key
            for key, entry in self._entries.items()
            if entry.state != "IN_PROGRESS" and entry.expires_at <= now
        ]
        for key in expired:
            del self._entries[key]
