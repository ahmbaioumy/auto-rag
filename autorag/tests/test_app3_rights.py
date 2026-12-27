"""App join step B: the AuthStore is the one rights store; PolicyGate and the G5-shaped AclStore adapter read it. Deny by default.

Untested when written (builder runs no tests).
"""

from __future__ import annotations

import tempfile
import unittest
from unittest import mock
from pathlib import Path
from unittest.mock import patch

from autorag.engine import policy_gate as pg
from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import AuthError, SessionTokenCodec
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import ConfigService
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sensitive import build_policy
from autorag.tests import test_g4_engine as te
from autorag.tests import test_g9_auth_store as ta

setUpModule = te.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = te.tearDownModule  # noqa: N816


def _auth(case: unittest.TestCase) -> AuthStore:
    patcher = patch("autorag.engine.auth_session._derive", ta._fast_derive)
    patcher.start()
    case.addCleanup(patcher.stop)
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    case.addCleanup(folder.cleanup)
    root = Path(folder.name)
    svc = ConfigService()
    # a codec as the app passes one (app_main): the revocation ledger is authenticated with a key derived from it
    store = AuthStore(root / "auth_acl.sqlite", svc.load(), config_service=svc, audit_store=AuditStore(root / "audit.sqlite"),
                      codec=SessionTokenCodec(ta._KEY, svc.load(), config_service=svc), ledger_path=root / "revocation_ledger.jsonl")
    for role in ("analyst", "viewer"):
        store.ensure_role(role)
    store.create_user("ann", ta._PW, roles=("analyst",), must_change=False)
    store.create_user("bob", ta._PW, roles=("viewer",), must_change=False)
    return store


def _gate(auth: AuthStore | None) -> pg.PolicyGate:
    svc = ConfigService()
    return pg.PolicyGate(AuthPolicySource(auth), sensitive=build_policy(svc.load(), svc), mask_enabled=True)


class RightsStoreTests(unittest.TestCase):
    def test_grant_is_per_role_and_everything_else_is_denied(self) -> None:
        auth = _auth(self)
        gate = _gate(auth)
        self.assertFalse(gate.check("ann", ("src/obs/talk",)).allowed)  # nothing granted yet
        before = auth.acl_epoch()
        auth.grant_resource("analyst", ["src/obs"])
        self.assertGreater(auth.acl_epoch(), before)
        self.assertTrue(gate.check("ann", ("src/obs/talk",)).allowed)  # a parent grant covers its columns
        self.assertFalse(gate.check("bob", ("src/obs/talk",)).allowed)  # second user, other role
        self.assertFalse(gate.check("ann", ("docs/kpi",)).allowed)
        self.assertFalse(gate.check("nobody", ("src/obs/talk",)).allowed)
        auth.grant_resource("analyst", ["src/obs/talk"], deny_rule=True)
        self.assertFalse(gate.check("ann", ("src/obs/talk",)).allowed)  # an explicit DENY wins
        with self.assertRaises(AuthError):
            auth.grant_resource("ghost_role", ["src/obs"])

    def test_revoke_is_ledgered_and_a_role_with_rules_cannot_be_deleted(self) -> None:
        auth = _auth(self)
        auth.grant_resource("analyst", ["src/obs"])
        epoch = auth.revoke_resource("analyst", ["src/obs"])
        self.assertEqual(auth.acl_epoch(), epoch)
        self.assertIn("grant_revoke", [action for _kind, action in auth.ledger_actions()])
        self.assertFalse(_gate(auth).check("ann", ("src/obs/talk",)).allowed)
        auth.grant_resource("viewer", ["docs"])
        auth.remove_role("bob", "viewer")
        with self.assertRaises(AuthError):
            auth.delete_role("viewer")  # its rules would come back with a new role of the same name

    def test_a_disabled_user_has_no_rights(self) -> None:
        auth = _auth(self)
        auth.grant_resource("analyst", ["src/obs"])
        auth.create_user("adm", ta._PW, roles=("admin",), must_change=False)  # keeps one admin, so disabling ann is allowed
        auth.disable_user("ann")
        self.assertFalse(_gate(auth).check("ann", ("src/obs/talk",)).allowed)

    def test_no_store_denies_everything(self) -> None:
        gate = _gate(None)
        self.assertFalse(gate.check("ann", ("src/obs",)).allowed)
        acl = AuthAcl(None, gate)
        self.assertFalse(acl.check("ann", ("src/obs",)).allowed)
        with self.assertRaises(PermissionError):
            acl.grant("ann", ("analyst",), ("src/obs",))

    def test_the_adapter_decides_like_the_gate_and_refuses_an_empty_list(self) -> None:
        auth = _auth(self)
        gate = _gate(auth)
        acl = AuthAcl(auth, gate)
        acl.grant("ann", ("analyst",), ("src",))
        self.assertTrue(acl.check("ann", ("src",)).allowed)
        self.assertFalse(acl.check("ann", ()).allowed)
        self.assertFalse(acl.check("bob", ("src",)).allowed)
        with self.assertRaises(PermissionError):
            acl.grant("bob", ("analyst",), ("src",))  # a role the user does not hold
        version = acl.current_version()
        acl.revoke("ann", ("src",))
        self.assertNotEqual(acl.current_version(), version)
        self.assertFalse(acl.check("ann", ("src",)).allowed)


