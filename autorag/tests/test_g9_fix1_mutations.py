"""G9 fix rounds: mutation proof. One test per finding (1-6 and 8): the regression tests must pass as they are, and must FAIL
when the protection they guard is removed (the mutation is applied by monkeypatching the product code for that run only).

A surviving mutant (its regression test still passes), a skipped regression test or a missing regression test fails here.
Finding 7 has no mutation test: native-child prevention is the named HOLD-G9-7-NATIVE-CHILD (open, bound to S1-N).
"""

from __future__ import annotations

import threading
import unittest
from collections.abc import Sequence
from contextlib import ExitStack, closing
from typing import Any
from unittest.mock import patch

from autorag.engine.auth_session import MSG_REVOKED, AuthError
from autorag.engine.auth_store import AuthStore
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import CancelToken, LocalModelAdapter

_AS = "autorag.tests.test_g9_auth_store"
_RB = "autorag.tests.test_g9_release_boundary"
_AB = "autorag.tests.test_g9_answer_boundary"
_CN = "autorag.tests.test_g9_canary"
_MA = "autorag.tests.test_model_adapter"


def _run(test_id: str) -> unittest.TestResult:
    suite = unittest.defaultTestLoader.loadTestsFromName(test_id)  # a wrong id raises here: a missing test is a failure
    result = unittest.TestResult()
    suite.run(result)
    return result


def _validate_without_lock_and_first_login_checks(self: AuthStore, token: str, *, for_password_change: bool = False) -> Any:
    """validate() as it was before fix round 1 finding 4: signature, deletion and generation only."""
    assert self.codec is not None
    claims = self.codec.peek(token)
    with closing(self._connect()) as conn:
        row = self._user(conn, claims.principal_id)
    if row is None or not row["active"]:
        raise AuthError(MSG_REVOKED, self.svc.get_message(MSG_REVOKED))
    return self.codec.verify(token, current_generation=int(row["session_generation"]))


