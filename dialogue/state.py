"""有界、进程内的对话冷却、去重和回复历史状态。"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal


SelectionStatus = Literal[
    "SELECTED",
    "DUPLICATE_MESSAGE",
    "USER_COOLDOWN",
    "CONVERSATION_COOLDOWN",
    "CAPACITY_FULL",
    "EMPTY_CANDIDATES",
    "INVALID_MESSAGE_ID",
    "INVALID_COOLDOWN",
    "INVALID_PICKER",
]
Reply = Mapping[str, Any]
ReplyPicker = Callable[[Sequence[Reply]], Reply]


@dataclass(frozen=True)
class DialogueKey:
    """将对话状态隔离到平台、机器人、会话和用户。"""

    platform: str
    bot: str
    conversation: str
    user_id: str

    @classmethod
    def from_values(
        cls,
        platform: object,
        bot: object,
        conversation: object,
        user_id: object,
    ) -> DialogueKey | None:
        values = (platform, bot, conversation, user_id)
        if any(value is None or not str(value).strip() for value in values):
            return None
        return cls(*(str(value) for value in values))

    @property
    def is_complete(self) -> bool:
        return all(value.strip() for value in (self.platform, self.bot, self.conversation, self.user_id))

    @property
    def conversation_key(self) -> tuple[str, str, str]:
        return self.platform, self.bot, self.conversation


@dataclass(frozen=True)
class StateSelection:
    """状态层只返回固定状态码和选中的语料项，不暴露状态键。"""

    status: SelectionStatus
    reply: Reply | None = None


@dataclass
class _UserState:
    expires_at: float
    cooldown_until: float = 0.0
    recent_reply_ids: deque[str] = field(default_factory=lambda: deque(maxlen=3))
    seen_message_ids: deque[str] = field(default_factory=deque)
    seen_message_set: set[str] = field(default_factory=set)
    last_used_sequence: dict[str, int] = field(default_factory=dict)
    selection_sequence: int = 0


@dataclass
class _ConversationState:
    expires_at: float
    cooldown_until: float = 0.0


class DialogueStateStore:
    """以固定容量和 TTL 保存短期状态；满载时拒绝新回复，不淘汰有效记录。"""

    def __init__(
        self,
        *,
        capacity: int = 4096,
        ttl_s: float = 86_400.0,
        message_history_limit: int = 256,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if type(capacity) is not int or capacity < 1 or capacity > 100_000:
            raise ValueError("capacity 必须在 1 到 100000 之间")
        if (
            type(ttl_s) not in (int, float)
            or ttl_s <= 0
            or ttl_s > 30 * 86_400
            or (type(ttl_s) is float and not math.isfinite(ttl_s))
        ):
            raise ValueError("ttl_s 必须大于零且不超过 30 天")
        if type(message_history_limit) is not int or message_history_limit < 1 or message_history_limit > 4096:
            raise ValueError("message_history_limit 必须在 1 到 4096 之间")
        self.capacity = capacity
        self.ttl_s = float(ttl_s)
        self.message_history_limit = message_history_limit
        self._clock = clock or time.monotonic
        self._users: dict[DialogueKey, _UserState] = {}
        self._conversations: dict[tuple[str, str, str], _ConversationState] = {}
        self._lock = asyncio.Lock()

    async def select_reply(
        self,
        key: DialogueKey | None,
        message_id: object,
        candidates: Sequence[Reply],
        *,
        user_cooldown_s: int,
        conversation_cooldown_s: int,
        picker: ReplyPicker,
    ) -> StateSelection:
        """原子检查重复和冷却、避开最近三条，再记录本次确认的回复。"""
        if key is None or not key.is_complete or message_id is None or not str(message_id).strip():
            return StateSelection("INVALID_MESSAGE_ID")
        if (
            not _valid_cooldown(user_cooldown_s)
            or not _valid_cooldown(conversation_cooldown_s)
            or user_cooldown_s > self.ttl_s
            or conversation_cooldown_s > self.ttl_s
        ):
            return StateSelection("INVALID_COOLDOWN")
        if not candidates:
            return StateSelection("EMPTY_CANDIDATES")

        message_key = str(message_id)
        reply_ids = [candidate.get("reply_id") for candidate in candidates]
        if any(not isinstance(reply_id, str) or not reply_id.strip() for reply_id in reply_ids):
            return StateSelection("EMPTY_CANDIDATES")
        if len(set(reply_ids)) != len(reply_ids):
            return StateSelection("EMPTY_CANDIDATES")

        async with self._lock:
            now = self._clock()
            self._purge_expired(now)
            user_state = self._users.get(key)
            conversation_state = self._conversations.get(key.conversation_key)

            if user_state is not None and message_key in user_state.seen_message_set:
                return StateSelection("DUPLICATE_MESSAGE")
            if user_state is not None and user_state.cooldown_until > now:
                return StateSelection("USER_COOLDOWN")
            if conversation_state is not None and conversation_state.cooldown_until > now:
                return StateSelection("CONVERSATION_COOLDOWN")

            needs_conversation_state = conversation_cooldown_s > 0 and conversation_state is None
            new_entries = int(user_state is None) + int(needs_conversation_state)
            if len(self._users) + len(self._conversations) + new_entries > self.capacity:
                return StateSelection("CAPACITY_FULL")

            working_user = user_state or _UserState(expires_at=now + self.ttl_s)
            recent_ids = set(working_user.recent_reply_ids)
            eligible = [candidate for candidate in candidates if candidate["reply_id"] not in recent_ids]
            if eligible:
                pool = eligible
            else:
                oldest = min(working_user.last_used_sequence.get(reply_id, 0) for reply_id in reply_ids)
                pool = [
                    candidate
                    for candidate in candidates
                    if working_user.last_used_sequence.get(candidate["reply_id"], 0) == oldest
                ]

            selected = picker(pool)
            selected_id = selected.get("reply_id") if isinstance(selected, Mapping) else None
            pool_ids = {candidate["reply_id"] for candidate in pool}
            if not isinstance(selected_id, str) or selected_id not in pool_ids:
                return StateSelection("INVALID_PICKER")

            if user_state is None:
                user_state = working_user
                self._users[key] = user_state
            if needs_conversation_state:
                conversation_state = _ConversationState(expires_at=now + self.ttl_s)
                self._conversations[key.conversation_key] = conversation_state

            user_state.selection_sequence += 1
            user_state.last_used_sequence[selected_id] = user_state.selection_sequence
            user_state.recent_reply_ids.append(selected_id)
            _remember_message(user_state, message_key, self.message_history_limit)
            user_state.cooldown_until = max(user_state.cooldown_until, now + user_cooldown_s)
            user_state.expires_at = now + self.ttl_s

            if conversation_state is not None:
                conversation_state.cooldown_until = max(
                    conversation_state.cooldown_until,
                    now + conversation_cooldown_s,
                )
                conversation_state.expires_at = now + self.ttl_s
            return StateSelection("SELECTED", selected)

    async def counts(self) -> dict[str, int]:
        """返回固定维度的状态数量，不暴露平台、用户或会话键。"""
        async with self._lock:
            self._purge_expired(self._clock())
            return {
                "user_states": len(self._users),
                "conversation_states": len(self._conversations),
                "total": len(self._users) + len(self._conversations),
            }

    def _purge_expired(self, now: float) -> None:
        for key in [key for key, state in self._users.items() if state.expires_at <= now]:
            del self._users[key]
        for key in [
            key for key, state in self._conversations.items() if state.expires_at <= now
        ]:
            del self._conversations[key]


def _valid_cooldown(value: object) -> bool:
    return type(value) is int and 0 <= value <= 30 * 86_400


def _remember_message(state: _UserState, message_id: str, limit: int) -> None:
    if len(state.seen_message_ids) >= limit:
        expired_message = state.seen_message_ids.popleft()
        state.seen_message_set.discard(expired_message)
    state.seen_message_ids.append(message_id)
    state.seen_message_set.add(message_id)
