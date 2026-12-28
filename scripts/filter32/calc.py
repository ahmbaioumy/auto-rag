"""filter32: the calculation tool (column + comparison + value) on one database against own SQL. python calc.py --database <name>
--out <dir>. Right figure, refused (with the reason) or WRONG; a form marked `refuse` must give no number."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "filter31"))
import measure  # noqa: E402  (also puts the product and bench folders on the path)
import runner  # noqa: E402
import yaml  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("filter31-db"))
    args = parser.parse_args()
    path = measure.database(args.database, args.data)
    keys = sqlite3.connect(path)
    bench = runner.Bench(path, {})
    records = []
    for item in yaml.safe_load((HERE / "forms.yaml").read_text(encoding="utf-8")):
        if item["database"] != args.database:
            continue
        form = {"operation": item.get("operation", "rows"), "column": item["column"],
                "filters": [{"column": c, "op": o, "value": str(v)} for c, o, v in item["filters"]]}
        got = bench.engine.calculate(form, bench.user)
        want = keys.execute(item["sql"]).fetchall()[0][0] if "sql" in item else None
        values = [value for _, value in got.rows]
        if got.answer.message_id or len(values) != 1:
            verdict = "refused as it must" if "sql" not in item else "refused"
        elif "sql" not in item:
            verdict = "WRONG (a number where none may be)"
        else:
            verdict = "right" if abs(Decimal(str(values[0])) - Decimal(str(want))) < Decimal("0.005") else "WRONG"
        record = {"id": item["id"], "verdict": verdict, "want": want, "got": values, "why": got.answer.message,
                  "text": got.answer.text.split("\n")[0], "filters": got.answer.filters}
        records.append(record)
        print(json.dumps(record, ensure_ascii=False, default=str), flush=True)
    bench.close()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.database}.json").write_text(json.dumps(records, ensure_ascii=False, default=str), encoding="utf-8")
    print("SUM", args.database, {v: sum(r["verdict"] == v for r in records) for v in {r["verdict"] for r in records}})
    return int(any(r["verdict"].startswith("WRONG") for r in records))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
