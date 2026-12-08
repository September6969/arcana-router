"""为已确认的单一日常意图选择一条回复，不发送消息。"""

from __future__ import annotations

import math
import random
import re
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timezone, tzinfo
from fractions import Fraction
from typing import Any, Literal

if __package__ == "dialogue":
    from core.contracts import RouteDecision, RouteKind
    from dialogue.state import DialogueKey, DialogueStateStore, Reply
else:
    from ..core.contracts import RouteDecision, RouteKind
    from .state import DialogueKey, DialogueStateStore, Reply


_STATE_REASONS = {
    "DUPLICATE_MESSAGE": "DUPLICATE_MESSAGE",
    "USER_COOLDOWN": "USER_COOLDOWN",
    "CONVERSATION_COOLDOWN": "CONVERSATION_COOLDOWN",
    "CAPACITY_FULL": "STATE_CAPACITY_FULL",
    "EMPTY_CANDIDATES": "NO_REPLY_CANDIDATE",
    "INVALID_MESSAGE_ID": "UNSAFE_MESSAGE_ID",
    "INVALID_COOLDOWN": "INVALID_COOLDOWN",
    "INVALID_PICKER": "INVALID_REPLY_PICKER",
}
_SUPPRESS_STATUSES = frozenset(
    {"DUPLICATE_MESSAGE", "USER_COOLDOWN", "CONVERSATION_COOLDOWN", "CAPACITY_FULL"}
)


@dataclass(frozen=True)
class DialogueContext:
    """只携带选择需要的宿主标识和事件资格。"""

    platform: str
    bot: str
    conversation: str
    user_id: str
    message_id: str
    scene: str
    targeted: bool
    states: frozenset[str] = frozenset()

    @property
    def state_key(self) -> DialogueKey | None:
        return DialogueKey.from_values(self.platform, self.bot, self.conversation, self.user_id)


@dataclass(frozen=True)
class DialogueResult:
    """路由判定和所选语料；发送始终由上层所有者负责。"""

    decision: RouteDecision
    reply: Reply | None
    state_status: str


async def select_dialogue(
    text: str,
    persona: Mapping[str, Any],
    context: DialogueContext,
    state_store: DialogueStateStore | None,
    *,
    clock: Callable[[], datetime] | None = None,
    local_timezone: tzinfo = timezone.utc,
    random_value: Callable[[], float] | None = None,
    conversation_cooldown_s: int | None = None,
    semantic: Callable[[str], Awaitable[str | None]] | None = None,
) -> DialogueResult:
    """异步宿主入口；确认单一简单意图后才会消费状态。"""
    if not _is_eligible_context(context):
        return _result("PASS", None, "EVENT_NOT_ELIGIBLE", "NOT_CHECKED")
    if not isinstance(text, str) or not text.strip():
        return _result("PASS", None, "EMPTY_INPUT", "NOT_CHECKED")
    if state_store is None:
        return _result("PASS", None, "STATE_UNAVAILABLE", "NOT_CHECKED")
    if not isinstance(persona, Mapping):
        return _result("PASS", None, "PERSONA_INVALID", "NOT_CHECKED")
    normalized = _normalize(text)
    intents = persona.get("intents")
    if not isinstance(intents, list):
        return _result("PASS", None, "PERSONA_INVALID", "NOT_CHECKED")
    if _is_negative_example(intents, normalized):
        return _result("PASS", None, "NEGATIVE_EXAMPLE", "NOT_CHECKED")
    matches = _find_matches(intents, normalized)
    if not matches and semantic is not None:
        predicted = await semantic(normalized)
        if predicted is not None:
            matches = [
                (intent, "SEMANTIC") for intent in intents
                if isinstance(intent, Mapping) and intent.get("intent_id") == predicted
            ]
    if not matches:
        return _result("PASS", None, "NO_MATCH", "NOT_CHECKED")
    if len(matches) != 1:
        return _result("PASS", None, "AMBIGUOUS_INTENT", "NOT_CHECKED")
    intent, method = matches[0]
    intent_id = intent.get("intent_id")
    if not isinstance(intent_id, str) or not intent_id:
        return _result("PASS", None, "INVALID_INTENT", "NOT_CHECKED")
    if context.scene not in intent.get("scenes", []):
        return _result("PASS", intent_id, "SCENE_NOT_ALLOWED", "NOT_CHECKED", method)
    required_states = intent.get("state_refs", [])
    if not isinstance(required_states, list) or not all(
        isinstance(state_id, str) and state_id in context.states for state_id in required_states
    ):
        return _result("PASS", intent_id, "STATE_REQUIREMENT_MISSING", "NOT_CHECKED", method)
    current_time = _read_clock(clock)
    if current_time is None:
        return _result("PASS", intent_id, "CLOCK_UNAVAILABLE", "NOT_CHECKED", method)
    local_now = _localize(current_time, local_timezone)
    if local_now is None:
        return _result("PASS", intent_id, "TIMEZONE_UNAVAILABLE", "NOT_CHECKED", method)
    if not _inside_time_windows(intent.get("time_windows", []), local_now.timetz().replace(tzinfo=None)):
        return _result("PASS", intent_id, "TIME_WINDOW_CLOSED", "NOT_CHECKED", method)
    replies = intent.get("replies")
    if not isinstance(replies, list) or not replies:
        return _result("PASS", intent_id, "NO_REPLY_CANDIDATE", "NOT_CHECKED", method)

    key = context.state_key
    user_cooldown = intent.get("cooldown_s")
    conversation_cooldown = (
        user_cooldown if conversation_cooldown_s is None else conversation_cooldown_s
    )
    pick = random_value or random.random

    def picker(candidates: Sequence[Reply]) -> Reply:
        return _weighted_pick(candidates, pick())

    state_result = await state_store.select_reply(
        key,
        context.message_id,
        replies,
        user_cooldown_s=user_cooldown,
        conversation_cooldown_s=conversation_cooldown,
        picker=picker,
    )
    if state_result.status != "SELECTED":
        kind: RouteKind = "SUPPRESS" if state_result.status in _SUPPRESS_STATUSES else "PASS"
        return _result(
            kind,
            intent_id,
            _STATE_REASONS[state_result.status],
            state_result.status,
            method,
        )
    return DialogueResult(
        decision=_decision("DIALOGUE", intent_id, "DIALOGUE_SELECTED", method),
        reply=state_result.reply,
        state_status=state_result.status,
    )


