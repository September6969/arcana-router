"""Lite 匹配器的正反例与原文参数 span 验收。"""

import unittest

from command.matcher import match_command
from core.contracts import CommandSpec


def _calendar_spec(protocol_version: int = 1) -> CommandSpec:
    return CommandSpec(
        protocol_version=protocol_version,
        intent_id="nikke.calendar",
        owner="astrbot_plugin_nikke",
        canonical_command="/妮姬 日程",
        aliases=("妮姬日程", "尼基日程"),
        parameters=("horizon", "page"),
        risk="R0",
        allow_fuzzy=True,
        allow_semantic=False,
    )


def _help_spec() -> CommandSpec:
    return CommandSpec(
        protocol_version=1,
        intent_id="nikke.help",
        owner="astrbot_plugin_nikke",
        canonical_command="/妮姬 帮助",
        aliases=("妮姬帮助", "尼基帮助"),
        parameters=(),
        risk="R0",
        allow_fuzzy=True,
        allow_semantic=False,
    )


class MatcherTests(unittest.TestCase):
    def _match(self, raw_text: str, specs: tuple[CommandSpec, ...] | None = None, **kwargs):
        return match_command(
            raw_text,
            specs or (_calendar_spec(), _help_spec()),
            enabled=True,
            eligible=True,
            **kwargs,
        )

    def test_formal_command_is_passed_to_owner(self):
        decision = self._match("/妮姬 日程 14 2")

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "FORMAL_COMMAND")
        self.assertIsNone(decision.intent_id)
        self.assertEqual(decision.arg_spans, ())

    def test_registered_foreign_command_is_passed_unchanged(self):
        decision = self._match(
            "/签到", protected_commands=("/签到", "/塔罗"),
        )

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "PROTECTED_COMMAND")

    def test_fullwidth_prefix_and_typo_alias_route_without_rewriting_arguments(self):
        raw_text = "／尼基日程  14　００７"
        decision = self._match(raw_text)

        self.assertEqual(decision.kind, "COMMAND")
        self.assertEqual(decision.intent_id, "nikke.calendar")
        self.assertEqual(decision.method, "EXPLICIT_ALIAS")
        self.assertEqual(
            tuple(raw_text[start:end] for start, end in decision.arg_spans),
            ("14", "００７"),
        )
        self.assertEqual(decision.config_version, 1)

    def test_one_parameter_signature_keeps_fullwidth_uid_in_original_span(self):
        lookup = CommandSpec(
            protocol_version=1,
            intent_id="test.lookup",
            owner="test-owner",
            canonical_command="/原插件 查询",
            aliases=("尼基 查",),
            parameters=("uid",),
            risk="R0",
            allow_fuzzy=True,
            allow_semantic=False,
        )
        raw_text = "/尼基 查 ００７"
        decision = self._match(raw_text, (lookup,))

        self.assertEqual(decision.kind, "COMMAND")
        self.assertEqual(decision.intent_id, "test.lookup")
        self.assertEqual(
            tuple(raw_text[start:end] for start, end in decision.arg_spans),
            ("００７",),
        )

    def test_argument_quotes_remain_inside_the_original_span(self):
        lookup = CommandSpec(
            1, "test.lookup", "test-owner", "/原插件 查询", ("尼基 查",),
            ("uid",), "R0", True, False,
        )
        raw_text = '/尼基 查 "００ ７"'
        decision = self._match(raw_text, (lookup,))

        self.assertEqual(decision.kind, "COMMAND")
        self.assertEqual(
            tuple(raw_text[start:end] for start, end in decision.arg_spans),
            ('"００ ７"',),
        )

    def test_unbalanced_argument_quote_is_passed(self):
        lookup = CommandSpec(
            1, "test.lookup", "test-owner", "/原插件 查询", ("尼基 查",),
            ("uid",), "R0", True, False,
        )
        decision = self._match('/尼基 查 "００７', (lookup,))

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "UNBALANCED_ARGUMENT_QUOTES")

    def test_full_pinyin_requires_an_explicit_index(self):
        decision = self._match(
            "/nijiricheng 14",
            pinyin_index={"nijiricheng": ("nikke.calendar",)},
        )

        self.assertEqual(decision.kind, "COMMAND")
        self.assertEqual(decision.intent_id, "nikke.calendar")
        self.assertEqual(decision.method, "PINYIN")

    def test_single_edit_distance_is_limited_and_explained(self):
        decision = self._match("/尼基日成 14")

        self.assertEqual(decision.kind, "COMMAND")
        self.assertEqual(decision.method, "EDIT_DISTANCE")
        self.assertEqual(decision.intent_id, "nikke.calendar")
        self.assertIsNone(self._match("/妮姬日").intent_id)

    def test_short_token_is_not_corrected_by_distance(self):
        decision = self._match("/妮姬")
        short_spec = CommandSpec(
            1, "intent.short", "short-owner", "/Niko", ("nik",), (), "R0", True, False,
        )
        weakened_threshold = self._match("/nix", (short_spec,), min_fuzzy_chars=1)

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "NO_MATCH_SHORT_TOKEN")
        self.assertEqual(weakened_threshold.kind, "PASS")
        self.assertEqual(weakened_threshold.reason_code, "NO_MATCH_SHORT_TOKEN")

    def test_duplicate_explicit_alias_is_quarantined(self):
        first = _calendar_spec()
        second = CommandSpec(
            protocol_version=1,
            intent_id="other.calendar",
            owner="other-plugin",
            canonical_command="/另一插件 日程",
            aliases=("尼基日程",),
            parameters=("horizon",),
            risk="R0",
            allow_fuzzy=True,
            allow_semantic=False,
        )
        decision = self._match("/尼基日程", (first, second))

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "ALIAS_CONFLICT")
        self.assertIsNone(decision.intent_id)

    def test_equal_fuzzy_candidates_are_quarantined(self):
        first = CommandSpec(
            1, "intent.first", "one", "/First", ("abce",), (), "R0", True, False,
        )
        second = CommandSpec(
            1, "intent.second", "two", "/Second", ("abcf",), (), "R0", True, False,
        )
        decision = self._match("/abcd", (first, second))

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "AMBIGUOUS_MATCH")
        self.assertEqual(decision.margin, 0.0)

    def test_polyphonic_pinyin_is_quarantined(self):
        first = CommandSpec(
            1, "intent.hang", "one", "/航", (), (), "R0", True, False,
        )
        second = CommandSpec(
            1, "intent.row", "two", "/行", (), (), "R0", True, False,
        )
        decision = self._match(
            "/hang", (first, second),
            pinyin_index={"hang": ("intent.hang", "intent.row")},
        )

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "POLYPHONIC_AMBIGUITY")

    def test_uid_alone_is_not_a_command(self):
        decision = self._match("2000107")

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "NO_MATCH")

    def test_quoted_command_is_passed(self):
        positive = self._match("/尼基日程 14")
        decision = self._match("“/尼基日程 14”")

        self.assertEqual(positive.kind, "COMMAND")
        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "QUOTED_TEXT")

    def test_negated_or_compound_command_is_passed(self):
        positive = self._match("/尼基日程 14")
        negated = self._match("不要 /尼基日程 14")
        compound = self._match("/尼基日程 14 然后 /尼基帮助")

        self.assertEqual(positive.kind, "COMMAND")
        self.assertEqual(negated.reason_code, "NEGATED_COMMAND")
        self.assertEqual(negated.kind, "PASS")
        self.assertEqual(compound.reason_code, "MULTI_INTENT_INPUT")
        self.assertEqual(compound.kind, "PASS")

    def test_disabled_or_untargeted_context_never_routes(self):
        disabled = match_command("/尼基日程", (_calendar_spec(),), eligible=True)
        untargeted = match_command(
            "/尼基日程", (_calendar_spec(),), enabled=True, eligible=False,
        )

        self.assertEqual(disabled.reason_code, "MATCHER_DISABLED")
        self.assertEqual(untargeted.reason_code, "EVENT_NOT_ELIGIBLE")
        self.assertEqual(disabled.kind, "PASS")
        self.assertEqual(untargeted.kind, "PASS")

    def test_unknown_and_over_parameterized_commands_are_passed(self):
        unknown = self._match("/完全未知命令")
        too_many = self._match("/尼基日程 7 1 extra")

        self.assertEqual(unknown.kind, "PASS")
        self.assertEqual(too_many.kind, "PASS")
        self.assertEqual(too_many.reason_code, "TOO_MANY_PARAMETERS")

    def test_protocol_version_mismatch_disables_candidate(self):
        decision = self._match("/尼基日程", (_calendar_spec(protocol_version=2),))

        self.assertEqual(decision.kind, "PASS")
        self.assertEqual(decision.reason_code, "PROTOCOL_VERSION_MISMATCH")


if __name__ == "__main__":
    unittest.main()
