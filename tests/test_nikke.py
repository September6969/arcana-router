"""NIKKE C 路线建议/PASS 边界与零业务调用测试。"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from core.contracts import CommandRequest, CommandSpec, RouteDecision
from core.idempotency import IdempotencyKey, IdempotencyStore
from core.policy import PermissionSnapshot, dispatch_guarded
from adapters.nikke import NikkeAdapter, NikkeCatalogError


CATALOG_PATH = Path(__file__).parents[1] / "data" / "commands" / "nikke.json"


class NikkeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = NikkeAdapter(CATALOG_PATH)
        self.business_calls = 0
        self.sent_messages = 0

    def assert_no_side_effects(self, result):
        self.assertFalse(result.business_called)
        self.assertFalse(result.message_sent)
        self.assertEqual(self.business_calls, 0)
        self.assertEqual(self.sent_messages, 0)

    def test_catalog_declares_both_capabilities_as_disabled_c_routes(self):
        payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

        self.assertEqual(payload["route"], "C")
        self.assertEqual(
            {item["intent_id"] for item in payload["capabilities"]},
            {"nikke.calendar", "nikke.help"},
        )
        self.assertTrue(all(item["execution_enabled"] is False for item in payload["capabilities"]))

    def test_formal_nikke_commands_pass_to_the_declared_native_owner(self):
        for text in ("/妮姬 日程", "/妮姬 日程 14 2", "/妮姬 帮助"):
            with self.subTest(text=text):
                result = self.adapter.classify(text)
                self.assertEqual(result.decision.kind, "PASS")
                self.assertEqual(result.decision.reason_code, "FORMAL_COMMAND_PASSTHROUGH")
                self.assertEqual(result.target_owner, "NIKKE")
                self.assertIsNone(result.suggestion)
                self.assert_no_side_effects(result)

    def test_typo_in_live_route_passes_without_prompt_or_business_call(self):
        result = self.adapter.classify("/尼基日程")

        self.assertEqual(result.decision.kind, "PASS")
        self.assertEqual(result.decision.reason_code, "AUTOMATIC_ROUTE_DISABLED")
        self.assertIsNone(result.suggestion)
        self.assert_no_side_effects(result)

    def test_dry_run_can_show_a_formal_command_suggestion_only(self):
        calendar = self.adapter.classify("/尼基日程", dry_run=True)
        help_result = self.adapter.classify("/尼基帮助", dry_run=True)

        self.assertEqual(calendar.decision.kind, "PASS")
        self.assertEqual(calendar.decision.reason_code, "DRY_RUN_SUGGESTION")
        self.assertEqual(calendar.suggestion, "/妮姬 日程")
        self.assertEqual(help_result.suggestion, "/妮姬 帮助")
        self.assert_no_side_effects(calendar)
        self.assert_no_side_effects(help_result)

    def test_negation_quotes_other_plugin_and_poke_inputs_remain_pass(self):
        inputs = (
            "不要查日程",
            "‘/尼基日程’是什么意思",
            "/其他插件 帮助",
            "🦌",
            "@bot",
        )
        for text in inputs:
            with self.subTest(text=text):
                result = self.adapter.classify(text)
                self.assertEqual(result.decision.kind, "PASS")
                self.assertIsNone(result.suggestion)
                self.assert_no_side_effects(result)

    def test_unknown_or_enabled_route_configuration_fails_closed(self):
        payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        mutations = []
        wrong_route = copy.deepcopy(payload)
        wrong_route["route"] = "B"
        mutations.append(wrong_route)
        enabled = copy.deepcopy(payload)
        enabled["capabilities"][0]["execution_enabled"] = True
        mutations.append(enabled)
        unknown_field = copy.deepcopy(payload)
        unknown_field["business_handler"] = "unreviewed"
        mutations.append(unknown_field)

        for invalid_payload in mutations:
            with self.subTest(route=invalid_payload["route"]):
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "catalog.json"
                    path.write_text(json.dumps(invalid_payload, ensure_ascii=False), encoding="utf-8")
                    with self.assertRaises(NikkeCatalogError):
                        NikkeAdapter(path)


class NikkePermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_revoked_r1_permission_never_calls_executor(self):
        spec = CommandSpec(
            protocol_version=1,
            intent_id="nikke.personal.read",
            owner="nikke",
            canonical_command="/妮姬 私人资料",
            aliases=(),
            parameters=(),
            risk="R1",
            allow_fuzzy=False,
            allow_semantic=False,
        )
        decision = RouteDecision(
            kind="COMMAND",
            intent_id=spec.intent_id,
            method="EXACT",
            reason_code="MATCHED_COMMAND",
        )
        request = CommandRequest(
            protocol_version=1,
            request_id="message-r1",
            intent_id=spec.intent_id,
            args=(),
            event=object(),
        )
        key = IdempotencyKey.from_values("test-platform", "test-bot", "private-1", "message-r1")
        self.assertIsNotNone(key)
        store = IdempotencyStore(capacity=8, ttl_s=60, retry_window_s=30)
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return None

        result = await dispatch_guarded(
            decision,
            spec,
            request,
            permission_check=lambda: PermissionSnapshot(
                feature_enabled=True,
                targeted=True,
                enabled_intents=frozenset({spec.intent_id}),
                authorized_intents=frozenset(),
            ),
            idempotency_store=store,
            idempotency_key=key,
            executor=executor,
            fresh_event_proven=True,
        )

        self.assertEqual(result.decision.kind, "REJECT")
        self.assertEqual(result.decision.reason_code, "PERMISSION_DENIED")
        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["total"], 0)


if __name__ == "__main__":
    unittest.main()