class RightsInTheAnswerTests(unittest.TestCase):
    """The G4 engine with its policy read from the AuthStore."""

    def world(self) -> tuple[te.World, AuthStore]:
        world = te.World(self)
        auth = _auth(self)
        auth.grant_resource("analyst", ["src/obs", "docs"])
        world.gate._source = AuthPolicySource(auth)  # noqa: SLF001 - the one place the test swaps the rights source
        return world, auth

    def test_granted_user_gets_the_number_and_a_second_user_does_not(self) -> None:
        world, _auth_store = self.world()
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")
        other = world.engine.answer("What is AHT?", "bob")
        self.assertEqual((other.text, other.message_id), ("", "MSG-SEM-31"))  # forbidden reads like not existing

    def test_with_the_setting_on_a_missing_right_is_said_and_nothing_is_named(self) -> None:
        world, _auth_store = self.world()
        self.assertEqual(world.ask("What is AHT?").text, "Average handle time: 82.00 seconds")  # the question is answerable
        real = world.engine._service.engine_setting  # noqa: SLF001
        with mock.patch.object(world.engine._service, "engine_setting",  # noqa: SLF001
                               lambda section, key: True if key == "missing_right_reason" else real(section, key)):
            other = world.engine.answer("What is AHT?", "bob")
            self.assertEqual((other.text, other.message_id), ("", "MSG-ACL-01"))
            self.assertEqual(other.message, "You do not have permission to access the data required for this question.")
            self.assertEqual(world.engine.answer("What is zorble?", "bob").message_id, "MSG-SEM-31")

    def test_a_revoke_during_the_answer_releases_nothing(self) -> None:
        """The revoke arrives after the k-th read, for every read the answer makes. An early one is told like a figure that does
        not exist (T7); after the last read only the permission-changed refusal is right."""
        world, _auth = self.world()
        reads: list[str] = []
        first = world.connector.execute_query
        world.connector.execute_query = lambda sql, *args: (reads.append(sql), first(sql, *args))[1]  # type: ignore[method-assign]
        self.assertIsNone(world.ask("What is AHT?").message_id)
        self.assertTrue(reads)
        for k in range(1, len(reads) + 1):
            with self.subTest(revoked_after_read=k):
                world, auth = self.world()
                real = world.connector.execute_query
                seen: list[str] = []

                def revoke(sql: str, *args: object, real=real, auth=auth, seen=seen, k=k) -> list:
                    rows = real(sql, *args)
                    seen.append(sql)
                    if len(seen) == k:
                        auth.revoke_resource("analyst", ["src/obs"])
                    return rows

                world.connector.execute_query = revoke  # type: ignore[method-assign]
                out = world.ask("What is AHT?")
                self.assertEqual(out.text, "")
                changed = ("MSG-ACC-01", "MSG-ACC-02")
                self.assertIn(out.message_id, changed if k == len(reads) else (*changed, "MSG-SEM-31"))


if __name__ == "__main__":
    unittest.main()
