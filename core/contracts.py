"""Arcana Router 的跨模块数据契约。"""

from dataclasses import dataclass
from typing import Literal


RouteKind = Literal["PASS", "COMMAND", "DIALOGUE", "CLARIFY", "SUPPRESS", "REJECT"]
RiskLevel = Literal["R0", "R1", "R2", "R3"]
DispatchStatus = Literal["OK", "DENIED", "UNAVAILABLE", "FAILED_BEFORE_EXEC", "UNKNOWN"]
ReplyOwner = Literal["TARGET", "NONE"]


@dataclass(frozen=True)
class RouteDecision:
    """一次纯路由判断；参数 span 指向未经改写的原始文本。"""

    kind: RouteKind
    intent_id: str | None
    method: str
    reason_code: str
    arg_spans: tuple[tuple[int, int], ...] = ()
    margin: float | None = None
    config_version: int = 1


@dataclass(frozen=True)
class CommandSpec:
    """目标插件声明的窄命令能力。"""

    protocol_version: int
    intent_id: str
    owner: str
    canonical_command: str
    aliases: tuple[str, ...]
    parameters: tuple[str, ...]
    risk: RiskLevel
    allow_fuzzy: bool
    allow_semantic: bool


@dataclass(frozen=True)
class CommandRequest:
    """交给目标插件的请求；event 保留宿主对象，不做序列化。"""

    protocol_version: int
    request_id: str
    intent_id: str
    args: tuple[str, ...]
    event: object


@dataclass(frozen=True)
class DispatchOutcome:
    """目标插件的执行结果与回复所有权。"""

    status: DispatchStatus
    reply_owner: ReplyOwner
    reason_code: str
