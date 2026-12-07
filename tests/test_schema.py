"""角色包结构校验、错误定位与 UTF-8 载入测试。"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from dialogue.schema import PersonaValidationError, load_persona, validate_persona


def _valid_persona() -> dict:
    return {
        "schema_version": 1,
        "persona_id": "arcana",
        "intents": [
            {
                "intent_id": "greeting.morning",
                "exact": ["早安"],
                "patterns": ["^早上好呀?$"],
                "positive": ["早上好呀"],
                "negative": ["早安，帮我查活动"],
                "scenes": ["private", "directed_group"],
                "time_windows": [],
                "cooldown_s": 30,
                "replies": [
                    {
                        "reply_id": "morning.01",
                        "text": "早安。您今天起得真早。",
                        "weight": 1,
                        "source": "原创",
                    }
                ],
            }
        ],
    }


class PersonaSchemaTests(unittest.TestCase):
    def test_plan_example_validates_and_loads_as_utf8(self):
        payload = _valid_persona()
        self.assertIs(validate_persona(payload), payload)

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "persona.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            loaded = load_persona(path)

        self.assertEqual(loaded["intents"][0]["replies"][0]["text"], "早安。您今天起得真早。")

    def test_duplicate_intent_id_is_rejected_with_intent_location(self):
        payload = _valid_persona()
        payload["intents"].append(copy.deepcopy(payload["intents"][0]))

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(any("intents[greeting.morning]" in error and "重复 intent_id" in error for error in caught.exception.errors))

    def test_duplicate_reply_id_is_rejected_with_intent_and_reply_location(self):
        payload = _valid_persona()
        payload["intents"][0]["replies"].append(copy.deepcopy(payload["intents"][0]["replies"][0]))

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(
            any(
                "intents[greeting.morning].replies[morning.01]" in error
                and "重复 reply_id 'morning.01'" in error
                for error in caught.exception.errors
            )
        )

    def test_empty_reply_text_is_rejected_at_reply_id(self):
        payload = _valid_persona()
        payload["intents"][0]["replies"][0]["text"] = "  \n"

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(any("replies[morning.01].text" in error for error in caught.exception.errors))

    def test_non_positive_and_boolean_weights_are_rejected(self):
        for weight in (0, -0.5, True, float("inf")):
            with self.subTest(weight=weight):
                payload = _valid_persona()
                payload["intents"][0]["replies"][0]["weight"] = weight
                with self.assertRaises(PersonaValidationError) as caught:
                    validate_persona(payload)
                self.assertTrue(any("replies[morning.01].weight" in error for error in caught.exception.errors))

    def test_missing_or_blank_source_is_rejected_at_reply_id(self):
        for value in (None, "   "):
            with self.subTest(value=value):
                payload = _valid_persona()
                if value is None:
                    del payload["intents"][0]["replies"][0]["source"]
                else:
                    payload["intents"][0]["replies"][0]["source"] = value
                with self.assertRaises(PersonaValidationError) as caught:
                    validate_persona(payload)
                self.assertTrue(any("replies[morning.01].source" in error for error in caught.exception.errors))

    def test_empty_reply_list_and_empty_exact_and_patterns_are_rejected(self):
        payload = _valid_persona()
        payload["intents"][0]["replies"] = []
        payload["intents"][0]["exact"] = []
        payload["intents"][0]["patterns"] = []

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(any("intents[greeting.morning].replies" in error for error in caught.exception.errors))
        self.assertTrue(any("intents[greeting.morning]: exact 与 patterns" in error for error in caught.exception.errors))

    def test_invalid_regex_and_scene_mode_are_rejected(self):
        payload = _valid_persona()
        payload["intents"][0]["patterns"] = ["["]
        payload["intents"][0]["scenes"] = ["public"]

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(any("intents[greeting.morning].patterns[0]" in error for error in caught.exception.errors))
        self.assertTrue(any("intents[greeting.morning].scenes[0]" in error for error in caught.exception.errors))

    def test_invalid_time_window_mode_is_rejected(self):
        payload = _valid_persona()
        payload["intents"][0]["time_windows"] = [{"start": "24:00", "end": "09:30"}]

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(any("time_windows[0].start" in error for error in caught.exception.errors))

    def test_dangling_state_reference_is_rejected_at_intent_id(self):
        payload = _valid_persona()
        payload["intents"][0]["state_refs"] = ["state.first_contact"]

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(
            any(
                "intents[greeting.morning].state_refs[0]" in error and "悬空状态引用" in error
                for error in caught.exception.errors
            )
        )

    def test_defined_state_reference_is_valid(self):
        payload = _valid_persona()
        payload["states"] = ["state.first_contact"]
        payload["intents"][0]["state_refs"] = ["state.first_contact"]

        self.assertIs(validate_persona(payload), payload)

    def test_wrong_version_and_unknown_fields_are_rejected(self):
        payload = _valid_persona()
        payload["schema_version"] = True
        payload["intents"][0]["unexpected"] = "value"

        with self.assertRaises(PersonaValidationError) as caught:
            validate_persona(payload)

        self.assertTrue(any("schema_version" in error for error in caught.exception.errors))
        self.assertTrue(any("intents[greeting.morning].unexpected" in error for error in caught.exception.errors))

    def test_json_schema_file_is_valid_json_and_declares_version(self):
        schema_path = Path(__file__).parents[1] / "data" / "personas" / "arcana" / "schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))

        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        self.assertIn("intent", schema["$defs"])
        self.assertIn("reply", schema["$defs"])


if __name__ == "__main__":
    unittest.main()
