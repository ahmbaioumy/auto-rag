"""Strict S0 red tests for G5 authorization ordering and cache safety."""

import pytest

from autorag.engine import refresh_contract


@pytest.mark.parametrize("case", [
    "authorization-before-retrieval", "authorization-before-cache-read", "acl-version-in-cache-key",
    "revoke-with-warm-cache-denied", "answer-assembly-recheck", "changed-acl-prevents-cache-write",
])
@pytest.mark.xfail(strict=True, reason="S0 types define the handoff; G4 PolicyGate/G5 integration implements enforcement")
def test_acl_behavior_red(case: str) -> None:
    assert hasattr(refresh_contract, "PolicyGate"), f"missing ACL behavior: {case}"
