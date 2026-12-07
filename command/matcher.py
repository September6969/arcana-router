"""不依赖 AstrBot、模型或业务服务的 Lite 命令匹配器。"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping, Sequence

from core.contracts import CommandSpec, RouteDecision, RouteKind


PROTOCOL_VERSION = 1
_DEFAULT_PREFIXES = ("/", "#")
_OPEN_QUOTES = frozenset("\"'“‘「『《")
_NEGATION_MARKERS = ("不要", "别", "不必", "不需要", "无需", "不想")
_NEGATION_PHRASES = ("不要执行", "不要查询", "不要查", "别执行", "别查询", "别查")
_COMPOUND_MARKERS = ("然后", "并且", "同时", "顺便", "以及", "另外")
_QUOTE_PAIRS = {"\"": "\"", "'": "'", "“": "”", "‘": "’", "「": "」", "『": "』"}


def _normalized_view(value: str) -> tuple[str, tuple[tuple[int, int], ...]]:
    """逐字符归一化，同时记录每个归一化字符对应的原文区间。"""
    output: list[str] = []
    spans: list[tuple[int, int]] = []
    for index, char in enumerate(value):
        folded = unicodedata.normalize("NFKC", char).casefold()
        for item in folded:
            if item.isspace():
                if output and output[-1] == " ":
                    spans[-1] = (spans[-1][0], index + 1)
                else:
                    output.append(" ")
                    spans.append((index, index + 1))
            else:
                output.append(item)
                spans.append((index, index + 1))
    return "".join(output), tuple(spans)


def _normalize(value: str) -> str:
    normalized, _ = _normalized_view(value)
    return normalized.strip()


def _command_form(value: str, prefixes: Sequence[str]) -> str:
    form = _normalize(value)
    normalized_prefixes = tuple(_normalize(prefix) for prefix in prefixes)
    for prefix in normalized_prefixes:
        if prefix and form.startswith(prefix):
            form = form[len(prefix):].lstrip()
            break
    return form


def _starts_command(text: str, command: str) -> bool:
    return bool(command) and text.startswith(command) and (
        len(text) == len(command) or text[len(command)] == " "
    )


def _decision(
    reason_code: str,
    *,
    kind: RouteKind = "PASS",
    intent_id: str | None = None,
    method: str = "NONE",
    arg_spans: tuple[tuple[int, int], ...] = (),
    margin: float | None = None,
) -> RouteDecision:
    return RouteDecision(
        kind=kind,
        intent_id=intent_id,
        method=method,
        reason_code=reason_code,
        arg_spans=arg_spans,
        margin=margin,
    )


def _argument_spans(
    raw_text: str,
    normalized_spans: tuple[tuple[int, int], ...],
    command_end: int,
) -> tuple[tuple[tuple[int, int], ...], bool]:
    if command_end <= 0 or command_end > len(normalized_spans):
        return (), True
    raw_cursor = normalized_spans[command_end - 1][1]
    spans: list[tuple[int, int]] = []
    while raw_cursor < len(raw_text):
        while raw_cursor < len(raw_text) and raw_text[raw_cursor].isspace():
            raw_cursor += 1
        if raw_cursor >= len(raw_text):
            break
        start = raw_cursor
        closing_quote = _QUOTE_PAIRS.get(raw_text[raw_cursor])
        if closing_quote:
            raw_cursor += 1
            while raw_cursor < len(raw_text):
                if raw_text[raw_cursor] == "\\" and raw_cursor + 1 < len(raw_text):
                    raw_cursor += 2
                    continue
                if raw_text[raw_cursor] == closing_quote:
                    raw_cursor += 1
                    break
                raw_cursor += 1
            else:
                return tuple(spans), False
        else:
            while raw_cursor < len(raw_text) and not raw_text[raw_cursor].isspace():
                raw_cursor += 1
        spans.append((start, raw_cursor))
    return tuple(spans), True


def _bounded_distance(left: str, right: str, limit: int = 1) -> int:
    """计算小上限编辑距离；超过上限时立即返回 limit+1。"""
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for row, left_char in enumerate(left, start=1):
        current = [row]
        row_minimum = row
        for column, right_char in enumerate(right, start=1):
            current.append(
                min(
                    current[column - 1] + 1,
                    previous[column] + 1,
                    previous[column - 1] + (left_char != right_char),
                )
            )
            row_minimum = min(row_minimum, current[-1])
        if row_minimum > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _owners(matches: Sequence[tuple[CommandSpec, str, int]]) -> set[CommandSpec]:
    return {spec for spec, _, _ in matches}


def _route_match(
    raw_text: str,
    normalized_spans: tuple[tuple[int, int], ...],
    command_end: int,
    spec: CommandSpec,
    method: str,
    margin: float | None = None,
) -> RouteDecision:
    spans, balanced_quotes = _argument_spans(raw_text, normalized_spans, command_end)
    if not balanced_quotes:
        return _decision("UNBALANCED_ARGUMENT_QUOTES", method=method)
    if len(spans) > len(spec.parameters):
        return _decision("TOO_MANY_PARAMETERS", method=method)
    if spec.protocol_version != PROTOCOL_VERSION:
        return _decision("PROTOCOL_VERSION_MISMATCH", method=method)
    return _decision(
        "MATCHED_COMMAND",
        kind="COMMAND",
        intent_id=spec.intent_id,
        method=method,
        arg_spans=spans,
        margin=margin,
    )


def match_command(
    raw_text: str,
    specs: Iterable[CommandSpec],
    *,
    enabled: bool = False,
    eligible: bool = False,
    prefixes: Sequence[str] = _DEFAULT_PREFIXES,
    protected_commands: Sequence[str] = (),
    pinyin_index: Mapping[str, Sequence[str]] | None = None,
    min_fuzzy_chars: int = 4,
) -> RouteDecision:
    """识别单一命令候选；默认关闭，且只返回判断，不调用任何业务。"""
    if not enabled:
        return _decision("MATCHER_DISABLED")
    if not eligible:
        return _decision("EVENT_NOT_ELIGIBLE")
    if not isinstance(raw_text, str) or not raw_text.strip():
        return _decision("EMPTY_INPUT")
    min_fuzzy_chars = max(4, min_fuzzy_chars)

    first_raw = raw_text.lstrip()
    if first_raw and first_raw[0] in _OPEN_QUOTES:
        return _decision("QUOTED_TEXT")

    normalized, normalized_spans = _normalized_view(raw_text)
    first_index = 0
    while first_index < len(normalized) and normalized[first_index] == " ":
        first_index += 1
    if any(normalized[first_index:].startswith(marker) for marker in _NEGATION_MARKERS):
        return _decision("NEGATED_COMMAND")
    if any(phrase in normalized for phrase in _NEGATION_PHRASES):
        return _decision("NEGATED_COMMAND")

    normalized_prefixes = tuple(_normalize(prefix) for prefix in prefixes)
    candidate_start = first_index
    if candidate_start < len(normalized) and normalized[candidate_start] in normalized_prefixes:
        candidate_start += 1
        while candidate_start < len(normalized) and normalized[candidate_start] == " ":
            candidate_start += 1
    candidate = normalized[candidate_start:]
    if not candidate:
        return _decision("EMPTY_COMMAND")
    if any(marker in candidate for marker in _COMPOUND_MARKERS):
        return _decision("MULTI_INTENT_INPUT")

    spec_list = tuple(specs)
    canonical_matches: list[tuple[CommandSpec, str, int]] = []
    for spec in spec_list:
        form = _command_form(spec.canonical_command, prefixes)
        if _starts_command(candidate, form):
            canonical_matches.append((spec, "FORMAL_COMMAND", len(form)))
    for command in protected_commands:
        form = _command_form(command, prefixes)
        if _starts_command(candidate, form):
            return _decision("PROTECTED_COMMAND", method="EXACT")
    if canonical_matches:
        if len(_owners(canonical_matches)) > 1:
            return _decision("SPEC_CONFLICT", method="EXACT")
        return _decision("FORMAL_COMMAND", method="EXACT")

    explicit_matches: list[tuple[CommandSpec, str, int]] = []
    for spec in spec_list:
        for alias in spec.aliases:
            form = _command_form(alias, prefixes)
            if _starts_command(candidate, form):
                explicit_matches.append((spec, "EXPLICIT_ALIAS", len(form)))
    if explicit_matches:
        longest = max(length for _, _, length in explicit_matches)
        best_matches = [row for row in explicit_matches if row[2] == longest]
        if len(_owners(best_matches)) > 1:
            return _decision("ALIAS_CONFLICT", method="EXPLICIT_ALIAS")
        spec, method, length = best_matches[0]
        if spec.protocol_version != PROTOCOL_VERSION:
            return _decision("PROTOCOL_VERSION_MISMATCH", method=method)
        return _route_match(
            raw_text,
            normalized_spans,
            candidate_start + length,
            spec,
            method,
        )

    if pinyin_index:
        pinyin_matches: list[tuple[str, tuple[str, ...], int]] = []
        for spelling, intent_ids in pinyin_index.items():
            form = _normalize(spelling)
            if _starts_command(candidate, form):
                pinyin_matches.append((form, tuple(intent_ids), len(form)))
        if pinyin_matches:
            longest = max(length for _, _, length in pinyin_matches)
            best = [row for row in pinyin_matches if row[2] == longest]
            intent_ids = {intent_id for _, ids, _ in best for intent_id in ids}
            if len(intent_ids) != 1:
                return _decision("POLYPHONIC_AMBIGUITY", method="PINYIN")
            intent_id = next(iter(intent_ids))
            targets = [spec for spec in spec_list if spec.intent_id == intent_id]
            if len(targets) != 1:
                return _decision("UNKNOWN_PINYIN_TARGET", method="PINYIN")
            target = targets[0]
            if not target.allow_fuzzy:
                return _decision("PINYIN_DISABLED", method="PINYIN")
            return _route_match(
                raw_text,
                normalized_spans,
                candidate_start + longest,
                target,
                "PINYIN",
            )

    first_token = candidate.split(" ", 1)[0]
    if len(first_token) < min_fuzzy_chars:
        return _decision("NO_MATCH_SHORT_TOKEN")
    fuzzy_matches: list[tuple[CommandSpec, str, int, int]] = []
    for spec in spec_list:
        if not spec.allow_fuzzy:
            continue
        for alias in spec.aliases:
            form = _command_form(alias, prefixes)
            if not form or " " in form or len(form) < min_fuzzy_chars:
                continue
            distance = _bounded_distance(first_token, form, limit=1)
            if distance <= 1:
                fuzzy_matches.append((spec, form, len(form), distance))
    if not fuzzy_matches:
        return _decision("NO_MATCH")

    best_distance = min(row[3] for row in fuzzy_matches)
    best_matches = [row for row in fuzzy_matches if row[3] == best_distance]
    best_owners = {spec for spec, _, _, _ in best_matches}
    if len(best_owners) > 1:
        return _decision("AMBIGUOUS_MATCH", method="EDIT_DISTANCE", margin=0.0)
    best_spec = best_matches[0][0]
    other_distances = [
        distance
        for spec, _, _, distance in fuzzy_matches
        if spec != best_spec
    ]
    margin = float(min(other_distances) - best_distance) if other_distances else None
    return _route_match(
        raw_text,
        normalized_spans,
        candidate_start + len(first_token),
        best_spec,
        "EDIT_DISTANCE",
        margin=margin,
    )