def _find_matches(
    intents: list[object], normalized: str
) -> list[tuple[Mapping[str, Any], str]]:
    matches: list[tuple[Mapping[str, Any], str]] = []
    for intent in intents:
        if not isinstance(intent, Mapping):
            continue
        exact = intent.get("exact", [])
        patterns = intent.get("patterns", [])
        if isinstance(exact, list) and any(
            isinstance(sample, str) and _normalize(sample) == normalized for sample in exact
        ):
            matches.append((intent, "EXACT"))
        elif isinstance(patterns, list) and any(
            isinstance(pattern, str) and re.fullmatch(pattern, normalized) is not None
            for pattern in patterns
        ):
            matches.append((intent, "PATTERN"))
    return matches


def _is_negative_example(intents: list[object], normalized: str) -> bool:
    return any(
        isinstance(example, str) and _normalize(example) == normalized
        for intent in intents
        if isinstance(intent, Mapping) and isinstance(intent.get("negative", []), list)
        for example in intent.get("negative", [])
    )


def preview_intent(text: str, persona: Mapping[str, Any]) -> tuple[str, str]:
    """只查看 Lite 候选，不运行语义或读写会话状态。"""
    normalized = _normalize(text)
    intents = persona["intents"]
    if _is_negative_example(intents, normalized):
        return "PASS", "NEGATIVE_EXAMPLE"
    matches = _find_matches(intents, normalized)
    if len(matches) == 1:
        return matches[0][0]["intent_id"], matches[0][1]
    return "PASS", "AMBIGUOUS_INTENT" if matches else "NO_MATCH"


def _is_eligible_context(context: DialogueContext) -> bool:
    return (
        isinstance(context, DialogueContext)
        and context.targeted is True
        and isinstance(context.scene, str)
        and context.scene in {"private", "directed_group"}
        and context.state_key is not None
        and isinstance(context.message_id, str)
        and bool(context.message_id.strip())
        and isinstance(context.states, (set, frozenset))
    )


def _normalize(text: str) -> str:
    compatible = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", compatible).strip()


def _read_clock(clock: Callable[[], datetime] | None) -> datetime | None:
    try:
        current = (clock or (lambda: datetime.now(timezone.utc)))()
    except Exception:
        return None
    return current if isinstance(current, datetime) else None


def _localize(current: datetime, local_timezone: tzinfo) -> datetime | None:
    try:
        if current.tzinfo is None or current.utcoffset() is None:
            return current.replace(tzinfo=local_timezone)
        return current.astimezone(local_timezone)
    except (OverflowError, TypeError, ValueError):
        return None


def _inside_time_windows(windows: object, current_time: time) -> bool:
    if not isinstance(windows, list):
        return False
    if not windows:
        return True
    for window in windows:
        if not isinstance(window, Mapping):
            continue
        try:
            start = time.fromisoformat(window["start"])
            end = time.fromisoformat(window["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if start <= end and start <= current_time < end:
            return True
        if start > end and (current_time >= start or current_time < end):
            return True
    return False


def _weighted_pick(candidates: Sequence[Reply], random_value: float) -> Reply:
    if not candidates:
        raise ValueError("不能从空候选集中抽取回复")
    raw_weights = [candidate.get("weight") for candidate in candidates]
    if any(not _valid_weight(weight) for weight in raw_weights):
        raise ValueError("候选回复权重必须是有限正数")
    if type(random_value) not in (int, float) or not math.isfinite(random_value):
        raise ValueError("随机值必须是有限数")
    if not 0 <= random_value <= 1:
        raise ValueError("随机值必须位于 0 到 1 之间")
    weights = [Fraction(weight) for weight in raw_weights]
    target = Fraction(random_value) * sum(weights)
    cumulative = Fraction(0)
    for candidate, weight in zip(candidates, weights):
        cumulative += weight
        if target < cumulative:
            return candidate
    return candidates[-1]


def _valid_weight(weight: object) -> bool:
    if type(weight) is int:
        return weight > 0
    return type(weight) is float and math.isfinite(weight) and weight > 0


def _result(
    kind: RouteKind,
    intent_id: str | None,
    reason_code: str,
    state_status: str,
    method: str = "NONE",
) -> DialogueResult:
    return DialogueResult(
        decision=_decision(kind, intent_id, reason_code, method),
        reply=None,
        state_status=state_status,
    )


def _decision(
    kind: RouteKind,
    intent_id: str | None,
    reason_code: str,
    method: str,
) -> RouteDecision:
    return RouteDecision(
        kind=kind,
        intent_id=intent_id,
        method=method,
        reason_code=reason_code,
        config_version=1,
    )
