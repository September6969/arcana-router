"""只保存固定原因码的聚合诊断计数。"""

from __future__ import annotations

from collections import Counter
from threading import Lock


_CATEGORIES = frozenset({"route", "policy", "idempotency", "dispatch"})
_REASON_CODES = frozenset(
    {
        "FORMAL_COMMAND",
        "PROTECTED_COMMAND",
        "MATCHED_COMMAND",
        "DRY_RUN_COMMAND",
        "POLICY_ALLOWED",
        "FEATURE_DISABLED",
        "INTENT_DISABLED",
        "EVENT_NOT_ELIGIBLE",
        "PERMISSION_DENIED",
        "HIGH_RISK_CONFIRMATION_REQUIRED",
        "MANAGEMENT_DISABLED",
        "CONFIG_VERSION_CHANGED",
        "PROTOCOL_VERSION_MISMATCH",
        "UNKNOWN_COMMAND_SPEC",
        "REQUEST_SPEC_MISMATCH",
        "REQUEST_KEY_MISMATCH",
        "FUZZY_DISABLED",
        "SEMANTIC_DISABLED",
        "PERMISSION_STATE_UNAVAILABLE",
        "RESERVED",
        "DUPLICATE_IN_PROGRESS",
        "DUPLICATE_COMPLETED",
        "UNKNOWN_RESULT",
        "UNSAFE_IDEMPOTENCY_KEY",
        "EVENT_NOT_PROVEN_NEW",
        "RETRY_WINDOW_UNVERIFIED",
        "READONLY_SERVICE_UNAVAILABLE",
        "IDEMPOTENCY_CAPACITY_FULL",
        "DRY_RUN_ONLY",
        "EXECUTED",
        "EXECUTION_EXCEPTION",
        "READONLY_QUERY_TIMEOUT",
        "READONLY_SEND_FAILED",
        "INVALID_EXECUTOR_OUTCOME",
        "IDEMPOTENCY_STATE_LOST",
        "OTHER",
    }
)


class AggregateDiagnostics:
    """只记录固定维度计数；API 不接收消息、UID、会话或凭据。"""

    def __init__(self) -> None:
        self._counts: Counter[tuple[str, str]] = Counter()
        self._lock = Lock()

    def record(self, category: str, reason_code: str) -> None:
        safe_category = category if category in _CATEGORIES else "dispatch"
        safe_reason = reason_code if reason_code in _REASON_CODES else "OTHER"
        with self._lock:
            self._counts[(safe_category, safe_reason)] += 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                f"{category}.{reason_code}": count
                for (category, reason_code), count in sorted(self._counts.items())
            }
