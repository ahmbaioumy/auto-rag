"""S0 oracle checks and strict red tests for later G5 refresh implementation."""

import ast
from pathlib import Path

import pytest

from autorag.engine import refresh_contract
from autorag.tests.fixtures.g5.refresh_cases import FRESHNESS_CASES, REFRESH_CASES
from autorag.testsupport.g5_oracle import expected_freshness


def test_synthetic_oracle_cases_are_nonempty_and_independent() -> None:
    assert REFRESH_CASES
    assert FRESHNESS_CASES
    oracle_path = Path(__file__).parents[1] / "testsupport" / "g5_oracle.py"
    tree = ast.parse(oracle_path.read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported.update(node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom))
    assert not any(name == "autorag" or name.startswith("autorag.") for name in imported)
    assert expected_freshness("historical", 4.0, 4.0) == "historical"
    assert expected_freshness("historical", 4.01, 4.0) == "refuse"
    assert expected_freshness("latest", 0.0, 4.0) == "refuse"


def test_contract_carries_complete_g4_handoff() -> None:
    assert refresh_contract.AnswerHandoff.__dataclass_fields__.keys() >= {
        "question", "principal_id", "authorization", "pin", "source_watermarks", "cache_identity", "freshness"
    }
    assert refresh_contract.CacheIdentity.__dataclass_fields__.keys() >= {
        "question", "principal_id", "effective_role_scope", "knowledge_generation", "acl_version", "source_watermarks"
    }


@pytest.mark.parametrize("case", [
    "changed-answer-through-source-path", "authorized-and-unauthorized-change", "delete-disappearance",
    "grant-and-revoke", "freshness-boundary-and-restart", "warm-cache-freshness", "mixed-source-freshness",
    "completeness-and-paging-failure", "complete-empty-source", "two-source-preservation",
    "cursor-publication-run-status-crash-replay", "warm-cache-knowledge-change",
    "revoke-warm-cache-rollback-recovery", "catch-up-invocation-and-coalescing", "unavailable-credentials",
])
@pytest.mark.xfail(strict=True, reason="S0 freezes the contract; S1/S-B implements refresh behavior")
def test_refresh_behavior_red(case: str) -> None:
    assert hasattr(refresh_contract, "RefreshCoordinator"), f"missing refresh behavior: {case}"

