"""不依赖 AstrBot 的入站消息编排；宿主仍负责构造和发送回复。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

if __package__ == "routing":
    from dialogue.selector import DialogueContext, DialogueResult
else:
    from ..dialogue.selector import DialogueContext, DialogueResult


SemanticLookup = Callable[[str], Awaitable[str | None]]
ReadonlyMatch = tuple[str, str, tuple[str, ...]]


class _IntentMatch(Protocol):
    @property
    def intent(self) -> str: ...


class _SelectDialogue(Protocol):
    def __call__(
        self, text: str, context: DialogueContext, *, semantic: SemanticLookup | None = None,
    ) -> Awaitable[DialogueResult]: ...


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """为一条消息绑定宿主操作；不把宿主事件交给编排层。"""

    context: Callable[[], DialogueContext | None]
    text: Callable[[], str]
    original_text: Callable[[DialogueContext], str]
    dispatch_readonly: Callable[[DialogueContext], Awaitable[bool]]
    dispatch_match: Callable[[DialogueContext, ReadonlyMatch], Awaitable[bool]]
    suppress_model: Callable[[], None]


@dataclass(frozen=True, slots=True)
class InboundRuntime:
    """随事件读取当前服务，避免在跨 await 的卸载期间持有旧状态。"""

    terminated: Callable[[], bool]
    enabled: Callable[[], bool]
    dialogue_settings: Callable[[], tuple[bool, tuple[str, ...]]]
    readonly_scope_allows: Callable[[DialogueContext], bool]
    select_dialogue: _SelectDialogue
    semantic_available: Callable[[], bool]
    classify_detail: Callable[[str], Awaitable[_IntentMatch | None]]
    record: Callable[[str, str], None]


def _dialogue_allowed(context: DialogueContext, enabled: bool, scope: tuple[str, ...]) -> bool:
    # 对话的空范围默认开放；只读服务自己的空范围不开放。
    return enabled and (
        not scope
        or scope == ("*",)
        or (
            (context.platform, context.bot, context.user_id) == scope[:3]
            and (context.scene == "private" or context.conversation == scope[3])
        )
    )


async def route_inbound(message: InboundMessage, runtime: InboundRuntime) -> str | None:
    """按只读规则、原生命令、Lite 和共享语义的顺序处理入站消息。"""
    if runtime.terminated():
        return None
    if not runtime.enabled():
        runtime.record("policy", "FEATURE_DISABLED")
        return None

    context = message.context()
    if context is None or not context.targeted:
        runtime.record("route", "EVENT_NOT_ELIGIBLE")
        return None
    if await message.dispatch_readonly(context):
        # 目标服务已负责发送，宿主事件入口不能再 yield 一份。
        return None

    # 唤醒阶段可能剥掉斜杠，原生命令不能再次当作自然语言分类。
    platform_text = message.original_text(context)
    if (platform_text or message.text()).lstrip().startswith(("/", "／", "#", "🦌")):
        runtime.record("route", "FORMAL_COMMAND")
        return None

    dialogue_allowed = _dialogue_allowed(context, *runtime.dialogue_settings())
    if dialogue_allowed:
        result = await runtime.select_dialogue(message.text(), context)
        if runtime.terminated():
            return None
        if result.state_status == "DUPLICATE_MESSAGE":
            message.suppress_model()
        if result.decision.kind == "DIALOGUE" and result.reply is not None:
            runtime.record("route", result.decision.reason_code)
            message.suppress_model()
            return str(result.reply["text"])
        if not runtime.semantic_available() or not context.targeted:
            runtime.record("route", result.decision.reason_code)
            return None
    elif not runtime.semantic_available() or not runtime.readonly_scope_allows(context):
        return None

    return await _route_semantic(message, runtime, context, dialogue_allowed=dialogue_allowed)


async def _route_semantic(
    message: InboundMessage,
    runtime: InboundRuntime,
    context: DialogueContext,
    *,
    dialogue_allowed: bool,
) -> str | None:
    # 只编码一次。规则未命中的对话选择器复用该意图，不再次调用模型。
    raw_text = message.text().strip()
    match = await runtime.classify_detail(raw_text)
    if runtime.terminated() or match is None:
        if dialogue_allowed:
            runtime.record("route", "PASS")
        return None
    if match.intent.startswith("cmd:"):
        if __package__ == "routing":
            from semantic.model import resolve_semantic_command
        else:
            from ..semantic.model import resolve_semantic_command

        resolved = resolve_semantic_command(match.intent, raw_text)
        if resolved is not None and await message.dispatch_match(context, resolved):
            return None
        if dialogue_allowed:
            runtime.record("route", "PASS")
        return None
    if not dialogue_allowed:
        return None

    async def _reuse_semantic(_text: str) -> str:
        return match.intent

    result = await runtime.select_dialogue(message.text(), context, semantic=_reuse_semantic)
    # 保留已有的记录时机：语义选择完成后先记诊断，再决定能否回复。
    runtime.record("route", result.decision.reason_code)
    if runtime.terminated():
        return None
    if result.state_status == "DUPLICATE_MESSAGE":
        message.suppress_model()
    if result.decision.kind != "DIALOGUE" or result.reply is None:
        return None
    message.suppress_model()
    return str(result.reply["text"])
