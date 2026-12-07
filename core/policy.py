"""命令权限、风险、dry-run 与一次性派发策略。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from core.contracts import (
    CommandRequest,
    CommandSpec,
    DispatchStatus,
    DispatchOutcome,
    RouteDecision,
    RouteKind,
)
from core.diagnostics import AggregateDiagnostics
from core.idempotency import IdempotencyKey, IdempotencyStore, Reservation


@dataclass(frozen=True)
class PermissionSnapshot:
    """一次同步读取的当前开关、定向范围和权限快照。"""

    feature_enabled: bool
    targeted: bool
    enabled_intents: frozenset[str]
    authorized_intents: frozenset[str] = frozenset()
    config_version: int = 1


@dataclass(frozen=True)
class GuardedDispatch:
    """派发判定与执行结果；dry-run 和拒绝路径没有执行结果。"""

    decision: RouteDecision
    outcome: DispatchOutcome | None
    executed: bool
    reservation_status: str


Executor = Callable[[CommandRequest], Awaitable[DispatchOutcome]]
PermissionCheck = Callable[[], PermissionSnapshot]


def evaluate_policy(
    decision: RouteDecision,
    spec: CommandSpec | None,
    permissions: PermissionSnapshot,
    *,
    dry_run: bool = False,
) -> RouteDecision:
    """纯函数门控；R2/R3 永不返回可执行 COMMAND。"""
    if decision.kind != "COMMAND":
        return decision
    if spec is None or not spec.intent_id or not spec.owner:
        return _copy_decision(decision, kind="PASS", reason_code="UNKNOWN_COMMAND_SPEC", clear_intent=True)
    if decision.intent_id != spec.intent_id or decision.config_version != permissions.config_version:
        reason = "REQUEST_SPEC_MISMATCH" if decision.intent_id != spec.intent_id else "CONFIG_VERSION_CHANGED"
        return _copy_decision(decision, kind="PASS", reason_code=reason, clear_intent=True)
    if spec.protocol_version != 1:
        return _copy_decision(decision, kind="PASS", reason_code="PROTOCOL_VERSION_MISMATCH", clear_intent=True)
    if not permissions.feature_enabled:
        return _copy_decision(decision, kind="PASS", reason_code="FEATURE_DISABLED", clear_intent=True)
    if spec.intent_id not in permissions.enabled_intents:
        return _copy_decision(decision, kind="PASS", reason_code="INTENT_DISABLED", clear_intent=True)
    if not permissions.targeted:
        return _copy_decision(decision, kind="PASS", reason_code="EVENT_NOT_ELIGIBLE", clear_intent=True)
    if decision.method in {"PINYIN", "EDIT_DISTANCE"} and not spec.allow_fuzzy:
        return _copy_decision(decision, kind="PASS", reason_code="FUZZY_DISABLED", clear_intent=True)
    if decision.method == "SEMANTIC" and not spec.allow_semantic:
        return _copy_decision(decision, kind="PASS", reason_code="SEMANTIC_DISABLED", clear_intent=True)
    if spec.risk == "R3":
        return _copy_decision(decision, kind="REJECT", reason_code="MANAGEMENT_DISABLED")
    if spec.risk == "R2":
        return _copy_decision(decision, kind="CLARIFY", reason_code="HIGH_RISK_CONFIRMATION_REQUIRED")
    if spec.risk == "R1" and spec.intent_id not in permissions.authorized_intents:
        return _copy_decision(decision, kind="REJECT", reason_code="PERMISSION_DENIED")
    if dry_run:
        return _copy_decision(decision, kind="COMMAND", reason_code="DRY_RUN_COMMAND")
    return _copy_decision(decision, kind="COMMAND", reason_code="POLICY_ALLOWED")


def _copy_decision(
    decision: RouteDecision,
    *,
    kind: RouteKind,
    reason_code: str,
    clear_intent: bool = False,
) -> RouteDecision:
    return RouteDecision(
        kind=kind,
        intent_id=None if clear_intent else decision.intent_id,
        method=decision.method,
        reason_code=reason_code,
        arg_spans=decision.arg_spans,
        margin=decision.margin,
        config_version=decision.config_version,
    )


async def dispatch_guarded(
    decision: RouteDecision,
    spec: CommandSpec | None,
    request: CommandRequest,
    *,
    permission_check: PermissionCheck,
    idempotency_store: IdempotencyStore | None,
    idempotency_key: IdempotencyKey | None,
    executor: Executor,
    fresh_event_proven: bool = False,
    dry_run: bool = False,
    diagnostics: AggregateDiagnostics | None = None,
) -> GuardedDispatch:
    """重查权限、先占幂等槽，再调用目标；dry-run 不占槽也不调用目标。"""
    if spec is None:
        failed = _copy_decision(decision, kind="PASS", reason_code="UNKNOWN_COMMAND_SPEC", clear_intent=True)
        return _not_executed(failed)
    if request.intent_id != spec.intent_id or request.protocol_version != spec.protocol_version:
        failed = _copy_decision(decision, kind="PASS", reason_code="REQUEST_SPEC_MISMATCH", clear_intent=True)
        return _not_executed(failed)
    if idempotency_key is not None and request.request_id != idempotency_key.message_id:
        failed = _copy_decision(decision, kind="PASS", reason_code="REQUEST_KEY_MISMATCH", clear_intent=True)
        return _not_executed(failed)

    current = _read_permissions(permission_check)
    if current is None:
        failed = _copy_decision(decision, kind="PASS", reason_code="PERMISSION_STATE_UNAVAILABLE", clear_intent=True)
        return _not_executed(failed, status="UNAVAILABLE")
    authorized = evaluate_policy(decision, spec, current, dry_run=dry_run)
    if diagnostics:
        diagnostics.record("policy", authorized.reason_code)
    if authorized.kind != "COMMAND":
        return _not_executed(authorized)
    if dry_run:
        if diagnostics:
            diagnostics.record("dispatch", "DRY_RUN_ONLY")
        return GuardedDispatch(authorized, None, False, "DRY_RUN")

    if idempotency_store is None:
        suppressed = _copy_decision(
            authorized,
            kind="SUPPRESS",
            reason_code="RETRY_WINDOW_UNVERIFIED",
        )
        return _not_executed(suppressed, reservation_status="WINDOW_UNVERIFIED")

    reservation = await idempotency_store.reserve(
        idempotency_key,
        fresh_event_proven=fresh_event_proven,
    )
    if diagnostics:
        diagnostics.record("idempotency", reservation.reason_code)
    if not reservation.reserved:
        suppressed = _copy_decision(
            authorized,
            kind="SUPPRESS",
            reason_code=reservation.reason_code,
        )
        return _not_executed(suppressed, reservation_status=reservation.status)

    latest = _read_permissions(permission_check)
    if latest is None:
        await idempotency_store.finish(reservation, "FAILED_BEFORE_EXEC")
        failed = _copy_decision(authorized, kind="REJECT", reason_code="PERMISSION_STATE_UNAVAILABLE")
        return _not_executed(failed, status="UNAVAILABLE", reservation_status="RESERVED_THEN_DENIED")
    rechecked = evaluate_policy(decision, spec, latest)
    if diagnostics:
        diagnostics.record("policy", rechecked.reason_code)
    if rechecked.kind != "COMMAND":
        await idempotency_store.finish(reservation, "DENIED")
        return _not_executed(rechecked, reservation_status="RESERVED_THEN_DENIED")

    dispatch_reason = "EXECUTED"
    try:
        outcome = await executor(request)
        if not isinstance(outcome, DispatchOutcome):
            outcome = DispatchOutcome("UNKNOWN", "NONE", "INVALID_EXECUTOR_OUTCOME")
            dispatch_reason = "INVALID_EXECUTOR_OUTCOME"
        elif outcome.status == "UNKNOWN":
            dispatch_reason = "UNKNOWN_RESULT"
    except asyncio.CancelledError:
        await asyncio.shield(idempotency_store.finish(reservation, "UNKNOWN"))
        if diagnostics:
            diagnostics.record("dispatch", "UNKNOWN_RESULT")
        raise
    except Exception:
        outcome = DispatchOutcome("UNKNOWN", "NONE", "EXECUTION_EXCEPTION")
        dispatch_reason = "EXECUTION_EXCEPTION"

    finished = await idempotency_store.finish(reservation, outcome.status)
    if not finished:
        outcome = DispatchOutcome("UNKNOWN", "NONE", "IDEMPOTENCY_STATE_LOST")
        dispatch_reason = "IDEMPOTENCY_STATE_LOST"
    if diagnostics:
        diagnostics.record("dispatch", dispatch_reason)
    return GuardedDispatch(rechecked, outcome, True, "RESERVED")


def _read_permissions(permission_check: PermissionCheck) -> PermissionSnapshot | None:
    try:
        snapshot = permission_check()
    except Exception:
        return None
    return snapshot if isinstance(snapshot, PermissionSnapshot) else None


def _not_executed(
    decision: RouteDecision,
    *,
    status: DispatchStatus | None = None,
    reservation_status: str = "NOT_RESERVED",
) -> GuardedDispatch:
    resolved_status = status or (
        "DENIED" if decision.kind in {"REJECT", "CLARIFY"} else "FAILED_BEFORE_EXEC"
    )
    outcome = DispatchOutcome(
        status=resolved_status,
        reply_owner="NONE",
        reason_code=decision.reason_code,
    )
    return GuardedDispatch(decision, outcome, False, reservation_status)
