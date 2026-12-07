"""首批原创语料的数量、边界、来源和重复检查。"""

import re
import unicodedata
import unittest
from difflib import SequenceMatcher
from pathlib import Path

from dialogue.schema import load_persona


SEED_PATH = Path(__file__).parents[1] / "data" / "personas" / "arcana" / "seed.json"


def _normalize_reply(text: str) -> str:
    """用兼容归一化和标点折叠查找明显重复。"""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(
        character
        for character in normalized
        if not character.isspace() and not unicodedata.category(character).startswith("P")
    )


def _matches_intent(intent: dict, text: str) -> bool:
    return text in intent["exact"] or any(
        re.fullmatch(pattern, text) is not None for pattern in intent["patterns"]
    )


class PersonaSeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.persona = load_persona(SEED_PATH)
        cls.intents = {intent["intent_id"]: intent for intent in cls.persona["intents"]}
        cls.replies = [reply for intent in cls.persona["intents"] for reply in intent["replies"]]

    def test_seed_has_planned_intent_and_reply_counts(self):
        self.assertGreaterEqual(len(self.intents), 10)
        self.assertLessEqual(len(self.intents), 15)
        self.assertGreaterEqual(len(self.replies), 80)
        self.assertLessEqual(len(self.replies), 120)
        self.assertEqual(len(self.intents), 12)
        self.assertEqual(len(self.replies), 96)

    def test_morning_example_is_positive_and_mixed_request_is_negative(self):
        morning = self.intents["greeting.morning"]

        self.assertIn("早安", morning["positive"])
        self.assertIn("早安，帮我查活动", morning["negative"])
        self.assertTrue(_matches_intent(morning, "早安"))
        self.assertFalse(_matches_intent(morning, "早安，帮我查活动"))

    def test_every_positive_and_negative_example_agrees_with_its_patterns(self):
        for intent in self.persona["intents"]:
            with self.subTest(intent=intent["intent_id"]):
                self.assertTrue(intent["positive"])
                self.assertTrue(intent["negative"])
                for example in intent["positive"]:
                    self.assertTrue(_matches_intent(intent, example), example)
                for example in intent["negative"]:
                    self.assertFalse(_matches_intent(intent, example), example)

    def test_positive_examples_are_unambiguous_across_intents(self):
        for intent in self.persona["intents"]:
            for example in intent["positive"]:
                matches = [
                    other["intent_id"]
                    for other in self.persona["intents"]
                    if _matches_intent(other, example)
                ]
                self.assertEqual(matches, [intent["intent_id"]], example)

    def test_all_reply_and_intent_ids_are_unique_and_sources_are_present(self):
        intent_ids = [intent["intent_id"] for intent in self.persona["intents"]]
        reply_ids = [reply["reply_id"] for reply in self.replies]
        missing_sources = [reply["reply_id"] for reply in self.replies if not reply["source"].strip()]

        self.assertEqual(len(intent_ids) - len(set(intent_ids)), 0)
        self.assertEqual(len(reply_ids) - len(set(reply_ids)), 0)
        self.assertEqual(missing_sources, [])
        self.assertTrue(all(reply["source"] == "原创" for reply in self.replies))

    def test_no_exact_or_high_similarity_reply_duplicates(self):
        normalized = [_normalize_reply(reply["text"]) for reply in self.replies]
        self.assertEqual(len(normalized), len(set(normalized)))

        near_pairs = []
        for left_index, left in enumerate(normalized):
            for right_index in range(left_index + 1, len(normalized)):
                right = normalized[right_index]
                if min(len(left), len(right)) < 14:
                    continue
                similarity = SequenceMatcher(None, left, right, autojunk=False).ratio()
                if similarity >= 0.75:
                    near_pairs.append((left_index, right_index, similarity))

        self.assertEqual(near_pairs, [])


if __name__ == "__main__":
    unittest.main()
