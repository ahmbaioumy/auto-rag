"""The app's own published layer against the prepared layer of the same database, table by table and column by column.

    python scripts/catalog/compare_layers.py NAME OUTPUT-FOLDER SQLITE-DIR

Reads OUTPUT-FOLDER/layer-NAME.json (written by scripts/web/real_sets.py), writes OUTPUT-FOLDER/compare-NAME.json."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import world as W  # noqa: E402


def keyed(entries):
    return {(str(t).casefold(), str(c).casefold()): (str(kind), str(role)) for t, c, kind, role in entries}


def compare(prepared, automatic) -> dict:
    mine, theirs = keyed(automatic), keyed(prepared)
    tables = {t for t, _c in theirs}
    have = {t for t, _c in mine}
    return {"tables_prepared": len(tables), "tables_automatic": len(have),
            "missing_tables": sorted(tables - have), "extra_tables": sorted(have - tables),
            "missing_columns": sorted(f"{t}.{c}" for t, c in theirs.keys() - mine.keys()),
            "extra_columns": sorted(f"{t}.{c}" for t, c in mine.keys() - theirs.keys()),
            "different": sorted(f"{t}.{c}: {theirs[(t, c)]} -> {mine[(t, c)]}"
                                for t, c in theirs.keys() & mine.keys() if theirs[(t, c)] != mine[(t, c)])}


def main(name: str, out: Path, sqlite_dir: Path) -> int:
    found = out / f"layer-{name}.json"
    database = sqlite_dir / f"{name}.sqlite"
    if not found.is_file() or not database.is_file():
        print(f"COMPARE {name}: nothing to compare")
        return 0
    automatic = [(t, c, kind, role) for t, c, kind, _n, role in json.loads(found.read_text(encoding="utf-8"))["entries"]]
    made, _auth = W.start(database)
    try:
        W.confirm(made, everything=True)
        prepared = [(e.table, e.column, str(e.kind), str(e.role)) for e in made.model().entries]
    finally:
        made.close()
    result = compare(prepared, automatic)
    (out / f"compare-{name}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(f"COMPARE {name}: tables {result['tables_automatic']} of {result['tables_prepared']}, missing columns "
          f"{len(result['missing_columns'])}, extra {len(result['extra_columns'])}, different {len(result['different'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()))
