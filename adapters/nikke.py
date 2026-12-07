"""NIKKE 的 C 路线只读分类器；保留正式入口且不接入业务执行。"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from core.contracts import RouteDecision


Owner = Literal["NIKKE", "NONE"]


class NikkeCatalogError(ValueError):
    """NIKKE 能力目录不符合关闭执行的 C 路线契约。"""


@dataclass(frozen=True)
class NikkeCapability:
    """只包含正式命令说明和 dry-run 建议，不含可调用目标 handler。"""

    intent_id: str
    canonical_command: str
    typo_aliases: tuple[str, ...]
    dry_run_suggestion: str
    execution_enabled: bool


@dataclass(frozen=True)
class NikkeRouteResult:
    """路由观察结果；C 路线从不调用业务或平台发送端。"""

    decision: RouteDecision
    suggestion: str | None
    target_owner: Owner
    business_called: bool = False
    message_sent: bool = False


class NikkeAdapter:
    """对正式前缀保持 PASS；错拼只在明确 dry-run 时返回正式命令建议。"""

    def __init__(self, catalog_path: str | Path | None = None) -> None:
        path = Path(catalog_path) if catalog_path is not None else _default_catalog_path()
        formal_prefixes, self._capabilities = _load_catalog(path)
        self._formal_prefixes = tuple(_normalize(prefix) for prefix in formal_prefixes)
        self._aliases = {
            _normalize(alias): capability
            for capability in self._capabilities
            for alias in capability.typo_aliases
        }

    def classify(self, text: object, *, dry_run: bool = False) -> NikkeRouteResult:
        """分类输入但不改写或发送；dry_run 只应由已授权的管理入口调用。"""
        if not isinstance(text, str) or not text.strip():
            return _pass("EMPTY_INPUT", "NONE")

        normalized = _normalize(text)
        if any(normalized.startswith(prefix) for prefix in self._formal_prefixes):
            return _pass("FORMAL_COMMAND_PASSTHROUGH", "NIKKE", method="FORMAL_PREFIX")

        capability = self._aliases.get(normalized)
        if capability is None:
            return _pass("NO_MATCH", "NONE")
        if dry_run is not True:
            return _pass("AUTOMATIC_ROUTE_DISABLED", "NONE", method="EXPLICIT_ALIAS")
        return NikkeRouteResult(
            decision=_decision("PASS", "DRY_RUN_SUGGESTION", "EXPLICIT_ALIAS"),
            suggestion=capability.dry_run_suggestion,
            target_owner="NONE",
        )


def _default_catalog_path() -> Path:
    return Path(__file__).parents[1] / "data" / "commands" / "nikke.json"


def _load_catalog(path: Path) -> tuple[tuple[str, ...], tuple[NikkeCapability, ...]]:
    try:
        with path.open("r", encoding="utf-8") as catalog_file:
            raw = json.load(catalog_file)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise NikkeCatalogError(f"无法读取 UTF-8 命令目录：{path}") from exc

    if not isinstance(raw, dict):
        raise NikkeCatalogError("命令目录根节点必须是对象")
    allowed_root = {"schema_version", "route", "formal_prefixes", "capabilities"}
    if raw.keys() - allowed_root:
        raise NikkeCatalogError("命令目录包含未知字段")
    if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
        raise NikkeCatalogError("命令目录版本无效")
    if raw.get("route") != "C":
        raise NikkeCatalogError("NIKKE 适配器只允许在 C 路线下加载")

    formal_prefixes = raw.get("formal_prefixes")
    if not _nonempty_strings(formal_prefixes) or len(set(formal_prefixes)) != len(formal_prefixes):
        raise NikkeCatalogError("formal_prefixes 必须是无重复的非空字符串数组")
    raw_capabilities = raw.get("capabilities")
    if not isinstance(raw_capabilities, list) or not raw_capabilities:
        raise NikkeCatalogError("capabilities 必须是非空数组")

    capabilities: list[NikkeCapability] = []
    seen_intents: set[str] = set()
    seen_aliases: set[str] = set()
    for index, raw_capability in enumerate(raw_capabilities):
        if not isinstance(raw_capability, dict):
            raise NikkeCatalogError(f"capabilities[{index}] 必须是对象")
        allowed_capability = {
            "intent_id",
            "owner_plugin",
            "canonical_command",
            "typo_aliases",
            "dry_run_suggestion",
            "execution_enabled",
        }
        if raw_capability.keys() - allowed_capability:
            raise NikkeCatalogError(f"capabilities[{index}] 包含未知字段")
        intent_id = raw_capability.get("intent_id")
        owner = raw_capability.get("owner_plugin")
        canonical = raw_capability.get("canonical_command")
        aliases = raw_capability.get("typo_aliases")
        suggestion = raw_capability.get("dry_run_suggestion")
        execution_enabled = raw_capability.get("execution_enabled")
        if not isinstance(intent_id, str) or not intent_id or intent_id in seen_intents:
            raise NikkeCatalogError(f"capabilities[{index}] intent_id 缺失或重复")
        if owner != "NIKKE":
            raise NikkeCatalogError(f"capabilities[{intent_id}] 所有者必须是 NIKKE")
        if not isinstance(canonical, str) or not canonical.strip():
            raise NikkeCatalogError(f"capabilities[{intent_id}] canonical_command 缺失")
        if not isinstance(suggestion, str) or not suggestion.strip():
            raise NikkeCatalogError(f"capabilities[{intent_id}] dry_run_suggestion 缺失")
        if not any(
            _normalize(suggestion).startswith(_normalize(prefix)) for prefix in formal_prefixes
        ):
            raise NikkeCatalogError(f"capabilities[{intent_id}] 建议必须使用正式命令前缀")
        if not _nonempty_strings(aliases):
            raise NikkeCatalogError(f"capabilities[{intent_id}] typo_aliases 必须是非空字符串数组")
        if execution_enabled is not False:
            raise NikkeCatalogError(f"capabilities[{intent_id}] 的执行开关必须关闭")

        normalized_aliases = {_normalize(alias) for alias in aliases}
        if len(normalized_aliases) != len(aliases) or seen_aliases.intersection(normalized_aliases):
            raise NikkeCatalogError(f"capabilities[{intent_id}] typo_aliases 冲突")
        if any(
            alias.startswith(_normalize(prefix))
            for alias in normalized_aliases
            for prefix in formal_prefixes
        ):
            raise NikkeCatalogError(f"capabilities[{intent_id}] 错拼别名与正式前缀冲突")
        seen_intents.add(intent_id)
        seen_aliases.update(normalized_aliases)
        capabilities.append(
            NikkeCapability(
                intent_id=intent_id,
                canonical_command=canonical,
                typo_aliases=tuple(aliases),
                dry_run_suggestion=suggestion,
                execution_enabled=False,
            )
        )
    return tuple(formal_prefixes), tuple(capabilities)


def _nonempty_strings(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(
        isinstance(item, str) and bool(item.strip()) for item in value
    )


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _pass(reason_code: str, owner: Owner, *, method: str = "NONE") -> NikkeRouteResult:
    return NikkeRouteResult(
        decision=_decision("PASS", reason_code, method),
        suggestion=None,
        target_owner=owner,
    )


def _decision(kind: Literal["PASS"], reason_code: str, method: str) -> RouteDecision:
    return RouteDecision(
        kind=kind,
        intent_id=None,
        method=method,
        reason_code=reason_code,
        config_version=1,
    )
