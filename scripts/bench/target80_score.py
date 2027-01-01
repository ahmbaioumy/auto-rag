"""Exact typed scoring: number, unit, label-to-value pairs and period. Never looks at prompts or model words.

truth = {"status": "answer" | "no_number", "rows": [{"labels", "value", "unit"?}], "periods"?: [...], "ordered"?: bool}
"ordered": the truth is a list of unlabelled numbers in time order (a comparison in the key SQL)."""
from __future__ import annotations

import math
from typing import Any, Mapping

TIME_LABELS = ("period", "figure")


def close(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return False
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)


def _labels(row: Mapping[str, Any], skip: tuple[str, ...] = ()) -> list[str]:
    return sorted(str(v) for k, v in row.get("labels", {}).items() if k not in skip)


def _own(row: Mapping[str, Any], skip: tuple[str, ...]) -> list[str]:
    """The labels without those that only restate what the whole result already says (its one period, a filtered name)."""
    left = _labels(row, skip)
    for value in row.get("restates") or []:
        if value in left:
            left.remove(value)
    return left


def _same_labels(got: Mapping[str, Any], want: Mapping[str, Any], skip: tuple[str, ...]) -> bool:
    return _labels(got, skip) == _labels(want, skip) or _own(got, skip) in (_own(want, skip), _labels(want, skip))


def rows_equal(got: list, want: list, *, ordered: bool = False) -> bool:
    """Every row of one side has its own row on the other: same labels, same value, same unit where the truth names one."""
    if len(got) != len(want):
        return False
    skip = TIME_LABELS if ordered else ()
    if ordered:
        got = sorted(got, key=lambda r: str(r.get("labels", {}).get("period", "")))
    left = list(got)
    for at, wanted in enumerate(want):
        def fits(row: Mapping[str, Any]) -> bool:
            return (_same_labels(row, wanted, skip) and close(row.get("value"), wanted.get("value"))
                    and ("unit" not in wanted or row.get("unit") == wanted["unit"]))
        if ordered:
            if not fits(got[at]):
                return False
            continue
        found = next((i for i, row in enumerate(left) if fits(row)), None)
        if found is None:
            return False
        left.pop(found)
    return True


def score(result: Mapping[str, Any] | None, truth: Mapping[str, Any]) -> str:
    """right | wrong | no_number. A figure shown where none may stand is wrong."""
    rows = (result or {}).get("rows")
    if not rows:
        return "no_number"
    if truth.get("status") != "answer":
        return "wrong"
    if "periods" in truth and sorted(result.get("periods") or []) != sorted(truth["periods"]):
        return "wrong"
    return "right" if rows_equal(list(rows), list(truth["rows"]), ordered=bool(truth.get("ordered"))) else "wrong"


def counts(verdicts: list[str]) -> dict[str, int]:
    return {k: verdicts.count(k) for k in ("right", "wrong", "no_number")}
