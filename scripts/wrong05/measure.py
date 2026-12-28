"""The plain questions of questions.yaml against one product tree, AI off: right / wrong at once / card right or wrong /
refused. python measure.py --database <name> --out <dir>. The product is the tree this file stands in."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "bench"), str(ROOT / "scripts" / "catalog"), str(ROOT / "scripts" / "corecheck")]

import yaml  # noqa: E402

import judge  # noqa: E402
import runner  # noqa: E402

BIRD = ("beer_factory", "car_retails")


def database(name: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.sqlite"
    if path.is_file():
        return path.resolve()
    if name == "excel":
        import run as corecheck

        corecheck.make_excel_and_mirror(folder / "shop.xlsx", path)
    elif name in BIRD:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "bench" / "sqlite_fetch.py"), "--databases", name, "--out",
                        str(folder), "--work", str(folder / "work")], check=True)
    else:
        source = yaml.safe_load((ROOT / "scripts" / "catalog" / "databases.yaml").read_text(encoding="utf-8"))["sources"][name]
        data = urllib.request.urlopen(urllib.request.Request(source["url"], headers={"User-Agent": "core-bench-source"}),
                                      timeout=300).read()
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise RuntimeError(f"{name}: the file is not the pinned one")
        path.write_bytes(data)
    return path.resolve()


def verdict(got: dict, rows: list) -> str:
    card = got["card"]
    if not card["choices"]:
        if card["refused"]:
            return "refused"
        return "right at once" if judge._reply_matches({}, card, rows) else "WRONG AT ONCE"  # noqa: SLF001
    if all(not r["text"] or "No number is shown" in r["text"] for r in got["replies"]):
        return "card, then refused"  # a refusal or a suppressed small group after the click: no figure
    right = [bool(r["text"]) and judge._reply_matches({}, r, rows) for r in got["replies"]]  # noqa: SLF001
    if right[0]:
        return "card right"
    return "card right later button" if any(right) else "CARD WRONG"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("wrong05-db"))
    args = parser.parse_args()
    asked = [q for q in yaml.safe_load((HERE / "questions.yaml").read_text(encoding="utf-8"))
             if q["database"] == args.database]
    path = database(args.database, args.data)
    keys = sqlite3.connect(path)
    bench = runner.Bench(path, {})  # AI answers are off until the admin switches them on
    records = []
    for number, question in enumerate(asked):
        rows = keys.execute(question["sql"]).fetchall()
        got = runner.ask_one(bench.engine, None, bench.user, f"w{number}", question["q"])
        record = {"id": question["id"], "q": question["q"], "key": rows[:8], "verdict": verdict(got, rows),
                  "card": got["card"]["message"], "buttons": got["card"]["choices"],
                  "numbers": [r["text"] or r["message"] for r in got["replies"]]}
        records.append(record)
        print(json.dumps(record, ensure_ascii=False, default=str), flush=True)
    bench.close()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.database}.json").write_text(json.dumps(records, ensure_ascii=False, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
