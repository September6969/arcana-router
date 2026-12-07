"""独立角色包的离线结构与引用校验。"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any


_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_SCENES = frozenset({"private", "directed_group"})
_TOP_LEVEL_KEYS = frozenset({"schema_version", "persona_id", "states", "intents"})
_INTENT_KEYS = frozenset(
    {
        "intent_id",
        "exact",
        "patterns",
        "positive",
        "negative",
        "scenes",
        "time_windows",
        "cooldown_s",
        "state_refs",
        "replies",
    }
)
_REPLY_KEYS = frozenset({"reply_id", "text", "weight", "source"})
_TIME_WINDOW_KEYS = frozenset({"start", "end"})


class PersonaValidationError(ValueError):
    """包含可定位字段路径的角色包校验错误。"""

    def __init__(self, errors: list[str] | tuple[str, ...]) -> None:
        self.errors = tuple(errors)
        super().__init__("角色包校验失败：" + "；".join(self.errors))


def validate_persona(payload: object) -> dict[str, Any]:
    """校验内存中的角色包并返回原对象，不改写作者内容。"""
    errors: list[str] = []
    if not isinstance(payload, dict):
        raise PersonaValidationError(("$: 必须是 JSON 对象",))

    _check_keys(payload, _TOP_LEVEL_KEYS, {"schema_version", "persona_id", "intents"}, "$", errors)
    if type(payload.get("schema_version")) is not int or payload.get("schema_version") != 1:
        errors.append("schema_version: 必须为整数 1")
    _require_text(payload.get("persona_id"), "persona_id", errors)

    states = payload.get("states", [])
    state_ids: set[str] = set()
    if not isinstance(states, list):
        errors.append("states: 必须是字符串数组")
    else:
        for index, state_id in enumerate(states):
            path = f"states[{index}]"
            if not _valid_id(state_id):
                errors.append(f"{path}: 必须是有效状态 ID")
            elif state_id in state_ids:
                errors.append(f"{path}: 重复状态 ID '{state_id}'")
            else:
                state_ids.add(state_id)

    intents = payload.get("intents")
    if not isinstance(intents, list) or not intents:
        errors.append("intents: 必须是非空数组")
        intents = []

    intent_ids: set[str] = set()
    for index, intent in enumerate(intents):
        if isinstance(intent, dict) and _valid_id(intent.get("intent_id")):
            intent_id = intent["intent_id"]
            if intent_id in intent_ids:
                errors.append(f"intents[{intent_id}]: 重复 intent_id '{intent_id}'")
            else:
                intent_ids.add(intent_id)

    reply_ids: dict[str, str] = {}
    for index, intent in enumerate(intents):
        if not isinstance(intent, dict):
            errors.append(f"intents[{index}]: 必须是 JSON 对象")
            continue

        raw_intent_id = intent.get("intent_id")
        if _valid_id(raw_intent_id):
            intent_id = raw_intent_id
            intent_path = f"intents[{intent_id}]"
        else:
            intent_id = None
            intent_path = f"intents[{index}]"
            errors.append(f"{intent_path}.intent_id: 必须是有效 ID")
        _check_keys(intent, _INTENT_KEYS, _INTENT_KEYS - {"state_refs"}, intent_path, errors)

        exact = _string_list(intent.get("exact"), f"{intent_path}.exact", errors)
        patterns = _string_list(intent.get("patterns"), f"{intent_path}.patterns", errors)
        if not exact and not patterns:
            errors.append(f"{intent_path}: exact 与 patterns 至少有一项非空")
        for pattern_index, pattern in enumerate(patterns):
            try:
                re.compile(pattern)
            except re.error:
                errors.append(f"{intent_path}.patterns[{pattern_index}]: 正则模式无效")

        _string_list(intent.get("positive"), f"{intent_path}.positive", errors, minimum=1)
        _string_list(intent.get("negative"), f"{intent_path}.negative", errors, minimum=1)
        _validate_scenes(intent.get("scenes"), intent_path, errors)
        _validate_time_windows(intent.get("time_windows"), intent_path, errors)

        cooldown = intent.get("cooldown_s")
        if type(cooldown) is not int or cooldown < 0:
            errors.append(f"{intent_path}.cooldown_s: 必须是非负整数")

        state_refs = intent.get("state_refs", [])
        if not isinstance(state_refs, list):
            errors.append(f"{intent_path}.state_refs: 必须是状态 ID 数组")
        else:
            seen_refs: set[str] = set()
            for ref_index, state_ref in enumerate(state_refs):
                ref_path = f"{intent_path}.state_refs[{ref_index}]"
                if not _valid_id(state_ref):
                    errors.append(f"{ref_path}: 必须是有效状态 ID")
                elif state_ref in seen_refs:
                    errors.append(f"{ref_path}: 重复状态引用 '{state_ref}'")
                elif state_ref not in state_ids:
                    errors.append(f"{ref_path}: 悬空状态引用 '{state_ref}'")
                else:
                    seen_refs.add(state_ref)

        replies = intent.get("replies")
        if not isinstance(replies, list) or not replies:
            errors.append(f"{intent_path}.replies: 必须是非空数组")
            continue

        for reply_index, reply in enumerate(replies):
            if not isinstance(reply, dict):
                errors.append(f"{intent_path}.replies[{reply_index}]: 必须是 JSON 对象")
                continue
            raw_reply_id = reply.get("reply_id")
            if _valid_id(raw_reply_id):
                reply_id = raw_reply_id
                reply_path = f"{intent_path}.replies[{reply_id}]"
                first_intent = reply_ids.get(reply_id)
                if first_intent is not None:
                    errors.append(
                        f"{reply_path}: 重复 reply_id '{reply_id}'（首次位于 intents[{first_intent}]）"
                    )
                else:
                    reply_ids[reply_id] = intent_id or str(index)
            else:
                reply_path = f"{intent_path}.replies[{reply_index}]"
                errors.append(f"{reply_path}.reply_id: 必须是有效 ID")
            _check_keys(reply, _REPLY_KEYS, _REPLY_KEYS, reply_path, errors)

            text = reply.get("text")
            if not isinstance(text, str) or not text.strip():
                errors.append(f"{reply_path}.text: 不得为空或只含空白")
            weight = reply.get("weight")
            valid_weight = (
                type(weight) is int and weight > 0
            ) or (
                type(weight) is float and math.isfinite(weight) and weight > 0
            )
            if not valid_weight:
                errors.append(f"{reply_path}.weight: 必须是有限正数")
            source = reply.get("source")
            if not isinstance(source, str) or not source.strip():
                errors.append(f"{reply_path}.source: 来源必填且不得为空")

    if errors:
        raise PersonaValidationError(errors)
    return payload


def load_persona(path: str | Path) -> dict[str, Any]:
    """以 UTF-8 从本地文件载入角色包并执行同一套离线校验。"""
    source_path = Path(path)
    try:
        with source_path.open("r", encoding="utf-8") as source_file:
            payload = json.load(source_file)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PersonaValidationError((f"文件 '{source_path}': 无法读取有效 UTF-8 JSON",)) from exc
    return validate_persona(payload)


def _check_keys(
    value: dict[str, Any],
    allowed: frozenset[str],
    required: set[str] | frozenset[str],
    path: str,
    errors: list[str],
) -> None:
    for key in sorted(required - value.keys()):
        errors.append(f"{path}.{key}: 缺少必填字段")
    for key in sorted(value.keys() - allowed):
        errors.append(f"{path}.{key}: 未知字段")


def _require_text(value: object, path: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{path}: 必须是非空字符串")


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and _ID_PATTERN.fullmatch(value) is not None


def _string_list(
    value: object,
    path: str,
    errors: list[str],
    *,
    minimum: int = 0,
) -> list[str]:
    if not isinstance(value, list):
        errors.append(f"{path}: 必须是字符串数组")
        return []
    if len(value) < minimum:
        errors.append(f"{path}: 至少需要 {minimum} 项")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{path}[{index}]: 必须是非空字符串")
        else:
            result.append(item)
    return result


def _validate_scenes(value: object, intent_path: str, errors: list[str]) -> None:
    path = f"{intent_path}.scenes"
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: 必须是非空场景数组")
        return
    seen: set[str] = set()
    for index, scene in enumerate(value):
        if not isinstance(scene, str) or scene not in _SCENES:
            errors.append(f"{path}[{index}]: 场景模式无效")
        elif scene in seen:
            errors.append(f"{path}[{index}]: 重复场景 '{scene}'")
        else:
            seen.add(scene)


def _validate_time_windows(value: object, intent_path: str, errors: list[str]) -> None:
    path = f"{intent_path}.time_windows"
    if not isinstance(value, list):
        errors.append(f"{path}: 必须是时段数组，空数组表示全天")
        return
    for index, window in enumerate(value):
        window_path = f"{path}[{index}]"
        if not isinstance(window, dict):
            errors.append(f"{window_path}: 必须是包含 start/end 的对象")
            continue
        _check_keys(window, _TIME_WINDOW_KEYS, _TIME_WINDOW_KEYS, window_path, errors)
        for boundary in ("start", "end"):
            clock = window.get(boundary)
            if not isinstance(clock, str) or _TIME_PATTERN.fullmatch(clock) is None:
                errors.append(f"{window_path}.{boundary}: 必须是 24 小时制 HH:MM")
