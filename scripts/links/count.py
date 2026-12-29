"""links1: how many declared links of a public SQLite database are found again when the declarations are taken away.

Modes: keys = primary and unique keys stay declared, foreign keys gone; bare = nothing declared.
Usage: python scripts/links/count.py <out.json> <database.sqlite> [...]   (the code of this checkout is measured)"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
import types
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from autorag.tests.test_g2_discovery import _cfg, _sqlite_scan  # noqa: E402
from autorag.tests.test_g2_join_evidence import _propose  # noqa: E402


def one(path: Path, tmp: Path) -> dict:
    ext = tmp / "empty.db"
    sqlite3.connect(ext).close()
    world = types.SimpleNamespace(main_path=path, ext_path=ext, ext_alias="ext")
    cfg = _cfg()
    started = time.monotonic()
    snap = _sqlite_scan(world, cfg)
    tables = {t.name.lower(): t for t in snap.tables}
    truth = set()  # (child, column, parent, column), single columns only, declared by the database itself
    for fk in snap.foreign_keys:
        if len(fk.columns) == 1 and fk.ref_table.lower() in tables and fk.table.lower() in tables:
            ref = fk.ref_columns[0] or (tables[fk.ref_table.lower()].primary_key or ("",))[0]
            truth.add((fk.table.lower(), fk.columns[0].lower(), fk.ref_table.lower(), ref.lower()))
    out = {"declared": len(truth), "scan_seconds": round(time.monotonic() - started), "modes": {}}
    for mode in ("keys", "bare"):
        bare = snap.model_copy(deep=True)
        bare.foreign_keys = []
        if mode == "bare":
            for t in bare.tables:
                t.primary_key, t.unique_keys = (), []
        started = time.monotonic()
        _, ev = _propose(world, cfg, snap=bare)
        state: dict[tuple, str] = {}
        for e in ev.edges:
            if len(e.from_cols) != 1:
                continue
            key = (e.from_table.lower(), e.from_cols[0].lower(), e.to_table.lower(), e.to_cols[0].lower())
            state[key] = "used" if e.accepted and not e.dropped else ("left_out" if e.dropped else "proposed")
        found = Counter(state.get(k, "absent") for k in truth)
        out["modes"][mode] = {
            "right_used": found["used"], "right_proposed": found["proposed"], "right_left_out": found["left_out"],
            "absent": found["absent"],
            "used_not_declared": sorted("%s.%s>%s.%s" % k for k, s in state.items() if s == "used" and k not in truth),
            "proposed_not_declared": sum(1 for k, s in state.items() if s == "proposed" and k not in truth),
            "missed": {"%s.%s>%s.%s" % k: state.get(k, "absent") for k in sorted(truth) if state.get(k) != "used"},
            "counter": ev.candidate_counts if hasattr(ev, "candidate_counts") else {},
            "checked": ev.candidates_checked, "seconds": round(time.monotonic() - started),
        }
    return out


def main() -> None:
    target, result = Path(sys.argv[1]), {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for name in sys.argv[2:]:
            path = Path(name).resolve()
            try:
                result[path.stem] = one(path, Path(tmp))
            except Exception as exc:  # one database must not stop the count of the others
                result[path.stem] = {"error": f"{type(exc).__name__}: {exc}"[:400]}
            target.write_text(json.dumps(result, indent=1), encoding="utf-8")
            print(path.stem, json.dumps({k: v for k, v in result[path.stem].items() if k != "modes"}), flush=True)
            for mode, m in result[path.stem].get("modes", {}).items():
                print(" ", mode, {k: (len(v) if k == "used_not_declared" else v) for k, v in m.items() if k not in ("missed", "counter")}, flush=True)


if __name__ == "__main__":
    main()
