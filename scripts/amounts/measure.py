"""Amount evidence on one public practice database: what the Build finds, and what the measuring costs.

    python scripts/amounts/measure.py <database>

Writes amounts-output/<database>.json (table and column names of a public database only, never a value)."""
from __future__ import annotations

import dataclasses
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "catalog"))

import prove  # noqa: E402 - the pinned downloads
import world as w  # noqa: E402
from autorag.engine import amount_evidence as ae  # noqa: E402


def main(name: str) -> int:
    db = prove.database(name)
    seconds: list[float] = []
    plain = ae.measured_file

    def timed(*args, **kwargs):
        started = time.monotonic()
        try:
            return plain(*args, **kwargs)
        finally:
            seconds.append(time.monotonic() - started)

    ae.measured_file = timed
    started = time.monotonic()
    world, _auth = w.start(db)
    total = time.monotonic() - started
    build = world.model()
    found = ae.stored(world.store, world.store.active_generation(), w.trm.SRC)
    report = {"database": name, "build_seconds": round(total, 1), "measure_seconds": [round(s, 2) for s in seconds],
              "measured_file_present": (world.store.gen_dir(world.store.active_generation()) / ae.FILE).is_file(),
              "found": [dataclasses.asdict(i) for i in found],
              "proposals": [p.reason for p in build.proposals if "as the amount?" in p.reason]}
    out = w.ROOT / "amounts-output"
    out.mkdir(exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    world.close()
    return 0 if report["measured_file_present"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
