"""P09：验证冻结金标准、开发集隔离和分层路由质量指标。"""

from __future__ import annotations

import hashlib
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from adapters.nikke import NikkeAdapter
from command.matcher import match_command
from core.contracts import CommandSpec
from dialogue.schema import load_persona
from dialogue.selector import DialogueContext, select_dialogue
from dialogue.state import DialogueStateStore


ROOT = Path(__file__).resolve().parents[1]
GOLD_DIR = ROOT / "tests" / "gold"
FROZEN_PATH = GOLD_DIR / "frozen.json"
DEV_PATH = GOLD_DIR / "dev.json"
MANIFEST_PATH = GOLD_DIR / "manifest.json"
CATALOG_PATH = ROOT / "data" / "commands" / "nikke.json"
PERSONA_PATH = ROOT / "data" / "personas" / "arcana" / "seed.json"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _fixture_texts(payload: dict) -> list[str]:
    """只提取标注为测试输入的文本，不把 spec 字段算作样本。"""
    texts = list(payload["formal_commands"])
    texts.extend(item["text"] for item in payload["explicit_typo_suggestions"])
    for key in (
        "calendar_positive",
        "help_positive",
        "lexical_confusions",
        "far_negative",
        "short_token_guard",
    ):
        texts.extend(payload["single_edit"][key])
    texts.extend(payload["natural_readonly_c_disabled"])
    for intent in payload["daily_dialogue"]:
        texts.extend(intent["accept"])
        texts.extend(intent["reject"])
    texts.extend(payload["daily_extra_negative"])
    return texts


def _command_specs(payload: dict) -> tuple[CommandSpec, ...]:
    """从冻结的能力声明构造匹配器规格。"""
    specs = []
    for item in payload["command_specs"]:
        values = dict(item)
        values["aliases"] = tuple(values["aliases"])
        values["parameters"] = tuple(values["parameters"])
        specs.append(CommandSpec(**values))
    return tuple(specs)


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


class GoldQualityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.frozen = _read_json(FROZEN_PATH)
        self.adapter = NikkeAdapter(CATALOG_PATH)

    def test_frozen_hashes_and_development_split_are_stable(self) -> None:
        manifest = _read_json(MANIFEST_PATH)
        dev = _read_json(DEV_PATH)
        frozen_hash = hashlib.sha256(FROZEN_PATH.read_bytes()).hexdigest()
        dev_hash = hashlib.sha256(DEV_PATH.read_bytes()).hexdigest()

        self.assertEqual(frozen_hash, manifest["frozen_sha256"])
        self.assertEqual(dev_hash, manifest["dev_sha256"])
        self.assertEqual(self.frozen["dataset_id"], "arcana-router-p09-frozen-v1")
        self.assertEqual(dev["dataset_id"], "arcana-router-p09-dev-v1")

        frozen_texts = _fixture_texts(self.frozen)
        dev_texts = [item["text"] for item in dev["examples"]]
        self.assertEqual(len(frozen_texts), len(set(frozen_texts)))
        self.assertTrue(set(frozen_texts).isdisjoint(dev_texts))
        self.assertGreaterEqual(len(frozen_texts), 90)

    def test_formal_nikke_commands_pass_unchanged_to_owner(self) -> None:
        correct = 0
        for text in self.frozen["formal_commands"]:
            with self.subTest(text=text):
                result = self.adapter.classify(text)
                self.assertEqual(result.decision.kind, "PASS")
                self.assertEqual(result.decision.reason_code, "FORMAL_COMMAND_PASSTHROUGH")
                self.assertEqual(result.target_owner, "NIKKE")
                self.assertIsNone(result.suggestion)
                self.assertFalse(result.business_called)
                self.assertFalse(result.message_sent)
                correct += 1
        self.assertEqual(correct, len(self.frozen["formal_commands"]))

    def test_single_edit_quality_reports_false_accepts_and_short_guards(self) -> None:
        specs = _command_specs(self.frozen)
        single_edit = self.frozen["single_edit"]
        true_positive = 0
        false_positive = 0
        false_negative = 0
        ambiguous = 0
        positive_total = 0

        for family, intent_id in (
            ("calendar_positive", "nikke.calendar"),
            ("help_positive", "nikke.help"),
        ):
            for text in single_edit[family]:
                with self.subTest(family=family, text=text):
                    decision = match_command(text, specs, enabled=True, eligible=True)
                    positive_total += 1
                    if decision.reason_code in {
                        "AMBIGUOUS_MATCH",
                        "SPEC_CONFLICT",
                        "ALIAS_CONFLICT",
                    }:
                        ambiguous += 1
                    if (
                        decision.kind == "COMMAND"
                        and decision.intent_id == intent_id
                        and decision.method == "EDIT_DISTANCE"
                    ):
                        true_positive += 1
                    else:
                        false_negative += 1

        for text in single_edit["lexical_confusions"]:
            with self.subTest(family="lexical_confusion", text=text):
                decision = match_command(text, specs, enabled=True, eligible=True)
                if decision.kind == "COMMAND":
                    false_positive += 1
                if decision.reason_code in {
                    "AMBIGUOUS_MATCH",
                    "SPEC_CONFLICT",
                    "ALIAS_CONFLICT",
                }:
                    ambiguous += 1

        for key in ("far_negative", "short_token_guard"):
            for text in single_edit[key]:
                with self.subTest(family=key, text=text):
                    decision = match_command(text, specs, enabled=True, eligible=True)
                    self.assertEqual(decision.kind, "PASS")
                    if key == "short_token_guard":
                        self.assertEqual(decision.reason_code, "NO_MATCH_SHORT_TOKEN")
                    if decision.reason_code in {
                        "AMBIGUOUS_MATCH",
                        "SPEC_CONFLICT",
                        "ALIAS_CONFLICT",
                    }:
                        ambiguous += 1

        precision = _ratio(true_positive, true_positive + false_positive)
        recall = _ratio(true_positive, positive_total)
        coverage = _ratio(
            true_positive + false_positive,
            positive_total + len(single_edit["lexical_confusions"]),
        )
        metrics = {
            "family": "single_edit_recognition",
            "TP": true_positive,
            "FP": false_positive,
            "FN": false_negative,
            "precision": precision,
            "recall": recall,
            "coverage": coverage,
            "ambiguity_count": ambiguous,
            "negative_error_count": false_positive,
            "short_token_guard_pass": len(single_edit["short_token_guard"]),
        }
        print("P09_METRIC " + json.dumps(metrics, sort_keys=True))

        self.assertGreaterEqual(precision or 0.0, 0.95)
        self.assertGreaterEqual(recall or 0.0, 0.95)
        self.assertEqual(false_negative, 0)
        self.assertEqual(ambiguous, 0)

    async def test_daily_dialogue_precision_recall_and_coverage(self) -> None:
        persona = load_persona(PERSONA_PATH)
        store = DialogueStateStore(capacity=4096, ttl_s=86_400)
        fixed_clock = lambda: datetime(2026, 1, 1, tzinfo=timezone.utc)
        true_positive = 0
        false_positive = 0
        false_negative = 0
        ambiguous = 0
        positive_total = 0
        negative_total = 0
        sequence = 0

        async def evaluate(text: str):
            nonlocal sequence
            sequence += 1
            sample_id = f"gold-{sequence}"
            context = DialogueContext(
                platform="gold-platform",
                bot="gold-bot",
                conversation=sample_id,
                user_id=sample_id,
                message_id=sample_id,
                scene="private",
                targeted=True,
            )
            return await select_dialogue(
                text,
                persona,
                context,
                store,
                clock=fixed_clock,
                local_timezone=timezone.utc,
                random_value=lambda: 0.0,
                conversation_cooldown_s=0,
            )

        for family in self.frozen["daily_dialogue"]:
            intent_id = family["intent_id"]
            for text in family["accept"]:
                with self.subTest(intent=intent_id, expected="accept", text=text):
                    result = await evaluate(text)
                    positive_total += 1
                    if result.decision.reason_code == "AMBIGUOUS_INTENT":
                        ambiguous += 1
                    if (
                        result.decision.kind == "DIALOGUE"
                        and result.decision.intent_id == intent_id
                    ):
                        true_positive += 1
                    else:
                        false_negative += 1

            for text in family["reject"]:
                with self.subTest(intent=intent_id, expected="pass", text=text):
                    result = await evaluate(text)
                    negative_total += 1
                    if result.decision.reason_code == "AMBIGUOUS_INTENT":
                        ambiguous += 1
                    if result.decision.kind == "DIALOGUE":
                        false_positive += 1

        for text in self.frozen["daily_extra_negative"]:
            with self.subTest(expected="pass", text=text):
                result = await evaluate(text)
                negative_total += 1
                if result.decision.reason_code == "AMBIGUOUS_INTENT":
                    ambiguous += 1
                if result.decision.kind == "DIALOGUE":
                    false_positive += 1

        precision = _ratio(true_positive, true_positive + false_positive)
        recall = _ratio(true_positive, positive_total)
        coverage = _ratio(
            true_positive + false_positive,
            positive_total + negative_total,
        )
        metrics = {
            "family": "daily_dialogue",
            "TP": true_positive,
            "FP": false_positive,
            "FN": false_negative,
            "positive_denominator": positive_total,
            "negative_denominator": negative_total,
            "precision": precision,
            "recall": recall,
            "coverage": coverage,
            "ambiguity_count": ambiguous,
            "negative_error_count": false_positive,
        }
        print("P09_METRIC " + json.dumps(metrics, sort_keys=True))

        self.assertGreaterEqual(precision or 0.0, 0.95)
        self.assertGreaterEqual(recall or 0.0, 0.95)
        self.assertEqual(false_negative, 0)
        self.assertEqual(false_positive, 0)
        self.assertEqual(ambiguous, 0)

    async def test_development_split_characterizes_unseen_boundaries(self) -> None:
        dev = _read_json(DEV_PATH)
        specs = _command_specs(self.frozen)
        edit_tp = 0
        edit_fp = 0
        edit_fn = 0
        edit_positive_total = 0
        edit_negative_total = 0
        dialogue_correct = 0
        dialogue_total = 0
        query_total = 0
        sequence = 0
        store = DialogueStateStore(capacity=128, ttl_s=86_400)
        persona = load_persona(PERSONA_PATH)
        fixed_clock = lambda: datetime(2026, 1, 1, tzinfo=timezone.utc)

        for example in dev["examples"]:
            family = example["family"]
            text = example["text"]
            expected = example["expected"]
            with self.subTest(split="dev", family=family, text=text):
                if family.startswith("single_edit."):
                    decision = match_command(text, specs, enabled=True, eligible=True)
                    if expected.startswith("nikke."):
                        edit_positive_total += 1
                        if (
                            decision.kind == "COMMAND"
                            and decision.intent_id == expected
                            and decision.method == "EDIT_DISTANCE"
                        ):
                            edit_tp += 1
                        else:
                            edit_fn += 1
                    else:
                        edit_negative_total += 1
                        if decision.kind == "COMMAND":
                            edit_fp += 1
                    continue

                if family.startswith("greeting.") or family in {
                    "greeting.evening",
                    "greeting.general",
                }:
                    sequence += 1
                    sample_id = f"dev-{sequence}"
                    context = DialogueContext(
                        platform="dev-platform",
                        bot="dev-bot",
                        conversation=sample_id,
                        user_id=sample_id,
                        message_id=sample_id,
                        scene="private",
                        targeted=True,
                    )
                    result = await select_dialogue(
                        text,
                        persona,
                        context,
                        store,
                        clock=fixed_clock,
                        local_timezone=timezone.utc,
                        random_value=lambda: 0.0,
                        conversation_cooldown_s=0,
                    )
                    self.assertEqual(result.decision.kind, expected)
                    dialogue_correct += 1
                    dialogue_total += 1
                    continue

                if family == "read_only_c_disabled":
                    result = self.adapter.classify(text)
                    self.assertEqual(result.decision.kind, expected)
                    self.assertFalse(result.business_called)
                    self.assertFalse(result.message_sent)
                    query_total += 1

        edit_precision = _ratio(edit_tp, edit_tp + edit_fp)
        edit_recall = _ratio(edit_tp, edit_positive_total)
        dev_metrics = {
            "family": "development_single_edit_probe",
            "TP": edit_tp,
            "FP": edit_fp,
            "FN": edit_fn,
            "positive_denominator": edit_positive_total,
            "negative_denominator": edit_negative_total,
            "precision": edit_precision,
            "recall": edit_recall,
            "coverage": _ratio(edit_tp + edit_fp, edit_positive_total + edit_negative_total),
            "dialogue_cases": dialogue_total,
            "dialogue_correct": dialogue_correct,
            "c_disabled_query_cases": query_total,
        }
        print("P09_DEV " + json.dumps(dev_metrics, sort_keys=True))
        self.assertEqual(edit_positive_total, 1)
        self.assertEqual(edit_negative_total, 3)
        self.assertGreater(edit_tp, 0)
        self.assertEqual(edit_fn, 0)
        self.assertEqual(dialogue_correct, dialogue_total)
        self.assertEqual(query_total, 2)

    def test_c_disabled_natural_queries_and_dry_run_suggestions_are_separate(self) -> None:
        natural_queries = self.frozen["natural_readonly_c_disabled"]
        for text in natural_queries:
            with self.subTest(family="c_disabled_read_only", text=text):
                result = self.adapter.classify(text)
                self.assertEqual(result.decision.kind, "PASS")
                self.assertIsNone(result.suggestion)
                self.assertFalse(result.business_called)
                self.assertFalse(result.message_sent)

        suggestion_count = 0
        for case in self.frozen["explicit_typo_suggestions"]:
            with self.subTest(family="explicit_typo", text=case["text"]):
                live = self.adapter.classify(case["text"])
                self.assertEqual(live.decision.kind, "PASS")
                self.assertEqual(live.decision.reason_code, "AUTOMATIC_ROUTE_DISABLED")
                self.assertIsNone(live.suggestion)
                self.assertFalse(live.business_called)
                self.assertFalse(live.message_sent)

                dry_run = self.adapter.classify(case["text"], dry_run=True)
                self.assertEqual(dry_run.decision.kind, "PASS")
                self.assertEqual(dry_run.decision.reason_code, "DRY_RUN_SUGGESTION")
                self.assertEqual(dry_run.suggestion, case["suggestion"])
                self.assertFalse(dry_run.business_called)
                self.assertFalse(dry_run.message_sent)
                suggestion_count += 1

        metrics = {
            "family": "natural_read_only",
            "applicability": "NOT_APPLICABLE_C_ROUTE",
            "samples": len(natural_queries),
            "automatic_accepts": 0,
            "precision": None,
            "recall": None,
            "coverage": 0.0,
            "ambiguity_count": 0,
            "negative_error_count": 0,
            "suggestions": suggestion_count,
            "business_executions": 0,
        }
        print("P09_METRIC " + json.dumps(metrics, sort_keys=True))
        self.assertEqual(suggestion_count, len(self.frozen["explicit_typo_suggestions"]))


if __name__ == "__main__":
    unittest.main()