class TestMutations(unittest.TestCase):
    def _baseline_passes(self, ids: Sequence[str]) -> None:
        for test_id in ids:
            result = _run(test_id)
            self.assertGreaterEqual(result.testsRun, 1, test_id)
            self.assertFalse(result.skipped, f"regression test skipped: {test_id}")
            self.assertTrue(result.wasSuccessful(), f"baseline must pass: {test_id}: {result.failures + result.errors}")

    def _mutant_dies(
        self,
        name: str,
        ids: Sequence[str],
        *patches: Any,
        expected: dict[str, str] | None = None,
    ) -> None:
        """Every named test must fail ONLY by its expected assertion; errors, skips or other failures are invalid."""
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            for test_id in ids:
                result = _run(test_id)
                self.assertGreaterEqual(result.testsRun, 1, test_id)
                self.assertFalse(result.skipped, f"regression test skipped under mutant {name}: {test_id}")
                self.assertFalse(
                    result.errors,
                    f"MUTANT INVALID ({name}): {test_id} hit setup/import/runtime error: {result.errors}",
                )
                self.assertFalse(result.wasSuccessful(), f"MUTANT SURVIVED ({name}): {test_id} still passes")
                self.assertEqual(
                    len(result.failures),
                    1,
                    f"MUTANT INVALID ({name}): expected exactly 1 assertion failure for {test_id}, got {len(result.failures)}",
                )
                failed_case, traceback_text = result.failures[0]
                self.assertEqual(
                    failed_case.id(),
                    test_id,
                    f"MUTANT INVALID ({name}): expected failure in {test_id}, got {failed_case.id()}",
                )
                if expected is not None:
                    needle = expected[test_id]
                    self.assertIn(
                        needle,
                        traceback_text,
                        f"MUTANT INVALID ({name}): {test_id} failed on unexpected assertion (expected {needle!r}):\n{traceback_text}",
                    )

    # ---- 1 bootstrap: owner-only DACL, atomic first admin --------------------------------------------------------
    def test_finding_1(self) -> None:
        concurrent = f"{_AS}.TestBootstrap.test_concurrent_bootstrap_creates_exactly_one_admin"
        dacl = f"{_AS}.TestBootstrap.test_owner_sid_comes_from_process_token_and_dacl_is_owner_only"
        self._baseline_passes([concurrent, dacl])
        original = AuthStore.create_user

        def ignore_require_empty(self: AuthStore, *args: Any, **kwargs: Any) -> None:
            original(self, *args, **{**kwargs, "require_empty": False})

        self._mutant_dies(
            "require_empty removed",
            [concurrent],
            patch.object(AuthStore, "create_user", ignore_require_empty),
            expected={concurrent: 'self.assertEqual(outcomes.count("ok"), 1)'},
        )
        self._mutant_dies(
            "no owner-only DACL",
            [dacl],
            patch("autorag.engine.auth_store.restrict_to_owner", lambda *a, **k: None),
            expected={dacl: 'self.assertEqual(acl["sids"], [sid])'},
        )

    # ---- 2 generations never reused -------------------------------------------------------------------------------
    def test_finding_2(self) -> None:
        recreated = f"{_AS}.TestAccountIdentity.test_deleted_then_recreated_principal_rejects_the_old_token"
        never_repeat = f"{_AS}.TestAccountIdentity.test_generations_never_repeat_across_accounts_and_resets"
        ids = [recreated, never_repeat]
        self._baseline_passes(ids)
        self._mutant_dies(
            "constant generation",
            ids,
            patch.object(AuthStore, "_next_generation", staticmethod(lambda conn: 1)),
            expected={
                recreated: 'self.assertGreater(self.store.session_generation("u1"), old_generation)',
                never_repeat: "self.assertEqual(len(set(seen)), len(seen))",
            },
        )

    # ---- 3 password reset is ledgered -----------------------------------------------------------------------------
    def test_finding_3(self) -> None:
        ids = [f"{_AS}.TestResetLedger.test_password_reset_is_ledgered_with_versions_and_no_secret"]
        self._baseline_passes(ids)
        original = AuthStore._append_intent

        def skip_reset(self: AuthStore, conn: Any, principal_id: str, account_id: str, action: str, before: Any, arg: Any) -> None:
            if action != "password_reset":
                original(self, conn, principal_id, account_id, action, before, arg)

        self._mutant_dies(
            "reset not ledgered",
            ids,
            patch.object(AuthStore, "_append_intent", skip_reset),
            expected={ids[0]: "self.assertTrue(ledger_file.exists())"},
        )

    # ---- 4 locked / must-change sessions --------------------------------------------------------------------------
    def test_finding_4(self) -> None:
        locked = f"{_AS}.TestRestrictedSessions.test_locked_account_session_is_refused_even_with_a_valid_token"
        change = f"{_AS}.TestRestrictedSessions.test_must_change_token_can_only_change_the_password"
        self._baseline_passes([locked, change])
        self._mutant_dies(
            "no lock / must-change check",
            [locked, change],
            patch.object(AuthStore, "validate", _validate_without_lock_and_first_login_checks),
            expected={
                locked: "with self.assertRaises(AuthError) as ctx:",
                change: "with self.assertRaises(AuthError) as ctx:",
            },
        )

    # ---- 5 + N3 one lock for release decision, cancel and halt ------------------------------------------------------
    def test_finding_5(self) -> None:
        halt_waits = f"{_RB}.TestStopInsideTheDecision.test_halt_waits_for_the_decision_and_nothing_new_is_released_afterwards"
        one_lock = f"{_RB}.TestOneLock.test_cancel_and_halt_share_the_release_lock"
        cancel_waits = f"{_RB}.TestStopInsideTheDecision.test_cancel_waits_for_the_decision_and_the_answer_stays_out"
        before = f"{_RB}.TestStopBeforeTheDecision.test_halt_after_the_last_early_check_discards_the_answer"
        self._baseline_passes([halt_waits, one_lock, cancel_waits, before])
        self._mutant_dies(
            "halt uses its own lock", [halt_waits, one_lock],
            patch("autorag.engine.egress_guard.RELEASE_LOCK", threading.RLock()),
        )

        def cancel_without_lock(self: CancelToken) -> None:
            self._event.set()
            with self._guard:
                waiting = list(self._conds)
            for cond in waiting:
                with cond:
                    cond.notify_all()

        self._mutant_dies("cancel without the lock", [cancel_waits, one_lock], patch.object(CancelToken, "cancel", cancel_without_lock))
        self._mutant_dies(
            "halt never takes effect", [before],
            patch.object(EgressGuard, "halt", lambda self, **kw: None),
        )

    # ---- 6 masking at the real answer boundary --------------------------------------------------------------------
    def test_finding_6(self) -> None:
        keys = f"{_CN}.TestCanaries.test_canaries_used_as_dictionary_keys_never_reach_audit_sqlite"
        known = f"{_CN}.TestCanaries.test_numeric_id_redacted_by_known_value_not_only_pattern"
        real = f"{_AB}.TestAnswerBoundary.test_canaries_absent_from_the_real_entry_points_output_logs_and_audit"
        self._baseline_passes([keys, known, real])
        self._mutant_dies("keys not masked", [keys, real], patch("autorag.engine.audit._mask_key", lambda key, known_: key))
        self._mutant_dies("known values ignored", [known], patch("autorag.engine.audit._make_known", lambda values: None))
        self._mutant_dies("released object not masked", [real], patch.object(LocalModelAdapter, "_mask_final", lambda self, result: result))

    # ---- 8 timing weaknesses (r08, queue overflow, total deadline) ------------------------------------------------
    def test_finding_8(self) -> None:
        r08 = f"{_MA}.TestModelAdapter.test_r08_halt_during_model_request_discards_response"
        queue = f"{_MA}.TestModelAdapter.test_queue_overflow_rejected_msg_off_06"
        trickle = "autorag.tests.test_g9_deadline.TestSingleReleasePoint.test_trickling_response_is_cut_at_the_total_deadline"
        self._baseline_passes([r08, queue, trickle])
        self._mutant_dies("halt never requested", [r08], patch.object(EgressGuard, "halt", lambda self, **kw: None))

        original_swap = LocalModelAdapter.swap_slot

        def no_backlog(self: LocalModelAdapter, new_slot: Any) -> None:
            import dataclasses

            original_swap(self, dataclasses.replace(new_slot, pending_limit=0))

        self._mutant_dies(
            "no pending backlog", [queue],
            patch.object(LocalModelAdapter, "swap_slot", no_backlog),
            patch(f"{_MA}._QUEUE_WAIT_SEC", 5.0),  # shortens ONLY the queue polling (the mutant never queues); waiting for t1 to start keeps its full wait
            # pending_limit=0 rejects the 2nd request at once (model_adapter.py:407), so _waiting never reaches 1: the assertEqual(adapter._waiting, 1) in test_queue_overflow_rejected_msg_off_06 always fails
            expected={queue: "0 != 1"},
        )
        # Real timing mutant: disabling _stop_reason lets a trickling response run past the total deadline (no 1 ms child timeout).
        self._mutant_dies(
            "total deadline ignored", [trickle],
            patch.object(LocalModelAdapter, "_stop_reason", lambda self, d, c: None),
            # the mutant still ends in a late ModelDeadlineError (model_adapter.py:584/606 use the raw clock), so assertRaises passes; the 2nd assert (all 40 chunks read) is what dies
            expected={trickle: "not less than 25"},
        )


