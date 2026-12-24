"""Profile of the link search (TEST CODE ONLY, no product change): where do propose_joins and scan spend their time?

Runs in a subprocess (one per pass) so the code under test can be the repository code (original) or a temporary copy with the
corrected snapshot overlaid. Instruments by wrapping at runtime; nothing in autorag/engine is edited.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

SAMPLE = 0.05


def _emit(s: str) -> None:
    print(s.encode("ascii", "replace").decode(), flush=True)


class _Prof:
    def __init__(self) -> None:
        self.kinds: dict[str, str] = {}
        self.sql: dict[str, list[float]] = {k: [0, 0.0] for k in ("profile", "distinct", "orphan", "other")}
        self.timers: dict[str, list[float]] = collections.defaultdict(lambda: [0, 0.0])
        self.cum: collections.Counter = collections.Counter()
        self.selfc: collections.Counter = collections.Counter()
        self.samples = 0
        self.counters: dict[str, Any] = {}
        self.stop = False
        self.phase = "start"
        self.t0 = time.perf_counter()


P = _Prof()


def _wrap_timer(obj: Any, name: str, label: str) -> None:
    fn = getattr(obj, name, None)
    if fn is None:
        return

    def w(*a: Any, **k: Any) -> Any:
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            r = P.timers[label]
            r[0] += 1
            r[1] += time.perf_counter() - t

    setattr(obj, name, w)


def _sampler(main_id: int) -> None:
    while not P.stop:
        time.sleep(SAMPLE)
        fr = sys._current_frames().get(main_id)
        if fr is None:
            continue
        P.samples += 1
        seen: set[str] = set()
        top = True
        while fr is not None:
            fn = fr.f_code.co_filename.replace("\\", "/")
            if "/autorag/engine/" in fn or "/sqlalchemy/" in fn or "/sqlglot/" in fn or "sqlite" in fn or "/pydantic/" in fn:
                key = f"{fn.rsplit('/', 1)[-1]}:{fr.f_code.co_name}"
                if top:
                    P.selfc[key] += 1
                if key not in seen:
                    seen.add(key)
                    P.cum[key] += 1
            elif top:
                P.selfc[f"other:{fr.f_code.co_name}"] += 1
            top = False
            fr = fr.f_back


def _instrument(je: Any) -> None:
    for fname, kind in (("profile_sql", "profile"), ("orphan_batch_sql", "orphan"), ("distinct_values_sql", "distinct")):
        orig = getattr(je, fname)

        def mk(orig: Any = orig, kind: str = kind) -> Any:
            def w(*a: Any, **k: Any) -> str:
                s = orig(*a, **k)
                P.kinds[s] = kind
                return s
            return w

        setattr(je, fname, mk())
    orun = je._Joiner.run

    def run(self: Any, sql: str) -> Any:
        t = time.perf_counter()
        try:
            return orun(self, sql)
        finally:
            r = P.sql[P.kinds.get(sql, "other")]
            r[0] += 1
            r[1] += time.perf_counter() - t

    je._Joiner.run = run
    for name in ("build_candidates", "profile_tables", "mark_views", "competing", "distinct_values", "population", "check",
                 "measure_chunk", "finish_edges", "structural_fks", "declared_fks"):
        _wrap_timer(je._Joiner, name, name)
    _wrap_timer(je, "hypergeometric_right_tail", "hypergeometric_right_tail")
    bc = je._Joiner.build_candidates

    def build(self: Any, fks: Any) -> Any:
        out = bc(self, fks)
        P.counters["pairs_built"] = len(out)
        return out

    je._Joiner.build_candidates = build


def _dump(finished: bool, extra: dict[str, Any]) -> None:
    el = time.perf_counter() - P.t0
    out = {
        "finished": finished, "elapsed_s": round(el, 1), "phase": P.phase, "samples": P.samples,
        "sql": {k: {"n": int(v[0]), "sec": round(v[1], 2)} for k, v in P.sql.items()},
        "timers_inclusive": {k: {"n": int(v[0]), "sec": round(v[1], 2)} for k, v in sorted(P.timers.items())},
        "python_cum_top15": [[k, round(v * SAMPLE, 1)] for k, v in P.cum.most_common(15)],
        "python_self_top15": [[k, round(v * SAMPLE, 1)] for k, v in P.selfc.most_common(15)],
        "counters": P.counters, **extra,
    }
    _emit("ANYPROF " + json.dumps(out, default=str))


def main(root: str, db: str, variant: str, which: str, budget: float) -> None:
    sys.path.insert(0, root)
    import psutil

    from autorag.engine import discovery
    from autorag.engine import join_evidence as je
    from autorag.testsupport import anydata as a

    hashes = {f: hashlib.sha256(Path(m.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16] for f, m in (("join_evidence.py", je), ("discovery.py", discovery))}
    info: dict[str, Any] = {"db": db, "variant": variant, "pass": which, "code_hashes": hashes, "budget_s": budget}
    work = Path(tempfile.mkdtemp(prefix="anyprof_"))
    orig, h = a.obtain(db, work, _emit)
    schema = a.read_schema(orig)
    tmap, cmap = a.make_maps(schema, db)
    info.update(tables=len(schema), columns=sum(len(d["cols"]) for d in schema.values()), rows=sum(d["rows"] for d in schema.values()))
    copy = work / "copy.sqlite"
    a.build_copy(orig, copy, schema, tmap, cmap, which == "pass2")
    cfg = a.SVC.load()
    _instrument(je)
    P.t0 = time.perf_counter()

    def watchdog() -> None:
        time.sleep(budget)
        P.stop = True
        mi = psutil.Process().memory_info()
        _dump(False, {**info, "peak_mb": round(float(getattr(mi, "peak_wset", mi.rss)) / (1 << 20), 1), "note": "NOT FINISHED: stopped by the test budget"})
        os._exit(3)

    def progress() -> None:
        while not P.stop:
            time.sleep(30)
            _emit(f"ANYPROGRESS {db} {variant} {which} t={time.perf_counter() - P.t0:.0f}s phase={P.phase} "
                  f"sql={ {k: (int(v[0]), round(v[1], 1)) for k, v in P.sql.items()} } pairs_built={P.counters.get('pairs_built')}")

    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=progress, daemon=True).start()
    threading.Thread(target=_sampler, args=(threading.get_ident(),), daemon=True).start()
    P.phase = "scan"
    scan_s = join_s = 0.0
    try:
        t = time.perf_counter()
        snap = discovery.scan(a.connector(copy, [], cfg), data_connector_factory=lambda al: a.connector(copy, al, cfg), config_service=a.SVC, config=cfg)
        scan_s = time.perf_counter() - t
        P.phase = "propose_joins"
        t = time.perf_counter()
        ev = je.propose_joins(snap, data_connector_factory=lambda al: a.connector(copy, al, cfg), config_service=a.SVC, config=cfg)
        join_s = time.perf_counter() - t
    except BaseException:  # noqa: BLE001 - reported in full
        import traceback
        P.stop = True
        for line in traceback.format_exc().splitlines():
            _emit(f"ANYPROFERR {db} {variant} {which}: {line}")
        _dump(False, {**info, "note": f"CRASH in phase {P.phase}"})
        os._exit(4)
    P.phase = "done"
    P.stop = True
    tinv, cinv = a._inv(tmap, cmap)
    edges = []
    for e in ev.edges:
        d = a.demap_edge(e, tinv, cinv)
        edges.append([f"{d[0]}.{','.join(d[1])}->{d[2]}.{','.join(d[3])}", a.edge_status(e)])
    mi = psutil.Process().memory_info()
    _dump(True, {**info, "scan_s": round(scan_s, 2), "propose_joins_s": round(join_s, 2), "peak_mb": round(float(getattr(mi, "peak_wset", mi.rss)) / (1 << 20), 1),
                 "candidates_total": ev.candidates_total, "candidates_checked": ev.candidates_checked, "queries_used": ev.queries_used,
                 "scan_queries": snap.queries_used, "edge_status": dict(collections.Counter(s for _, s in edges)),
                 "blind_spots": dict(collections.Counter(b.reason_id for b in ev.blind_spots)),
                 "snapshot_blind_spots": dict(collections.Counter(b.reason_id for b in snap.blind_spots))})
    _emit("ANYEDGES " + json.dumps({"db": db, "variant": variant, "pass": which, "edges": sorted(edges)}))
    os._exit(0)
