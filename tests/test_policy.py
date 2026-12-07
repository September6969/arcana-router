"""安全策略、幂等槽与聚合诊断的计数验收。"""

import asyncio
import unittest

from core.contracts import CommandRequest, CommandSpec, DispatchOutcome, RouteDecision
from core.diagnostics import AggregateDiagnostics
from core.idempotency import IdempotencyKey, IdempotencyStore
from core.policy import PermissionSnapshot, dispatch_guarded, evaluate_policy


def _spec(
    *,
    intent_id: str = "test.read",
    risk: str = "R0",
    allow_fuzzy: bool = True,
    allow_semantic: bool = False,
    protocol_version: int = 1,
) -> CommandSpec:
    return CommandSpec(
        protocol_version=protocol_version,
        intent_id=intent_id,
        owner="target-plugin",
        canonical_command="/目标 查询",
        aliases=("错拼查询",),
        parameters=("value",),
        risk=risk,
        allow_fuzzy=allow_fuzzy,
        allow_semantic=allow_semantic,
    )


def _decision(spec: CommandSpec, *, method: str = "EXPLICIT_ALIAS", config_version: int = 1) -> RouteDecision:
    return RouteDecision(
        kind="COMMAND",
        intent_id=spec.intent_id,
        method=method,
        reason_code="MATCHED_COMMAND",
        arg_spans=((4, 7),),
        config_version=config_version,
    )


def _permissions(
    spec: CommandSpec,
    *,
    authorized: bool = False,
    enabled: bool = True,
    targeted: bool = True,
    config_version: int = 1,
) -> PermissionSnapshot:
    return PermissionSnapshot(
        feature_enabled=True,
        targeted=targeted,
        enabled_intents=frozenset({spec.intent_id}) if enabled else frozenset(),
        authorized_intents=frozenset({spec.intent_id}) if authorized else frozenset(),
        config_version=config_version,
    )


def _key(message_id: str = "message-1") -> IdempotencyKey:
    result = IdempotencyKey.from_values("test-platform", "test-bot", "test-conversation", message_id)
    assert result is not None
    return result


def _request(spec: CommandSpec, message_id: str = "message-1") -> CommandRequest:
    return CommandRequest(
        protocol_version=spec.protocol_version,
        request_id=message_id,
        intent_id=spec.intent_id,
        args=("value",),
        event=object(),
    )


