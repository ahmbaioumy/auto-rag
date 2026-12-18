"""WO-G3-KNOW S5b proof (S5 part): the nine CORE-METRIC-02-G3 cases run through the metric guards on the neutral fixture.

Each allowed case builds the guard's plan, EXECUTES it on the fixture database and compares the result with the independently
authored answer key; each refusal must run no SQL. S6 extends this script with the remaining G3 proofs. The proof reads the key,
the engine never does. No network, no model: the sockets are blocked while it runs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

import sqlglot
import yaml

from autorag.engine import knowledge_resolve as kr
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.proofs._paths import display_path
from autorag.testsupport import g3_fixture, g3_metric_model, g3_netguard

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_KEY_PATH = _REPO_ROOT / "autorag" / "tests" / "fixtures" / "g3" / "answer_key.yaml"
_BENCHMARK = (
    _REPO_ROOT / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit" / "docs" / "V6_1_BENCHMARK_RESULTS.md"
)
_DEFAULT_OUT = Path("PROJECT_HQ/WORK_ORDERS/g3_evidence/proof_g3_knowledge.json")
_SQLITE = "sqlite"
_CASES = tuple(f"CORE-METRIC-02-G3-{n:02d}" for n in range(1, 10))


class _Counting:
    def __init__(self, path: Path) -> None:
        self.conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        self.statements = 0
        self.conn.set_trace_callback(self._count)

    def _count(self, _sql: str) -> None:
        self.statements += 1

    def run(self, decision: mg.Decision) -> Any:
        return self.conn.execute(decision.sql(_SQLITE)).fetchall()


def _same(actual: Any, expected: Any, tolerance: float) -> bool:
    if expected is None or actual is None:
        return actual is expected
    if isinstance(expected, int) and not isinstance(expected, bool):
        return actual == expected
    return abs(float(actual) - float(expected)) <= tolerance


def _kit_core_metric_01() -> int:
    import re

    line = next(row for row in _BENCHMARK.read_text(encoding="utf-8").splitlines() if "Verified metric with composite" in row)
    return int(re.search(r"Total ([\d,]+)", line).group(1).replace(",", ""))  # type: ignore[union-attr]


def run_metric_cases(db_path: Path) -> list[dict[str, Any]]:
    key = yaml.safe_load(_KEY_PATH.read_text(encoding="utf-8"))["vectors"]
    tolerance = float(ConfigService().load().get("verifier.decimal_abs_tol"))
    model = g3_metric_model.build_model()
    items = g3_metric_model.load_items()
    settings = kr.ResolveSettings.from_config()
    formula = lambda kpi: g3_metric_model.kpi_formula(items, kpi)  # noqa: E731
    day = dt.date.fromisoformat
    db = _Counting(db_path)
    results: list[dict[str, Any]] = []

    class _Reader:
        def read_items(self) -> list[Any]:
            return list(items)

    def record(case: str, ok: bool, expected: Any, actual: Any, decision: mg.Decision | None, before: int, **extra: Any) -> None:
        results.append({
            "case": case, "passed": bool(ok), "expected": expected, "actual": actual,
            "decision": None if decision is None else {"allowed": decision.allowed, "message_id": decision.message_id, "reason": decision.reason},
            "sql": decision.sql(_SQLITE) if decision is not None and decision.plan is not None else None,
            "statements_run": db.statements - before, **extra,
        })

    def allowed(case: str, decision: mg.Decision, expected: Any, before: int, pick: Any = None, **extra: Any) -> None:
        value = pick(db.run(decision)) if decision.allowed else None
        record(case, decision.allowed and _same(value, expected, tolerance), expected, value, decision, before, **extra)

    def refused(case: str, decision: mg.Decision, message_id: str, before: int, **extra: Any) -> None:
        ok = (not decision.allowed) and decision.plan is None and decision.message_id == message_id and db.statements == before
        record(case, ok, {"status": "refused", "message_id": message_id}, {"status": "refused" if not decision.allowed else "allowed", "message_id": decision.message_id}, decision, before, **extra)

    first = lambda rows: rows[0][0]  # noqa: E731
    plain = lambda metric, text, **more: mg.plan_metric(model, mg.Request(metric=metric, formula=text, **more), dialect=_SQLITE)  # noqa: E731

    # 01 distinct count recomputed from base keys
    before = db.statements
    d = plain("Buyer count", formula("BUYER_COUNT"))
    allowed("CORE-METRIC-02-G3-01", d, key["CORE-METRIC-02-G3-01"]["result"], before, first)

    # 02 finer than the stored grain: refused, no SQL
    before = db.statements
    d = plain("Target total", formula("TARGET_TOTAL"), time_unit="day")
    refused("CORE-METRIC-02-G3-02", d, key["CORE-METRIC-02-G3-02"]["result"]["message_id"], before)

    # 03 join that fans out: correct after pre-aggregation to the fact grain
    before = db.statements
    d = plain("Shipping total", formula("SHIPPING_TOTAL"), join_tables=("order_lines",))
    allowed("CORE-METRIC-02-G3-03", d, key["CORE-METRIC-02-G3-03"]["result"]["value"], before, first, trap_value=key["CORE-METRIC-02-G3-03"]["result"]["trap_value"])

    # 04 definition that changes on a date
    wanted = key["CORE-METRIC-02-G3-04"]["result"]
    windows = ((day("2026-02-28"), (day("2026-02-01"), day("2026-03-01"))), (day("2026-03-01"), (day("2026-03-01"), day("2026-04-01"))))
    before, values, winners = db.statements, [], []
    for as_of, period in windows:
        out = kr.resolve("cm02_04", {}, as_of, _Reader(), settings)
        winners.append(out.winner_ids[0] if out.winner_ids else None)
        decision = mg.plan_resolved(out, items, model, metric="Net sales", period=period, dialect=_SQLITE)
        values.append(first(db.run(decision)) if decision.allowed else None)
    record("CORE-METRIC-02-G3-04", values == wanted["values"] and winners == [r["winner_item_id"] for r in wanted["resolution"]], wanted["values"], values, None, before, winners=winners)

    # 05 half-open interval
    before = db.statements
    d = plain("Sales", formula("SALES_SUM"), period=(day("2026-02-01"), day("2026-03-01")))
    allowed("CORE-METRIC-02-G3-05", d, key["CORE-METRIC-02-G3-05"]["result"], before, first)

    # 06 semi-additive balance: last value per period
    before = db.statements
    d = plain("Total balance", formula("TOTAL_BALANCE"), additivity="semi_additive:last", period=(day("2026-02-01"), day("2026-03-01")))
    allowed("CORE-METRIC-02-G3-06", d, key["CORE-METRIC-02-G3-06"]["result"], before, first)

    # 07 ratio: sum over sum in the contract division form
    before = db.statements
    d = plain("Fulfilment rate", formula("FULFIL_RATE"))
    allowed("CORE-METRIC-02-G3-07", d, key["CORE-METRIC-02-G3-07"]["result"], before, first)

    # 08 conflict: refused with the conflict message, both sides listed
    before = db.statements
    out = kr.resolve("cm02_08", {}, day("2026-06-01"), _Reader(), settings)
    d = mg.plan_resolved(out, items, model, metric="Sales", dialect=_SQLITE)
    wanted_sides = sorted(s["item_id"] for s in key["CORE-METRIC-02-G3-08"]["result"]["sides"])
    refused("CORE-METRIC-02-G3-08", d, key["CORE-METRIC-02-G3-08"]["result"]["message_id"], before, sides=sorted(d.side_ids), sides_expected=wanted_sides)
    results[-1]["passed"] = results[-1]["passed"] and sorted(d.side_ids) == wanted_sides

    # 09 fixed-sum metric through the registry = CORE-METRIC-01's independently stated value
    before = db.statements
    out = kr.resolve("cm02_09", {}, day("2026-06-01"), _Reader(), settings)
    d = mg.plan_resolved(out, items, model, metric="Core amount", dialect=_SQLITE)
    stated = _kit_core_metric_01()
    allowed("CORE-METRIC-02-G3-09", d, stated, before, first, key_value=key["CORE-METRIC-02-G3-09"]["result"], kit_value=stated)
    db.conn.close()
    return results


def build_report(work_dir: Path) -> dict[str, Any]:
    with g3_netguard.sockets_blocked():
        db_path = g3_fixture.build_g3_sqlite(work_dir / "g3.sqlite")
        cases = run_metric_cases(db_path)
    loaded = sorted(name for name in sys.modules if name.endswith("model_adapter"))
    return {
        "proof": "G3 knowledge S5b (metric guards)",
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "sqlglot_version": sqlglot.__version__,
        "dialect_for_execution": _SQLITE,
        "model_adapter_modules_loaded": loaded,
        "sockets_blocked_while_running": True,
        "metrics": {
            "cases": cases,
            "passed": sum(1 for c in cases if c["passed"]),
            "total": len(cases),
            "all_nine_present": [c["case"] for c in cases] == list(_CASES),
        },
        "result": "PASS" if len(cases) == len(_CASES) and all(c["passed"] for c in cases) and not loaded else "FAIL",
        "note": "CORE-METRIC-02 cases that stay for G4: plan EXPLAIN parity and the natural-language route.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        report = build_report(Path(tmp))
    out = args.out if args.out.is_absolute() else _REPO_ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(f"{report['result']}: {report['metrics']['passed']}/{report['metrics']['total']} cases; wrote {display_path(out)}")
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