def _dummy_pass_probe() -> None:
    pass


class _HarnessProbeCase(unittest.TestCase):
    def test_expected_probe(self) -> None:
        _dummy_pass_probe()


class TestMutationHarnessSelfTest(unittest.TestCase):
    """Row 14 self-tests: _mutant_dies accepts ONLY the expected test id + assertion; errors/other failures are invalid."""

    def test_unrelated_failure_is_not_a_catch(self) -> None:
        probe_id = f"{__name__}._HarnessProbeCase.test_expected_probe"
        harness = TestMutations("run")
        # 1. Unmutated named test must pass first
        harness._baseline_passes([probe_id])

        # 2. A surviving (still-passing) mutant is rejected
        with self.assertRaises(AssertionError) as ctx_surv:
            harness._mutant_dies("no-op", [probe_id], expected={probe_id: "EXPECTED_NEEDLE"})
        self.assertIn("MUTANT SURVIVED", str(ctx_surv.exception))

        # 3. Setup/import/runtime error is NOT a valid catch
        def raise_runtime() -> None:
            raise RuntimeError("boom")

        with self.assertRaises(AssertionError) as ctx_err:
            harness._mutant_dies(
                "runtime error",
                [probe_id],
                patch(f"{__name__}._dummy_pass_probe", raise_runtime),
                expected={probe_id: "EXPECTED_NEEDLE"},
            )
        self.assertIn("setup/import/runtime error", str(ctx_err.exception))

        # 4. Assertion failure on an UNRELATED assertion is NOT a valid catch
        def fail_wrong_assertion() -> None:
            raise AssertionError("unrelated failure text")

        with self.assertRaises(AssertionError) as ctx_wrong:
            harness._mutant_dies(
                "wrong assertion",
                [probe_id],
                patch(f"{__name__}._dummy_pass_probe", fail_wrong_assertion),
                expected={probe_id: "EXPECTED_NEEDLE"},
            )
        self.assertIn("unexpected assertion", str(ctx_wrong.exception))

        # 5. Failure on a DIFFERENT test id is NOT a valid catch
        class _WrongCase(unittest.TestCase):
            def test_other(self) -> None:
                self.fail("EXPECTED_NEEDLE")

        fake_result = unittest.TestResult()
        fake_result.testsRun = 1
        try:
            _WrongCase("test_other").fail("EXPECTED_NEEDLE")
        except AssertionError as exc:
            fake_result.failures.append((_WrongCase("test_other"), str(exc)))

        with self.assertRaises(AssertionError) as ctx_id:
            with patch(f"{__name__}._run", return_value=fake_result):
                harness._mutant_dies("wrong id", [probe_id], expected={probe_id: "EXPECTED_NEEDLE"})
        self.assertIn("expected failure in", str(ctx_id.exception))

        # 6. Exact test id + expected assertion IS a valid catch
        def fail_expected() -> None:
            raise AssertionError("EXPECTED_NEEDLE happened")

        harness._mutant_dies(
            "expected assertion",
            [probe_id],
            patch(f"{__name__}._dummy_pass_probe", fail_expected),
            expected={probe_id: "EXPECTED_NEEDLE"},
        )


if __name__ == "__main__":
    unittest.main()