def _store(*, capacity: int = 8, ttl_s: float = 60, retry_window_s: float | None = 30, clock=None) -> IdempotencyStore:
    return IdempotencyStore(
        capacity=capacity,
        ttl_s=ttl_s,
        retry_window_s=retry_window_s,
        clock=clock,
    )


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_dry_run_returns_command_without_business_send_or_slot(self):
        spec = _spec()
        store = _store()
        diagnostics = AggregateDiagnostics()
        counts = {"business": 0, "send": 0}

        async def executor(_request):
            counts["business"] += 1
            counts["send"] += 1
            return DispatchOutcome("OK", "TARGET", "SENT")

        result = await dispatch_guarded(
            _decision(spec), spec, _request(spec),
            permission_check=lambda: _permissions(spec),
            idempotency_store=store,
            idempotency_key=_key(),
            executor=executor,
            fresh_event_proven=True,
            dry_run=True,
            diagnostics=diagnostics,
        )

        self.assertEqual(result.decision.kind, "COMMAND")
        self.assertEqual(result.decision.reason_code, "DRY_RUN_COMMAND")
        self.assertIsNone(result.outcome)
        self.assertFalse(result.executed)
        self.assertEqual(result.reservation_status, "DRY_RUN")
        self.assertEqual(counts, {"business": 0, "send": 0})
        self.assertEqual(await store.counts(), {"in_progress": 0, "completed": 0, "unknown": 0, "total": 0})
        self.assertEqual(
            diagnostics.snapshot(),
            {"dispatch.DRY_RUN_ONLY": 1, "policy.DRY_RUN_COMMAND": 1},
        )

    async def test_concurrent_duplicate_message_executes_business_once(self):
        spec = _spec()
        store = _store()
        started = asyncio.Event()
        release = asyncio.Event()
        business_calls = 0

        async def executor(_request):
            nonlocal business_calls
            business_calls += 1
            started.set()
            await release.wait()
            return DispatchOutcome("OK", "TARGET", "READ_COMPLETE")

        async def dispatch_once():
            return await dispatch_guarded(
                _decision(spec), spec, _request(spec),
                permission_check=lambda: _permissions(spec),
                idempotency_store=store,
                idempotency_key=_key(),
                executor=executor,
                fresh_event_proven=True,
            )

        first_task = asyncio.create_task(dispatch_once())
        await started.wait()
        duplicate = await dispatch_once()
        release.set()
        first = await first_task

        self.assertEqual(business_calls, 1)
        self.assertTrue(first.executed)
        self.assertEqual(first.outcome.status, "OK")
        self.assertFalse(duplicate.executed)
        self.assertEqual(duplicate.decision.reason_code, "DUPLICATE_IN_PROGRESS")
        self.assertEqual((await store.counts())["completed"], 1)

    async def test_completed_message_id_cannot_be_replayed(self):
        spec = _spec()
        store = _store()
        business_calls = 0

        async def executor(_request):
            nonlocal business_calls
            business_calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        arguments = {
            "permission_check": lambda: _permissions(spec),
            "idempotency_store": store,
            "idempotency_key": _key(),
            "executor": executor,
            "fresh_event_proven": True,
        }
        first = await dispatch_guarded(_decision(spec), spec, _request(spec), **arguments)
        duplicate = await dispatch_guarded(_decision(spec), spec, _request(spec), **arguments)

        self.assertTrue(first.executed)
        self.assertEqual(duplicate.decision.reason_code, "DUPLICATE_COMPLETED")
        self.assertFalse(duplicate.executed)
        self.assertEqual(business_calls, 1)

    async def test_unknown_outcome_is_terminal_and_never_replayed(self):
        spec = _spec()
        store = _store()
        business_calls = 0

        async def executor(_request):
            nonlocal business_calls
            business_calls += 1
            return DispatchOutcome("UNKNOWN", "NONE", "SEND_RESULT_UNKNOWN")

        arguments = {
            "permission_check": lambda: _permissions(spec),
            "idempotency_store": store,
            "idempotency_key": _key(),
            "executor": executor,
            "fresh_event_proven": True,
        }
        first = await dispatch_guarded(_decision(spec), spec, _request(spec), **arguments)
        retry = await dispatch_guarded(_decision(spec), spec, _request(spec), **arguments)

        self.assertTrue(first.executed)
        self.assertEqual(first.outcome.status, "UNKNOWN")
        self.assertEqual(retry.decision.reason_code, "UNKNOWN_RESULT")
        self.assertFalse(retry.executed)
        self.assertEqual(business_calls, 1)
        self.assertEqual((await store.counts())["unknown"], 1)

    async def test_executor_exception_becomes_unknown_and_is_not_replayed(self):
        spec = _spec()
        store = _store()
        business_calls = 0

        async def executor(_request):
            nonlocal business_calls
            business_calls += 1
            raise TimeoutError("本地模拟结果不明")

        arguments = {
            "permission_check": lambda: _permissions(spec),
            "idempotency_store": store,
            "idempotency_key": _key(),
            "executor": executor,
            "fresh_event_proven": True,
        }
        first = await dispatch_guarded(_decision(spec), spec, _request(spec), **arguments)
        retry = await dispatch_guarded(_decision(spec), spec, _request(spec), **arguments)

        self.assertEqual(first.outcome.status, "UNKNOWN")
        self.assertEqual(first.outcome.reason_code, "EXECUTION_EXCEPTION")
        self.assertEqual(retry.decision.reason_code, "UNKNOWN_RESULT")
        self.assertEqual(business_calls, 1)

    async def test_unknown_key_and_unverified_retry_window_fail_closed(self):
        spec = _spec()
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        base = {
            "permission_check": lambda: _permissions(spec),
            "executor": executor,
            "fresh_event_proven": True,
        }
        no_key = await dispatch_guarded(
            _decision(spec), spec, _request(spec),
            idempotency_store=_store(), idempotency_key=None, **base,
        )
        unknown_window = await dispatch_guarded(
            _decision(spec), spec, _request(spec),
            idempotency_store=_store(retry_window_s=None), idempotency_key=_key(), **base,
        )

        self.assertEqual(no_key.decision.reason_code, "UNSAFE_IDEMPOTENCY_KEY")
        self.assertEqual(unknown_window.decision.reason_code, "RETRY_WINDOW_UNVERIFIED")
        self.assertEqual(calls, 0)

    async def test_unproven_new_event_does_not_reserve_or_execute(self):
        spec = _spec()
        store = _store()
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        result = await dispatch_guarded(
            _decision(spec), spec, _request(spec),
            permission_check=lambda: _permissions(spec),
            idempotency_store=store,
            idempotency_key=_key(),
            executor=executor,
        )

        self.assertEqual(result.decision.reason_code, "EVENT_NOT_PROVEN_NEW")
        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["total"], 0)

    async def test_capacity_full_does_not_evict_in_progress_slot(self):
        spec = _spec()
        store = _store(capacity=1)
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return DispatchOutcome("OK", "TARGET", "DONE")

        async def dispatch_message(message_id):
            return await dispatch_guarded(
                _decision(spec), spec, _request(spec, message_id),
                permission_check=lambda: _permissions(spec),
                idempotency_store=store,
                idempotency_key=_key(message_id),
                executor=executor,
                fresh_event_proven=True,
            )

        first_task = asyncio.create_task(dispatch_message("message-1"))
        await started.wait()
        full = await dispatch_message("message-2")
        same = await dispatch_message("message-1")
        self.assertEqual(full.decision.reason_code, "IDEMPOTENCY_CAPACITY_FULL")
        self.assertEqual(same.decision.reason_code, "DUPLICATE_IN_PROGRESS")
        self.assertEqual(calls, 1)
        self.assertEqual((await store.counts())["in_progress"], 1)
        release.set()
        await first_task

    async def test_terminal_ttl_expires_but_in_progress_entry_is_never_evicted(self):
        now = [0.0]
        store = _store(capacity=1, ttl_s=10, retry_window_s=5, clock=lambda: now[0])
        first_key = _key("message-1")
        second_key = _key("message-2")
        reservation = await store.reserve(first_key, fresh_event_proven=True)

        now[0] = 100.0
        duplicate = await store.reserve(first_key, fresh_event_proven=True)
        capacity = await store.reserve(second_key, fresh_event_proven=True)
        self.assertEqual(duplicate.status, "DUPLICATE_IN_PROGRESS")
        self.assertEqual(capacity.status, "CAPACITY_FULL")
        self.assertTrue(await store.finish(reservation, "OK"))

        now[0] = 111.0
        reused = await store.reserve(first_key, fresh_event_proven=True)
        self.assertEqual(reused.status, "RESERVED")

    async def test_permission_revoked_after_matching_denies_without_business_call(self):
        spec = _spec(risk="R1")
        store = _store()
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        result = await dispatch_guarded(
            _decision(spec), spec, _request(spec),
            permission_check=lambda: _permissions(spec, authorized=False),
            idempotency_store=store,
            idempotency_key=_key(),
            executor=executor,
            fresh_event_proven=True,
        )

        self.assertEqual(result.decision.kind, "REJECT")
        self.assertEqual(result.decision.reason_code, "PERMISSION_DENIED")
        self.assertEqual(result.outcome.status, "DENIED")
        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["total"], 0)

    async def test_permission_revocation_after_reservation_still_blocks_execution(self):
        spec = _spec(risk="R1")
        store = _store()
        calls = 0
        snapshots = [
            _permissions(spec, authorized=True),
            _permissions(spec, authorized=False),
        ]

        def permission_check():
            return snapshots.pop(0)

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        result = await dispatch_guarded(
            _decision(spec), spec, _request(spec),
            permission_check=permission_check,
            idempotency_store=store,
            idempotency_key=_key(),
            executor=executor,
            fresh_event_proven=True,
        )

        self.assertEqual(result.decision.reason_code, "PERMISSION_DENIED")
        self.assertEqual(result.reservation_status, "RESERVED_THEN_DENIED")
        self.assertEqual(result.outcome.status, "DENIED")
        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["completed"], 1)

    async def test_risk_r2_fuzzy_and_r3_never_execute(self):
        store = _store()
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        results = []
        for risk, expected_kind, expected_reason in (
            ("R2", "CLARIFY", "HIGH_RISK_CONFIRMATION_REQUIRED"),
            ("R3", "REJECT", "MANAGEMENT_DISABLED"),
        ):
            spec = _spec(intent_id=f"test.{risk}", risk=risk)
            message_id = f"message-{risk}"
            result = await dispatch_guarded(
                _decision(spec, method="EDIT_DISTANCE"), spec, _request(spec, message_id),
                permission_check=lambda spec=spec: _permissions(spec),
                idempotency_store=store,
                idempotency_key=_key(message_id),
                executor=executor,
                fresh_event_proven=True,
            )
            results.append((result, expected_kind, expected_reason))

        for result, expected_kind, expected_reason in results:
            self.assertEqual(result.decision.kind, expected_kind)
            self.assertEqual(result.decision.reason_code, expected_reason)
            self.assertFalse(result.executed)
            self.assertEqual(result.outcome.status, "DENIED")
        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["total"], 0)

    async def test_fuzzy_semantic_and_config_version_gates_are_fail_closed(self):
        fuzzy_spec = _spec(allow_fuzzy=False)
        fuzzy = evaluate_policy(
            _decision(fuzzy_spec, method="EDIT_DISTANCE"),
            fuzzy_spec,
            _permissions(fuzzy_spec),
        )
        semantic_spec = _spec(allow_semantic=False)
        semantic = evaluate_policy(
            _decision(semantic_spec, method="SEMANTIC"),
            semantic_spec,
            _permissions(semantic_spec),
        )
        version = evaluate_policy(
            _decision(semantic_spec, config_version=1),
            semantic_spec,
            _permissions(semantic_spec, config_version=2),
        )

        self.assertEqual((fuzzy.kind, fuzzy.reason_code), ("PASS", "FUZZY_DISABLED"))
        self.assertEqual((semantic.kind, semantic.reason_code), ("PASS", "SEMANTIC_DISABLED"))
        self.assertEqual((version.kind, version.reason_code), ("PASS", "CONFIG_VERSION_CHANGED"))

    async def test_disabled_intent_or_untargeted_event_never_reserves(self):
        spec = _spec()
        store = _store()
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        for permissions, reason in (
            (_permissions(spec, enabled=False), "INTENT_DISABLED"),
            (_permissions(spec, targeted=False), "EVENT_NOT_ELIGIBLE"),
        ):
            message_id = f"{reason}-message"
            result = await dispatch_guarded(
                _decision(spec), spec, _request(spec, message_id),
                permission_check=lambda permissions=permissions: permissions,
                idempotency_store=store,
                idempotency_key=_key(message_id),
                executor=executor,
                fresh_event_proven=True,
            )
            self.assertEqual(result.decision.reason_code, reason)
            self.assertEqual(result.decision.kind, "PASS")

        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["total"], 0)

    async def test_request_spec_mismatch_is_rejected_before_slot_or_business(self):
        spec = _spec()
        wrong_request = CommandRequest(1, "message-1", "other.intent", ("value",), object())
        calls = 0

        async def executor(_request):
            nonlocal calls
            calls += 1
            return DispatchOutcome("OK", "TARGET", "DONE")

        store = _store()
        result = await dispatch_guarded(
            _decision(spec), spec, wrong_request,
            permission_check=lambda: _permissions(spec),
            idempotency_store=store,
            idempotency_key=_key(),
            executor=executor,
            fresh_event_proven=True,
        )

        self.assertEqual(result.decision.reason_code, "REQUEST_SPEC_MISMATCH")
        self.assertEqual(calls, 0)
        self.assertEqual((await store.counts())["total"], 0)

    async def test_diagnostics_are_fixed_dimension_and_hide_unknown_values(self):
        diagnostics = AggregateDiagnostics()
        diagnostics.record("dispatch", "EXECUTED")
        diagnostics.record("dispatch", "uid=2000107 private-session")
        diagnostics.record("private-session", "EXECUTED")

        snapshot = diagnostics.snapshot()
        self.assertEqual(snapshot["dispatch.EXECUTED"], 2)
        self.assertEqual(snapshot["dispatch.OTHER"], 1)
        self.assertEqual(snapshot["dispatch.EXECUTED"] + snapshot["dispatch.OTHER"], 3)
        self.assertNotIn("2000107", " ".join(snapshot))
        self.assertNotIn("private-session", " ".join(snapshot))


if __name__ == "__main__":
    unittest.main()
