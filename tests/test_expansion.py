"""S04：扩充 P09 已知边界的独立测试语料，不改变冻结集与种子包。"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from command.matcher import match_command
from dialogue.schema import load_persona
from tests.test_gold import _command_specs, _fixture_texts


ROOT = Path(__file__).resolve().parents[1]
GOLD_DIR = ROOT / "tests" / "gold"
FROZEN_PATH = GOLD_DIR / "frozen.json"
DEV_PATH = GOLD_DIR / "dev.json"
EXPANSION_PATH = GOLD_DIR / "expansion.json"
EXPANSION_DEV_PATH = GOLD_DIR / "expansion_dev.json"
MANIFEST_PATH = GOLD_DIR / "manifest.json"
SEED_PATH = ROOT / "data" / "personas" / "arcana" / "seed.json"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class CorpusExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frozen = _read_json(FROZEN_PATH)
        cls.dev = _read_json(DEV_PATH)
        cls.expansion = _read_json(EXPANSION_PATH)
        cls.expansion_dev = _read_json(EXPANSION_DEV_PATH)
        cls.specs = _command_specs(cls.frozen)

    def test_expansion_and_dev_are_unique_and_disjoint_from_frozen_and_seed(self):
        manifest = _read_json(MANIFEST_PATH)
        self.assertEqual(
            hashlib.sha256(FROZEN_PATH.read_bytes()).hexdigest(),
            manifest["frozen_sha256"],
        )
        self.assertEqual(
            hashlib.sha256(DEV_PATH.read_bytes()).hexdigest(),
            manifest["dev_sha256"],
        )
        self.assertEqual(self.expansion["based_on"], self.frozen["dataset_id"])
        self.assertEqual(self.expansion_dev["based_on"], self.frozen["dataset_id"])

        frozen_texts = set(_fixture_texts(self.frozen))
        dev_texts = {item["text"] for item in self.dev["examples"]}
        expansion_texts = [item["text"] for item in self.expansion["examples"]]
        expansion_dev_texts = [item["text"] for item in self.expansion_dev["examples"]]
        all_new_texts = expansion_texts + expansion_dev_texts
        persona = load_persona(SEED_PATH)
        seed_texts = {
            text
            for intent in persona["intents"]
            for key in ("positive", "negative")
            for text in intent[key]
        }
        self.assertEqual(len(all_new_texts), len(set(all_new_texts)))
        self.assertTrue(set(all_new_texts).isdisjoint(frozen_texts))
        self.assertTrue(set(all_new_texts).isdisjoint(dev_texts))
        self.assertTrue(set(all_new_texts).isdisjoint(seed_texts))
        self.assertEqual(len(self.expansion["examples"]), 8)
        self.assertEqual(len(self.expansion_dev["examples"]), 2)

        self.assertEqual(len(persona["intents"]), 12)
        self.assertEqual(
            sum(len(intent["replies"]) for intent in persona["intents"]),
            96,
        )

    def test_new_short_token_and_lexical_probes_remain_pass(self):
        examples = self.expansion["examples"] + self.expansion_dev["examples"]
        for example in examples:
            with self.subTest(case=example["id"], text=example["text"]):
                decision = match_command(example["text"], self.specs, enabled=True, eligible=True)
                self.assertEqual(decision.kind, example["expected"])
                self.assertEqual(decision.reason_code, example["reason_code"])
                self.assertIsNone(decision.intent_id)

    def test_original_command_metrics_and_counterexamples_are_unchanged(self):
        single_edit = self.frozen["single_edit"]
        true_positive = 0
        false_negative = 0
        false_positive = 0
        positive_total = 0
        for family, intent_id in (
            ("calendar_positive", "nikke.calendar"),
            ("help_positive", "nikke.help"),
        ):
            for text in single_edit[family]:
                decision = match_command(text, self.specs, enabled=True, eligible=True)
                positive_total += 1
                if (
                    decision.kind == "COMMAND"
                    and decision.intent_id == intent_id
                    and decision.method == "EDIT_DISTANCE"
                ):
                    true_positive += 1
                else:
                    false_negative += 1

        for text in single_edit["lexical_confusions"]:
            if match_command(text, self.specs, enabled=True, eligible=True).kind == "COMMAND":
                false_positive += 1
        for key in ("far_negative", "short_token_guard"):
            for text in single_edit[key]:
                self.assertEqual(
                    match_command(text, self.specs, enabled=True, eligible=True).kind,
                    "PASS",
                )

        new_probes = self.expansion["examples"] + self.expansion_dev["examples"]
        new_false_accepts = sum(
            match_command(item["text"], self.specs, enabled=True, eligible=True).kind != "PASS"
            for item in new_probes
        )
        baseline = {
            "TP": true_positive,
            "FP": false_positive,
            "FN": false_negative,
            "precision": true_positive / (true_positive + false_positive),
            "recall": true_positive / positive_total,
        }
        expanded = {
            **baseline,
            "new_guard_probes": len(new_probes),
            "new_guard_passes": len(new_probes) - new_false_accepts,
            "new_false_accepts": new_false_accepts,
        }
        broad_deletion = {
            "TP": true_positive,
            "FP": false_positive,
            "FN": len(single_edit["short_token_guard"]),
            "recall": true_positive / (positive_total + len(single_edit["short_token_guard"])),
        }
        report = {
            "before": baseline,
            "after": expanded,
            "broad_deletion": broad_deletion,
        }
        print("S04_METRIC " + json.dumps(report, sort_keys=True))

        self.assertEqual(baseline, {"TP": 24, "FP": 1, "FN": 0, "precision": 0.96, "recall": 1.0})
        self.assertEqual(expanded["new_guard_passes"], 10)
        self.assertEqual(new_false_accepts, 0)
        self.assertEqual(broad_deletion["FN"], 8)
        self.assertEqual(broad_deletion["recall"], 0.75)


if __name__ == "__main__":
    unittest.main()
