"""Any-data test support (TEST CODE ONLY, no product change).

Question: does the automatic builder (discovery.scan -> propose_joins -> import_knowledge) work on a database it has never seen?
Per database: download (fixed address, SHA-256), machine key from the declared keys of the original, a renamed copy WITHOUT
declarations (pass 1) and a renamed copy WITH declarations (pass 2), run the builder on each copy, measure.
The key folder (autorag/tests/anydata_key) is read only here, never by the builder.
"""

from __future__ import annotations

import collections
import hashlib
import importlib
import io
import json
import math
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

import psutil
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from autorag.engine import discovery
from autorag.engine import join_evidence as je
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_import import import_knowledge
from autorag.engine.sql_connector import ReadOnlySqlConnector

SEED = 20261223
SVC = ConfigService()
BIRD_URL = "https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip"
BIRD_INNER = "dev_20240627/dev_databases.zip"
# sha256 values: None = pin run (the hash is printed as PIN lines, never asserted); a hex string = asserted.
SOURCES: dict[str, dict[str, Any]] = {
    "chinook": {
        "field": "music store", "kind": "file",
        "url": "https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite",
        "sha256": None, "licence": "MIT", "licence_url": "https://github.com/lerocha/chinook-database/blob/master/LICENSE.md",
    },
    "northwind": {
        "field": "wholesale trade", "kind": "file",
        "url": "https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/4f56e7f5906dfd23b25244c5bfe8fb5da6402efd/dist/northwind.db",
        "sha256": None, "licence": "MIT", "licence_url": "https://github.com/jpwhite3/northwind-SQLite3/blob/main/LICENSE",
    },
    "sakila": {
        "field": "film rental", "kind": "file",
        "url": "https://raw.githubusercontent.com/bradleygrant/sakila-sqlite3/9394b42d13888c3d3d3d56cd7e9c84fadafb71c7/sakila_master.db",
        "sha256": None, "licence": "BSD-3-Clause", "licence_url": "https://github.com/bradleygrant/sakila-sqlite3/blob/main/LICENSE",
    },
}
for _name, _field in (
    ("california_schools", "education"), ("european_football_2", "sport"), ("debit_card_specializing", "retail finance"),
    ("toxicology", "chemistry"), ("superhero", "entertainment"),
):
    SOURCES[_name] = {
        "field": _field, "kind": "bird", "url": BIRD_URL, "sha256": None, "zip_sha256": None,
        "licence": "CC BY-SA 4.0 (BIRD benchmark, as stated by the project)", "licence_url": "https://bird-bench.github.io/",
    }
# Candidates for the later unseen check (any5): only listed and measured for size/declarations, NEVER run through the builder here.
CANDIDATES = {
    "financial": "banking", "codebase_community": "question-and-answer site", "student_club": "club management",
    "formula_1": "motor racing",
}
for _name, _field in CANDIDATES.items():
    SOURCES[_name] = {
        "field": _field, "kind": "bird", "url": BIRD_URL, "sha256": None, "zip_sha256": None,
        "licence": "CC BY-SA 4.0 (BIRD benchmark, as stated by the project)", "licence_url": "https://bird-bench.github.io/",
    }
# Pinned hashes (filled after the pin run): name -> (download or zip sha256, database file sha256)
PINNED: dict[str, tuple[str | None, str | None]] = {
    **{n: ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", None) for n in CANDIDATES},
    "financial": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "d15d89cdb068a202b6f2b99342af44dffc1d52545b39ceaf62efdc0ba570101e"),
    "codebase_community": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "92101be6d2a9f6adceea59d38f6d1c556087f9eea1432432a21268cb1348036d"),
    "student_club": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "eb89bcfe97eefa386a27904ec5aa15159811a7eac894ec659a36e48fa9f76b77"),
    "california_schools": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "986817d793479801ed55133e55aa27e335422c0cd3866b54a3d6317b7c5f09c1"),
    "chinook": ("bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a", "bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a"),
    "debit_card_specializing": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "b3d149ad05746dbbe5116e229e17e18f09c39db43cf117d9ef3441753608b691"),
    "european_football_2": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "e4d361dbeec6591a4b315877c0c481da05c8ff5a3d389b34d6e17b6f15bee4e0"),
    "northwind": ("2f4f5c68dfcd33ba27373eae48c7a4869800c68095ee0f9f0da494f83382a877", "2f4f5c68dfcd33ba27373eae48c7a4869800c68095ee0f9f0da494f83382a877"),
    "sakila": ("88c91a4a1a6b61f9d3f35904c0a173c887b25e73f20c3c2fdb073818c06f4268", "88c91a4a1a6b61f9d3f35904c0a173c887b25e73f20c3c2fdb073818c06f4268"),
    "superhero": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "75e94a2c3236ee3bb2c01fb97a1c4b4c1c269bcefd4eab1d04be323d2d0825b1"),
    "toxicology": ("cdd6d19faeb45a23970b98d3ef6c40a87987c95459c2cf12076897a60cf5a630", "f5fa7f21af1ad878ff8fef1b0582b8cb2d7ed63dbac65ff16d2ba05667650c5b"),
}

_KEYWORDS = {"select", "from", "where", "group", "order", "table", "index", "key", "by", "as", "on", "in", "is", "or", "to", "no", "if",
             "and", "not", "null", "case", "when", "then", "end", "all", "any", "set", "add", "row", "rows", "join", "left", "like", "limit"}


# --------------------------------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------------------------------
def _download(url: str, dest: Path, attempts: int = 4) -> str:
    last: Exception | None = None
    for n in range(attempts):
        try:
            h = hashlib.sha256()
            req = urllib.request.Request(url, headers={"User-Agent": "autorag-anydata-test"})
            with urllib.request.urlopen(req, timeout=180) as resp, open(dest, "wb") as out:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    out.write(chunk)
            return h.hexdigest()
        except Exception as exc:  # noqa: BLE001 - retried, then re-raised
            last = exc
            time.sleep(5 * (n + 1))
    raise RuntimeError(f"download failed: {url}: {last!r}")


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def obtain(name: str, workdir: Path, emit: Callable[[str], None]) -> tuple[Path, dict[str, str]]:
    spec = SOURCES[name]
    pinned = PINNED.get(name, (None, None))
    hashes: dict[str, str] = {}
    t0 = time.perf_counter()
    if spec["kind"] == "file":
        dest = workdir / f"{name}.orig.sqlite"
        hashes["download_sha256"] = _download(spec["url"], dest)
        hashes["db_sha256"] = hashes["download_sha256"]
    else:
        zdest = workdir / "dev.zip"
        hashes["download_sha256"] = _download(spec["url"], zdest)
        with zipfile.ZipFile(zdest) as z:
            inner = workdir / "dev_databases.zip"
            with z.open(BIRD_INNER) as src, open(inner, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
        zdest.unlink()
        with zipfile.ZipFile(inner) as z:
            cands = [i for i in z.namelist() if i.endswith(f"/{name}/{name}.sqlite") or i == f"{name}/{name}.sqlite"]
            if len(cands) != 1:
                raise RuntimeError(f"database member not found for {name}: {cands}")
            dest = workdir / f"{name}.orig.sqlite"
            with z.open(cands[0]) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
        inner.unlink()
        hashes["db_sha256"] = _sha_file(dest)
    emit(f"PIN {name} download_sha256={hashes['download_sha256']} db_sha256={hashes['db_sha256']} bytes={dest.stat().st_size} "
         f"url={spec['url']} seconds={time.perf_counter() - t0:.1f}")
    if pinned[0] is not None and hashes["download_sha256"] != pinned[0]:
        raise AssertionError(f"{name}: download SHA-256 differs from the pinned value")
    if pinned[1] is not None and hashes["db_sha256"] != pinned[1]:
        raise AssertionError(f"{name}: database SHA-256 differs from the pinned value")
    hashes["pinned"] = "yes" if pinned[1] is not None else "NO (pin run)"
    return dest, hashes


# --------------------------------------------------------------------------------------------------
# Schema, key, rename, copies
# --------------------------------------------------------------------------------------------------
def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_schema(path: Path) -> dict[str, dict[str, Any]]:
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out: dict[str, dict[str, Any]] = {}
        for t in names:
            info = list(con.execute(f"PRAGMA table_info({_q(t)})"))
            cols = [(r[1], r[2] or "") for r in info]
            pk = [r[1] for r in sorted((r for r in info if r[5] > 0), key=lambda r: r[5])]
            fks: dict[int, list[tuple[str, str | None, str]]] = {}
            for r in con.execute(f"PRAGMA foreign_key_list({_q(t)})"):
                fks.setdefault(r[0], []).append((r[3], r[4], r[2]))
            rows = con.execute(f"SELECT COUNT(*) FROM {_q(t)}").fetchone()[0]
            out[t] = {"cols": cols, "pk": pk, "fks": fks, "rows": rows, "src": t, "where": None}
        low_t = {n.lower(): n for n in out}
        for t, d in out.items():  # resolve FK targets without a column list to the parent's primary key
            fl = []
            for items in d["fks"].values():
                parent = low_t.get(items[0][2].lower(), items[0][2])  # SQLite names are case-insensitive: use the real table name
                low_c = {c.lower(): c for c, _ in out.get(parent, {}).get("cols", [])}
                items = [(i[0], low_c.get(i[1].lower(), i[1]) if i[1] is not None else None, parent) for i in items]
                if any(i[1] is None for i in items):
                    ppk = out.get(parent, {}).get("pk", [])
                    items = [(i[0], ppk[k] if k < len(ppk) else None, i[2]) for k, i in enumerate(items)]
                fl.append(([i[0] for i in items], parent, [i[1] for i in items]))
            d["fk_list"] = fl
        return out
    finally:
        con.close()


def _elem(a_t: str, a_c: str, b_t: str, b_c: str) -> tuple[str, str, str, str]:
    x, y = (a_t, a_c, b_t, b_c), (b_t, b_c, a_t, a_c)
    return min(x, y)


def canon(f_t: str, f_cols: Any, t_t: str, t_cols: Any) -> frozenset[tuple[str, str, str, str]]:
    return frozenset(_elem(f_t, fc, t_t, tc) for fc, tc in zip(f_cols, t_cols))


def declared_links(schema: dict[str, dict[str, Any]]) -> dict[frozenset, tuple[str, tuple, str, tuple]]:
    out: dict[frozenset, tuple[str, tuple, str, tuple]] = {}
    for t, d in schema.items():
        for fc, parent, pc in d["fk_list"]:
            if any(c is None for c in pc):
                continue
            out[canon(t, fc, parent, pc)] = (t, tuple(fc), parent, tuple(pc))
    return out


def _abbr(name: str, rng: random.Random, style_a: bool) -> str:
    if style_a:
        s = re.sub(r"[^a-z0-9]", "", name.lower())
        s = (s[:1] + re.sub(r"[aeiou]", "", s[1:]))[:5]
    else:
        s = rng.choice("kqzxwvjy") + "".join(rng.choice("0123456789abcdefghijklmnopqrstuvwxyz") for _ in range(3))
    if not s or not s[0].isalpha():
        s = "n" + s
    while len(s) < 3:
        s += "x"
    return s


def make_maps(schema: dict[str, dict[str, Any]], db: str) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    rng = random.Random(f"{SEED}:{db}")
    tmap: dict[str, str] = {}
    used: set[str] = set()
    for t in sorted(schema):
        base = _abbr(t, rng, rng.random() < 0.5)
        n, cand = 1, base
        while cand in used or cand in _KEYWORDS:
            n += 1
            cand = f"{base}{n}"
        used.add(cand)
        tmap[t] = cand
    cmap: dict[str, dict[str, str]] = {}
    for t in sorted(schema):
        m: dict[str, str] = {}
        u: set[str] = set()
        for c, _ty in schema[t]["cols"]:
            base = _abbr(c, rng, rng.random() < 0.5)
            n, cand = 1, base
            while cand in u or cand in _KEYWORDS:
                n += 1
                cand = f"{base}{n}"
            u.add(cand)
            m[c] = cand
        cmap[t] = m
    return tmap, cmap


def build_copy(orig: Path, dest: Path, schema: dict[str, dict[str, Any]], tmap: dict[str, str], cmap: dict[str, dict[str, str]],
               keep_decl: bool, only: list[str] | None = None) -> None:
    if dest.exists():
        dest.unlink()
    con = sqlite3.connect(dest.resolve().as_uri() + "?mode=rwc", uri=True)
    try:
        con.execute("ATTACH DATABASE ? AS o", (orig.resolve().as_uri() + "?mode=ro",))
        for t, d in schema.items():
            if only is not None and t not in only:
                continue
            defs = [f"{_q(cmap[t][c])} {ty}" for c, ty in d["cols"]]
            if keep_decl:  # True = primary and foreign keys, "pk" = primary keys only
                if d["pk"]:
                    defs.append("PRIMARY KEY (" + ", ".join(_q(cmap[t][c]) for c in d["pk"]) + ")")
                for fc, parent, pc in (d["fk_list"] if keep_decl is True else []):
                    if parent in tmap and all(c is not None for c in pc):
                        defs.append("FOREIGN KEY (" + ", ".join(_q(cmap[t][c]) for c in fc) + f") REFERENCES {_q(tmap[parent])} ("
                                    + ", ".join(_q(cmap[parent][c]) for c in pc) + ")")
            con.execute(f"CREATE TABLE {_q(tmap[t])} ({', '.join(defs)})")
            new_cols = ", ".join(_q(cmap[t][c]) for c, _ in d["cols"])
            old_cols = ", ".join(_q(c) for c, _ in d["cols"])
            where = f" WHERE {d['where']}" if d.get("where") else ""
            con.execute(f"INSERT INTO {_q(tmap[t])} ({new_cols}) SELECT {old_cols} FROM o.{_q(d['src'])}{where}")
        con.commit()
        con.execute("DETACH DATABASE o")
    finally:
        con.close()


# --------------------------------------------------------------------------------------------------
# Builder run
# --------------------------------------------------------------------------------------------------
def connector(path: Path, allowed: Any, cfg: EngineConfig) -> ReadOnlySqlConnector:
    uri = path.resolve().as_uri() + "?mode=ro"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _ro(dbapi_conn: Any, record: Any) -> None:
        record.info["sqlite_uri_mode_ro"] = True
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        cur.close()

    return ReadOnlySqlConnector(
        engine=engine, dialect="sqlite", allowed_tables=list(allowed), config=cfg,
        egress_guard=EgressGuard.from_config(cfg, config_service=SVC), config_service=SVC, audit_store=None,
    )


def _peak_mb() -> float:
    mi = psutil.Process().memory_info()
    return round(float(getattr(mi, "peak_wset", mi.rss)) / (1 << 20), 1)


_DEADLINE = [0.0]  # monotonic time by which the whole job must be finished (the CI job limit is 15 minutes)


def _timed(fn: Callable[[], Any], cap: float) -> tuple[str, Any]:
    left = _DEADLINE[0] - time.monotonic() - 20
    budget = min(cap, left)
    if budget < 5:
        return "skipped", "NOT RUN: the 15-minute job limit of the CI was used up"
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["v"] = fn()
        except BaseException:  # noqa: BLE001 - recorded in full
            box["e"] = traceback.format_exc()

    th = threading.Thread(target=target, daemon=True)
    th.start()
    th.join(budget)
    if th.is_alive():
        return "timeout", f"TIMEOUT: the builder had not finished after {budget:.0f} s (stopped by the test, not by the builder)"
    if "e" in box:
        return "error", box["e"]
    return "ok", box["v"]


def run_builder(path: Path, emit: Callable[[str], None], label: str, caps: tuple[float, float, float] = (90.0, 330.0, 120.0)) -> dict[str, Any]:
    cfg = SVC.load()
    out: dict[str, Any] = {"errors": [], "snap": None, "ev": None, "res": None, "sec": {}, "status": {}}
    t0 = time.perf_counter()

    def phase(name: str, cap: float, fn: Callable[[], Any]) -> Any:
        t = time.perf_counter()
        st, val = _timed(fn, cap)
        out["sec"][name] = round(time.perf_counter() - t, 2)
        out["status"][name] = st
        if st != "ok":
            out["errors"].append((name, f"{st}: {val}"))
            return None
        return val

    out["snap"] = phase("scan", caps[0], lambda: discovery.scan(
        connector(path, [], cfg), data_connector_factory=lambda allowed: connector(path, allowed, cfg), config_service=SVC, config=cfg))
    if out["snap"] is not None:
        out["ev"] = phase("propose_joins", caps[1], lambda: je.propose_joins(
            out["snap"], data_connector_factory=lambda allowed: connector(path, allowed, cfg), config_service=SVC, config=cfg))
        out["res"] = phase("import_knowledge", caps[2], lambda: import_knowledge(
            config=cfg, config_service=SVC, snapshot=out["snap"], relationships=out["ev"]))
        if out["res"] is None and out["ev"] is not None and out["status"].get("import_knowledge") == "timeout":
            live = je.JoinEvidence(edges=[e for e in out["ev"].edges if edge_status(e) == "live"])
            out["res"] = phase("import_live_only_fallback", 60.0, lambda: import_knowledge(
                config=cfg, config_service=SVC, snapshot=out["snap"], relationships=live))
            out["import_partial"] = True
    out["sec"]["total"] = round(time.perf_counter() - t0, 2)
    out["peak_mb"] = _peak_mb()
    for phase_name, tb in out["errors"]:
        for line in tb.splitlines():
            emit(f"ANYERR {label} {phase_name}: {line}")
    return out


# --------------------------------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------------------------------
def edge_status(e: je.JoinEdge) -> str:
    if e.trust_level == je.REJECTED:
        return "rejected"
    return "live" if e.accepted else "doubt"


def _inv(tmap: dict[str, str], cmap: dict[str, dict[str, str]]) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    return {v: k for k, v in tmap.items()}, {tmap[t]: {v: k for k, v in m.items()} for t, m in cmap.items()}


def demap_edge(e: je.JoinEdge, tinv: dict[str, str], cinv: dict[str, dict[str, str]]) -> tuple[str, tuple, str, tuple]:
    ft, tt = tinv.get(e.from_table, e.from_table), tinv.get(e.to_table, e.to_table)
    fc = tuple(cinv.get(e.from_table, {}).get(c, c) for c in e.from_cols)
    tc = tuple(cinv.get(e.to_table, {}).get(c, c) for c in e.to_cols)
    return ft, fc, tt, tc


_RANK = {"live": 3, "doubt": 2, "rejected": 1}


def score_links(edges: list[je.JoinEdge], tmap: dict, cmap: dict, key: set[frozenset], expanded: set[frozenset]) -> dict[str, Any]:
    tinv, cinv = _inv(tmap, cmap)
    best: dict[frozenset, str] = {}
    detail: dict[frozenset, tuple[je.JoinEdge, tuple]] = {}
    for e in edges:
        d = demap_edge(e, tinv, cinv)
        c = canon(*d)
        st = edge_status(e)
        if _RANK[st] > _RANK.get(best.get(c, ""), 0):
            best[c] = st
            detail[c] = (e, d)

    def block(ref: set[frozenset]) -> dict[str, Any]:
        n = len(ref)
        live = sum(1 for c in ref if best.get(c) == "live")
        doubt = sum(1 for c in ref if best.get(c) == "doubt")
        rej = sum(1 for c in ref if best.get(c) == "rejected")
        miss = n - live - doubt
        extra_live = sum(1 for c, s in best.items() if c not in ref and s == "live")
        extra_doubt = sum(1 for c, s in best.items() if c not in ref and s == "doubt")

        def f1(tp: int, fp: int) -> dict[str, float | None]:
            p = tp / (tp + fp) if tp + fp else None
            r = tp / n if n else None
            f = (2 * p * r / (p + r)) if p and r else (0.0 if n and tp + fp else None)
            return {"precision": None if p is None else round(p, 3), "recall": None if r is None else round(r, 3), "f1": None if f is None else round(f, 3)}

        return {"n": n, "right_live": live, "right_doubt": doubt, "found_but_rejected": rej, "missed": miss,
                "extra_live": extra_live, "extra_doubt": extra_doubt,
                "live_only": f1(live, extra_live), "live_and_doubt": f1(live + doubt, extra_live + extra_doubt)}

    extras = []
    for c, s in best.items():
        if s in ("live", "doubt") and c not in expanded:
            e, d = detail[c]
            extras.append({"status": s, "label": e.trust_level, "from": f"{d[0]}.{','.join(d[1])}", "to": f"{d[2]}.{','.join(d[3])}",
                           "cardinality": e.cardinality, "sources": list(e.sources), "flags": list(e.corroboration_flags),
                           "inclusion": e.inclusion, "orphans": e.orphan_rows, "checked": e.checked_rows, "key_domain": e.key_domain,
                           "child_distinct": e.child_distinct, "overlap": e.overlap, "chance_p": e.chance_p,
                           "evidence": [f"{x.kind}:{x.ok}:{x.value}:{x.count}/{x.total}" for x in e.evidence]})
    true_undeclared_found = sum(1 for c, s in best.items() if c in expanded and c not in key and s in ("live", "doubt"))
    return {"declared_key": block(key), "expanded_key": block(expanded), "extras_not_in_key": extras,
            "true_undeclared_found": true_undeclared_found, "n_edges": len(edges),
            "edge_status": dict(collections.Counter(edge_status(e) for e in edges))}


def score_keys(snap: discovery.Snapshot, schema: dict, tmap: dict, cmap: dict) -> dict[str, int]:
    tinv, cinv = _inv(tmap, cmap)
    right = wrong = missed = spurious = 0
    for t in snap.tables:
        orig_t = tinv.get(t.name)
        if orig_t is None:
            continue
        got = tuple(cinv[t.name].get(c, c) for c in t.primary_key)
        want = tuple(schema[orig_t]["pk"])
        if got and got == want:
            right += 1
        elif got and not want:
            spurious += 1
        elif got:
            wrong += 1
        elif want:
            missed += 1
    return {"pk_right": right, "pk_wrong": wrong, "pk_missed": missed, "pk_spurious": spurious,
            "tables_with_declared_pk": sum(1 for d in schema.values() if d["pk"]), "unique_keys_found": sum(len(t.unique_keys) for t in snap.tables)}


# --------------------------------------------------------------------------------------------------
# Questions
# --------------------------------------------------------------------------------------------------
_TOKEN = re.compile(r"<([^<>.]+)\.([^<>]+)>")


def _sub(text: str, tmap: dict, cmap: dict) -> str:
    return _TOKEN.sub(lambda m: f"{_q(tmap[m.group(1)])}.{_q(cmap[m.group(1)][m.group(2)])}", text)


def _compose(qd: dict, elig: list[je.JoinEdge], tmap: dict, cmap: dict, schema_new: dict[str, Any]) -> str | None:
    tinv_local = {v: k for k, v in tmap.items()}
    hints = {canon(a, [b], c, [d]) for a, b, c, d in qd["links"]}
    cinv = {tmap[t]: {v: k for k, v in m.items()} for t, m in cmap.items()}
    adj: dict[str, list[tuple[str, je.JoinEdge, bool]]] = collections.defaultdict(list)
    for e in sorted(elig, key=lambda x: x.rel_id):
        adj[e.from_table].append((e.to_table, e, True))
        adj[e.to_table].append((e.from_table, e, False))

    def pref(e: je.JoinEdge) -> int:
        d = demap_edge(e, tinv_local, cinv)
        return 0 if canon(*d) in hints else 1

    included = [tmap[qd["base"]]]
    joins: list[str] = []
    for target_o in qd["tables"]:
        target = tmap[target_o]
        if target in included:
            continue
        prev: dict[str, tuple[str, je.JoinEdge, bool] | None] = {t: None for t in included}
        queue = list(included)
        found = False
        while queue and not found:
            nxt: list[str] = []
            for u in queue:
                for v, e, fwd in sorted(adj.get(u, []), key=lambda x: (x[0], pref(x[1]), x[1].rel_id)):
                    if v in prev:
                        continue
                    prev[v] = (u, e, fwd)
                    if v == target:
                        found = True
                        break
                    nxt.append(v)
                if found:
                    break
            queue = nxt
        if not found:
            return None
        path = []
        cur = target
        while prev[cur] is not None:
            u, e, fwd = prev[cur]  # type: ignore[misc]
            path.append((u, cur, e, fwd))
            cur = u
        for u, v, e, fwd in reversed(path):
            ucols, vcols = (e.from_cols, e.to_cols) if fwd else (e.to_cols, e.from_cols)
            on = " AND ".join(f"{_q(u)}.{_q(a)} = {_q(v)}.{_q(b)}" for a, b in zip(ucols, vcols))
            joins.append(f"JOIN {_q(v)} ON {on}")
            included.append(v)
    sql = f"SELECT {_sub(qd['select'], tmap, cmap)} FROM {_q(tmap[qd['base']])} " + " ".join(joins)
    if qd.get("where"):
        sql += f" WHERE {_sub(qd['where'], tmap, cmap)}"
    if qd.get("group"):
        sql += f" GROUP BY {_sub(qd['group'], tmap, cmap)}"
    return sql


def _rows_equal(a: list[tuple], b: list[tuple]) -> bool:
    def norm(rows: list[tuple]) -> list[tuple]:
        return sorted(rows, key=lambda r: tuple("" if v is None else str(v) if not isinstance(v, (int, float)) else f"{float(v):.6f}" for v in r))

    a, b = norm(a), norm(b)
    if len(a) != len(b):
        return False
    for ra, rb in zip(a, b):
        if len(ra) != len(rb):
            return False
        for x, y in zip(ra, rb):
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                if not math.isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-6):
                    return False
            elif x != y:
                return False
    return True


def _run_limited(con: sqlite3.Connection, sql: str, seconds: float = 60.0) -> list[tuple]:
    deadline = time.perf_counter() + seconds
    con.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 200000)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.set_progress_handler(None, 0)


def eval_questions(qs: list[dict], orig: Path, copy: Path, tmap: dict, cmap: dict, edges: list[je.JoinEdge], snap: discovery.Snapshot | None) -> dict[str, Any]:
    ocon = sqlite3.connect(orig.resolve().as_uri() + "?mode=ro", uri=True)
    ccon = sqlite3.connect(copy.resolve().as_uri() + "?mode=ro", uri=True)
    tinv, cinv = _inv(tmap, cmap)
    present = {(t.name, c.name) for t in (snap.tables if snap else []) for c in t.columns}
    per: list[dict[str, Any]] = []
    try:
        for qd in qs:
            row: dict[str, Any] = {"id": qd["id"]}
            try:
                ref = ocon.execute(qd["ref"]).fetchall()
            except Exception as exc:  # noqa: BLE001
                row["ref_error"] = repr(exc)
                per.append(row)
                continue
            cols_ok = all((tmap[t], cmap[t][c]) in present for t, c in qd["meas"])
            tables_ok = all(tmap[t] in {x for x, _ in present} for t in (qd["base"], *qd["tables"]))
            row["tables_present"], row["measures_present"] = tables_ok, cols_ok
            for mode, ok_status in (("live", ("live",)), ("live_and_doubt", ("live", "doubt"))):
                elig = [e for e in edges if edge_status(e) in ok_status]
                have = {canon(*demap_edge(e, tinv, cinv)) for e in elig}
                need = {canon(a, [b], c, [d]) for a, b, c, d in qd["links"]}
                complete = tables_ok and cols_ok and need <= have
                res: dict[str, Any] = {"complete": complete, "need_total": len(need), "need_have": len(need & have)}
                try:
                    sql = _compose(qd, elig, tmap, cmap, {})
                except Exception as exc:  # noqa: BLE001
                    sql, res["compose_error"] = None, repr(exc)
                res["path"] = sql is not None
                if sql is not None:
                    try:
                        got = _run_limited(ccon, sql)
                        res["equal"] = _rows_equal(ref, got)
                        res["rows_ref"], res["rows_got"] = len(ref), len(got)
                    except Exception as exc:  # noqa: BLE001
                        res["equal"], res["run_error"] = False, repr(exc)[:200]
                else:
                    res["equal"] = None
                row[mode] = res
            per.append(row)
    finally:
        ocon.close()
        ccon.close()
    summ: dict[str, Any] = {"n": len(qs), "ref_errors": sum(1 for r in per if "ref_error" in r)}
    for mode in ("live", "live_and_doubt"):
        summ[mode] = {
            "complete": sum(1 for r in per if r.get(mode, {}).get("complete")),
            "complete_and_equal": sum(1 for r in per if r.get(mode, {}).get("complete") and r[mode].get("equal")),
            "equal": sum(1 for r in per if r.get(mode, {}).get("equal")),
            "wrong_total": sum(1 for r in per if r.get(mode, {}).get("path") and r[mode].get("equal") is False),
            "no_path": sum(1 for r in per if r.get(mode) is not None and not r[mode]["path"]),
        }
    summ["measure_columns_in_snapshot"] = sum(1 for r in per if r.get("measures_present"))
    summ["per_question"] = per
    return summ


# --------------------------------------------------------------------------------------------------
# Knowledge layer summary
# --------------------------------------------------------------------------------------------------
def knowledge_summary(out: dict[str, Any], tmap: dict, cmap: dict) -> dict[str, Any]:
    res, snap, ev = out["res"], out["snap"], out["ev"]
    s: dict[str, Any] = {}
    if res is not None:
        s["import_partial_live_only"] = bool(out.get("import_partial"))
        s["items_by_kind"] = dict(collections.Counter(i.kind for i in res.items))
        s["items_usable"] = sum(1 for i in res.items if i.usable)
        s["items_with_additivity"] = sum(1 for i in res.items if i.additivity)
        s["rejected_items"] = len(res.rejected)
        s["hidden_items"] = res.hidden_count
    if snap is not None:
        s["tables"] = len(snap.tables)
        s["columns"] = sum(len(t.columns) for t in snap.tables)
        s["columns_sensitive_hidden"] = sum(1 for t in snap.tables for c in t.columns if c.sensitive)
        s["snapshot_blind_spots"] = dict(collections.Counter(b.reason_id for b in snap.blind_spots))
        s["queries_used_scan"] = snap.queries_used
    if ev is not None:
        s["join_blind_spots"] = dict(collections.Counter(b.reason_id for b in ev.blind_spots))
        s["candidates_total"], s["candidates_checked"], s["queries_used_join"] = ev.candidates_total, ev.candidates_checked, ev.queries_used
        s["doubt_edges"] = sum(1 for e in ev.edges if edge_status(e) == "doubt")
        s["admin_question_groups"] = sum(1 for b in ev.blind_spots if b.reason_id == "relationship_label_items")
    return s


def top_facts(out: dict[str, Any], tmap: dict, cmap: dict, schema: dict) -> list[str]:
    """Five facts the knowledge layer holds that are useful to a user (names are the ORIGINAL names, mapped back for reading)."""
    tinv, cinv = _inv(tmap, cmap)
    facts: list[str] = []
    ev, snap = out["ev"], out["snap"]
    if ev is not None:
        live = [e for e in ev.edges if edge_status(e) == "live"]
        doubt = [e for e in ev.edges if edge_status(e) == "doubt"]
        for e in sorted(live, key=lambda x: (-(x.checked_rows or 0), x.rel_id))[:3]:
            d = demap_edge(e, tinv, cinv)
            facts.append(f"live link {d[0]}.{','.join(d[1])} -> {d[2]}.{','.join(d[3])} ({e.cardinality}, inclusion {e.inclusion})")
        for e in sorted(doubt, key=lambda x: x.rel_id)[:1]:
            d = demap_edge(e, tinv, cinv)
            facts.append(f"doubt for the admin: {d[0]}.{','.join(d[1])} -> {d[2]}.{','.join(d[3])} ({e.trust_level})")
    if snap is not None:
        big = sorted(snap.tables, key=lambda t: -(t.row_count or 0))[:1]
        for t in big:
            facts.append(f"largest table {tinv.get(t.name, t.name)}: {t.row_count} rows, {len(t.columns)} columns")
    return facts[:5]


# --------------------------------------------------------------------------------------------------
# One database
# --------------------------------------------------------------------------------------------------
def key_hash() -> str:
    h = hashlib.sha256()
    root = Path(__file__).resolve().parents[1] / "tests" / "anydata_key"
    for p in sorted(root.glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _dm(schema: str, table: str, cols: Any, tinv: dict, cinv: dict) -> tuple[str, tuple]:
    return tinv.get(table, table), tuple(cinv.get(table, {}).get(c, c) for c in cols)


def rank_links(ev: Any, tmap: dict, cmap: dict, expanded: set[frozenset]) -> dict[str, Any]:
    """Gate view: where does each true link end up for the admin? live | asked_first | asked_not_first | beyond_display_limit | not_asked | rejected | absent."""
    tinv, cinv = _inv(tmap, cmap)
    cat: dict[frozenset, tuple[int, str, int | None]] = {}
    order = ["live", "asked_first", "asked_not_first", "beyond_display_limit", "not_asked", "rejected", "absent"]

    def put(c: frozenset, name: str, pos: int | None = None) -> None:
        if c in expanded and (c not in cat or order.index(name) < cat[c][0]):
            cat[c] = (order.index(name), name, pos)

    if ev is None:
        return {"n": len(expanded), "per_link": {}, "counts": {k: 0 for k in order}, "groups_total": 0, "groups_displayed": 0, "_cats": {}}
    for e in ev.edges:
        c = canon(*demap_edge(e, tinv, cinv))
        if e.accepted and not e.dropped:
            put(c, "live")
        elif e.dropped and "not_asked_no_name_evidence" in e.corroboration_flags:
            put(c, "not_asked")
        elif e.trust_level == je.REJECTED:
            put(c, "rejected")
    for g in ev.question_groups:
        shown = bool(g.get("displayed", True))
        if g.get("kind") == "multiple_parents":
            ch = g["child"]
            ft, fc = _dm(ch["schema"], ch["table"], ch["columns"], tinv, cinv)
            for i, cand in enumerate(g["candidates"]):
                tt, tc = _dm(cand["schema"], cand["table"], cand["columns"], tinv, cinv)
                put(canon(ft, fc, tt, tc), ("asked_first" if i == 0 else "asked_not_first") if shown else "beyond_display_limit", i)
        else:
            tt, tc = _dm(g["parent_schema"], g["parent_table"], g["parent_columns"], tinv, cinv)
            for ch in g["child_columns"]:
                ft, fc = _dm(ch["schema"], ch["table"], ch["columns"], tinv, cinv)
                put(canon(ft, fc, tt, tc), "asked_first" if shown else "beyond_display_limit", 0)
    per = {}
    for c in expanded:
        n = cat.get(c, (6, "absent", None))
        per[" + ".join(f"{a}.{b}->{x}.{y}" for a, b, x, y in sorted(c))] = n[1]
    counts = {k: 0 for k in order}
    for c in expanded:
        counts[cat.get(c, (6, "absent", None))[1]] += 1
    groups = list(ev.question_groups)
    return {"n": len(expanded), "per_link": per, "counts": counts, "groups_total": len(groups),
            "groups_displayed": sum(1 for g in groups if g.get("displayed", True)),
            "_cats": {c: cat.get(c, (6, "absent", None))[1] for c in expanded}}


_EXTRA_LINKS: list[tuple] = []


def _families() -> dict[str, set[str]]:
    fam = SVC.engine_setting("join_evidence", "type_families")
    return {k: {str(x).lower() for x in fam[k]} for k in ("integer", "text")}


def no_candidate_cause(snap: Any, link: tuple, tmap: dict, cmap: dict) -> list[str]:
    """Why a true link never became a candidate, read from the product's own snapshot (hidden-column rule, type, fill, key facts) and its published rules."""
    t, fc, p, pc = link
    tables = {tb.name: tb for tb in (snap.tables if snap else [])}
    fam = _families()
    causes: list[str] = []
    if len(fc) > 1:
        causes.append(f"COMPOSITE: {len(fc)}-column link (single-column candidates only)")
    if t == p:
        causes.append("SELF_REFERENCE: child and parent are the same table (allowed only for a _id/_key column naming a single key)")
    for c, q in zip(fc, pc):
        tc, tp = tables.get(tmap[t]), tables.get(tmap[p])
        ci = next((x for x in (tc.columns if tc else []) if x.name == cmap[t][c]), None)
        pi = next((x for x in (tp.columns if tp else []) if x.name == cmap[p][q]), None)
        sides = (("child", ci, tc), ("parent", pi, tp))
        fams = []
        for side, col, tab in sides:
            if col is None:
                causes.append(f"{side}: column not in the snapshot")
                continue
            base = re.sub(r"\(.*", "", col.type_name).strip().lower()
            f = next((k for k in ("integer", "text") if base in fam[k]), None)
            fams.append(f)
            if col.unreadable:
                causes.append(f"{side}: UNREADABLE column")
            if col.not_comparable:
                causes.append(f"{side}: TYPE not comparable ({col.type_name})")
            if col.sensitive:
                causes.append(f"{side}: HIDDEN by rule {col.sensitive_reason}")
            if f is None:
                causes.append(f"{side}: TYPE {col.type_name} is neither integer nor text")
            if col.fill_rate is not None and col.fill_rate == 0:
                causes.append(f"{side}: EMPTY column (fill rate 0)")
            elif col.fill_rate is not None and col.fill_rate < 0.05:
                causes.append(f"{side}: NEARLY EMPTY column (fill rate {col.fill_rate:.3f})")
        if len(fams) == 2 and fams[0] and fams[1] and fams[0] != fams[1]:
            causes.append(f"TYPE MISMATCH: child {fams[0]} vs parent {fams[1]}")
        if tp is not None and pi is not None:
            single = ({tp.primary_key[0]} if len(tp.primary_key) == 1 else set()) | {k[0] for k in tp.unique_keys if len(k) == 1}
            composite = {c2 for k in ([tuple(tp.primary_key)] if tp.primary_key else []) + [tuple(k) for k in tp.unique_keys] if len(k) > 1 for c2 in k}
            unique_measured = pi.distinct_count is not None and tp.row_count and pi.distinct_count == tp.row_count and (pi.fill_rate or 0) >= 1.0
            if pi.name not in single and not unique_measured:
                causes.append(f"PARENT_NOT_A_KEY: parent column is not a declared single key and not unique in the data (distinct {pi.distinct_count} of {tp.row_count} rows)")
            if pi.name in composite and pi.name not in single:
                causes.append("COMPOSITE_PARENT: parent column belongs to a composite key")
            if pi.name not in single and je.table_name_score(c, p) not in {2, 3, 4}:
                causes.append("NAME: child column name does not point at the parent table (needs a declared parent key or a name match)")
    return causes or ["NO CAUSE FOUND by the product facts checked here (time limit: see join blind spots)"]


def why_declared(ev: Any, snap: Any, decl: dict, tmap: dict, cmap: dict) -> list[tuple[str, str]]:
    """For every declared link that is not live: the reason the product gives (status text, failed checks, hidden-column rule), else 'no reason given'."""
    out: list[tuple[str, str]] = []
    if ev is None:
        return [(f"{t}.{','.join(fc)}->{p}.{','.join(pc)}", "no reason given (no join result)") for t, fc, p, pc in decl.values()]
    tinv, cinv = _inv(tmap, cmap)
    best: dict[frozenset, je.JoinEdge] = {}
    for e in ev.edges:
        c = canon(*demap_edge(e, tinv, cinv))
        if c not in best or (e.accepted and not best[c].accepted):
            best[c] = e
    cols = {(t.name, c.name): c for t in (snap.tables if snap else []) for c in t.columns}
    for c, (t, fc, p, pc) in sorted(decl.items(), key=lambda kv: sorted(kv[0])):
        link = f"{t}.{','.join(fc)}->{p}.{','.join(pc)}"
        e = best.get(c)
        if e is not None and e.accepted and not e.dropped:
            continue
        if e is not None:
            failed = [x.kind for x in e.evidence if not x.ok]
            out.append((link, f"candidate: label={e.trust_level}; text={str(e.status_text)[:120]!r}; flags={list(e.corroboration_flags)}; "
                              f"dropped={e.dropped}; failed_checks={failed}; inclusion={e.inclusion}; orphans={e.orphan_rows}/{e.checked_rows}"))
            continue
        why = []
        for side, tab, cs in (("child", t, fc), ("parent", p, pc)):
            for col in cs:
                ci = cols.get((tmap[tab], cmap[tab][col]))
                if ci is None:
                    why.append(f"{side} column not in snapshot")
                elif ci.sensitive:
                    why.append(f"{side} column hidden, rule={ci.sensitive_reason}")
                elif ci.unreadable:
                    why.append(f"{side} column unreadable")
                elif ci.not_comparable:
                    why.append(f"{side} column not comparable (type)")
        out.append((link, "never a candidate; " + ("; ".join(why) if why else "no reason given")))
    return out


def _pass(label: str, orig: Path, work: Path, schema: dict, tmap: dict, cmap: dict, keep_decl: bool, key: set, expanded: set,
          qs: list[dict], emit: Callable[[str], None], only: list[str] | None = None) -> dict[str, Any]:
    copy = work / f"{label}.sqlite"
    build_copy(orig, copy, schema, tmap, cmap, keep_decl, only)
    out = run_builder(copy, emit, label)
    edges = out["ev"].edges if out["ev"] is not None else []
    r: dict[str, Any] = {"pass": label, "seconds": out["sec"], "peak_mb": out["peak_mb"], "errors": [p for p, _ in out["errors"]], "phase_status": out["status"]}
    r["links"] = score_links(edges, tmap, cmap, key, expanded)
    r["rank"] = rank_links(out["ev"], tmap, cmap, expanded)
    if out["snap"] is not None:
        r["keys"] = score_keys(out["snap"], schema, tmap, cmap)
    r["knowledge"] = knowledge_summary(out, tmap, cmap)
    if qs:
        r["questions"] = eval_questions(qs, orig, copy, tmap, cmap, edges, out["snap"])
    r["_facts"] = top_facts(out, tmap, cmap, schema)
    ev = out["ev"]
    short = label.split("_")[0]
    if ev is not None:
        sizes = [len(g["candidates"]) if g.get("kind") == "multiple_parents" else len(g["child_columns"]) for g in ev.question_groups]
        kinds = collections.Counter(g.get("kind") for g in ev.question_groups)
        emit(f"ANYGROUP {short} sizes={sorted(sizes, reverse=True)} kinds={dict(kinds)} displayed={sum(1 for g in ev.question_groups if g.get('displayed', True))}")
    if ev is not None:
        alll = {canon(t, fc, pp, pc): (t, tuple(fc), pp, tuple(pc)) for t, fc, pp, pc in declared_links(schema).values()}
        for a, b, c, d in _EXTRA_LINKS:
            alll.setdefault(canon(a, [b], c, [d]), (a, (b,), c, (d,)))
        for c, lk in sorted(alll.items(), key=lambda kv: sorted(kv[0])):
            if c in expanded and r["rank"]["_cats"].get(c) == "absent":
                emit(_ascii(f"ANYCAUSE {short} {lk[0]}.{','.join(lk[1])}->{lk[2]}.{','.join(lk[3])} :: " + " | ".join(no_candidate_cause(out["snap"], lk, tmap, cmap))))
    r["rank"].pop("_cats", None)
    for link, why in why_declared(ev, out["snap"], declared_links(schema), tmap, cmap):
        emit(_ascii(f"ANYWHY {short} {link} :: {why}"))
    for row in r.get("questions", {}).get("per_question", []):
        for mode in ("live", "live_and_doubt"):
            m = row.get(mode, {})
            if m.get("path") and m.get("equal") is False:
                emit(f"ANYWRONG {short} {mode} {row['id']} complete={m.get('complete')} needed_links_present={m.get('need_have')}/{m.get('need_total')} "
                     f"rows_expected={m.get('rows_ref')} rows_got={m.get('rows_got')} run_error={'yes' if m.get('run_error') else 'no'}")
    return r


def _ascii(s: str) -> str:
    return s.encode("ascii", "replace").decode()


def run_database(name: str, emit: Callable[[str], None], passes: tuple[str, ...] = ("3", "4", "5")) -> dict[str, Any]:
    km = importlib.import_module(f"autorag.tests.anydata_key.key_{name}")
    spec = SOURCES[name]
    work = Path(tempfile.mkdtemp(prefix=f"anydata_{name}_"))
    _DEADLINE[0] = time.monotonic() + 840
    emit(f"ANYSTART {name} field={spec['field']} licence={spec['licence']} licence_url={spec['licence_url']} keyhash={key_hash()}")
    orig, hashes = obtain(name, work, emit)
    schema = read_schema(orig)
    tmap, cmap = make_maps(schema, name)
    key = set(declared_links(schema))
    extra = {canon(a, [b], c, [d]) for a, b, c, d in km.EXTRA_TRUE_LINKS}
    expanded = key | extra
    result: dict[str, Any] = {
        "db": name, "field": spec["field"], "licence": spec["licence"], "tables": len(schema), "rows": sum(d["rows"] for d in schema.values()),
        "columns": sum(len(d["cols"]) for d in schema.values()), "declared_links": len(key), "extra_true_links": len(extra - key),
        "declared_pk_tables": sum(1 for d in schema.values() if d["pk"]), "hashes": hashes, "keyhash": key_hash(),
        "additivity_key_n": len(km.ADDITIVITY), "n_questions": len(km.QUESTIONS),
    }
    emit("ANYSCHEMA " + _ascii(json.dumps({"tables": {t: d["rows"] for t, d in schema.items()}})))
    tid = {t: t for t in schema}
    cid = {t: {c: c for c, _ in d["cols"]} for t, d in schema.items()}
    _EXTRA_LINKS[:] = list(km.EXTRA_TRUE_LINKS)
    specs = {"3": ("pass3_original_names_no_declarations", False), "4": ("pass4_original_names_with_declarations", True),
             "5": ("pass5_original_names_primary_keys_only", "pk")}
    plist = [_pass(specs[k][0], orig, work, schema, tid, cid, specs[k][1], key, expanded, km.QUESTIONS, emit) for k in passes]
    result["passes"] = plist
    for p in plist:
        for line in p["_facts"]:
            emit(_ascii(f"ANYFACT {name} {p['pass']}: {line}"))
        doubts = 0
        for ex in p["links"]["extras_not_in_key"]:
            if ex["status"] == "live":
                emit(_ascii("ANYEXTRA " + json.dumps({"db": name, "pass": p["pass"], **ex}, default=str)))
            else:
                doubts += 1
                if doubts <= 40:
                    emit(_ascii(f"ANYDOUBT {name} {p['pass']} {ex['from']} -> {ex['to']} {ex['label']} {ex['cardinality']} inc={ex['inclusion']}"))
    # Extra scenarios
    time_left = _DEADLINE[0] - time.monotonic()
    if time_left < 200:
        emit(f"ANYNOTE {name} extra scenarios skipped: only {time_left:.0f} s left in the job budget")
    if time_left >= 200 and hasattr(km, "SINGLE_TABLE"):
        result["single_table"] = _single_table(name, km, orig, work, schema, emit)
    if time_left >= 200 and name == "chinook":
        result["year_split"] = _year_split(orig, work, schema, emit)
    for p in plist:
        p.pop("_facts", None)
    emit(_ascii("ANYRES " + json.dumps(_strip(result), default=str)))
    result["red"] = verdict(result)
    for p in plist:
        k = p["links"]["declared_key"]
        q = p.get("questions", {})
        emit(_ascii(f"ANYTABLE {name} {p['pass']} key={k['n']} live_right={k['right_live']} live_wrong={sum(1 for e in p['links']['extras_not_in_key'] if e['status']=='live')} "
                    f"doubt_right={k['right_doubt']} doubt_other={k['extra_doubt']} missed={k['missed']} f1_live={k['live_only']['f1']} f1_any={k['live_and_doubt']['f1']} "
                    f"q_live={q.get('live', {}).get('equal')}/{q.get('n')} q_any={q.get('live_and_doubt', {}).get('equal')}/{q.get('n')} sec={p['seconds'].get('total')} "
                    f"state={'ok' if all(v == 'ok' for v in p['phase_status'].values()) else 'NOT-OK ' + str(p['phase_status'])}"))
    for p in plist:
        rk = p["rank"]
        wrong = sum(1 for e in p["links"]["extras_not_in_key"] if e["status"] == "live")
        emit(_ascii(f"ANYGATE {name} {p['pass']} key={rk['n']} " + " ".join(f"{k}={v}" for k, v in rk["counts"].items())
                    + f" wrong_totals_live={p.get('questions', {}).get('live', {}).get('wrong_total')} wrong_totals_with_doubts={p.get('questions', {}).get('live_and_doubt', {}).get('wrong_total')} live_wrong={wrong} groups_displayed={rk['groups_displayed']} groups_total={rk['groups_total']} sec={p['seconds'].get('total')} "
                    f"state={'ok' if all(v == 'ok' for v in p['phase_status'].values()) else 'NOT-OK ' + str(p['phase_status'])}"))
        for link, c in sorted(rk["per_link"].items()):
            emit(_ascii(f"ANYLINK {name} {p['pass']} {c} {link}"))
    emit(_ascii(f"ANYVERDICT {name} {'RED ' + '; '.join(result['red']) if result['red'] else 'GREEN'}"))
    shutil.rmtree(work, ignore_errors=True)
    return result


def verdict(result: dict[str, Any]) -> list[str]:
    """Reasons for a RED job: timeout, crash, skipped phase, wrong live link, wrong answer from live links. Low scores are NOT a reason."""
    red: list[str] = []
    for p in result["passes"]:
        for phase, st in p.get("phase_status", {}).items():
            if st != "ok":
                red.append(f"{p['pass']}: phase {phase} {st}")
        wrong_live = [e for e in p["links"]["extras_not_in_key"] if e["status"] == "live"]
        if wrong_live:
            red.append(f"{p['pass']}: {len(wrong_live)} live link(s) outside the key (check by hand)")
        q = p.get("questions")
        if q is None:
            red.append(f"{p['pass']}: no question result")
        else:
            if q["ref_errors"]:
                red.append(f"{p['pass']}: {q['ref_errors']} reference SQL error(s)")
            if q["live"]["wrong_total"]:
                red.append(f"{p['pass']}: {q['live']['wrong_total']} wrong total(s) from live links")
    for scen in ("single_table", "year_split"):
        if scen in result and result[scen].get("errors"):
            red.append(f"{scen}: errors {result[scen]['errors']}")
    return red


def _strip(res: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(res, default=str))
    for p in out.get("passes", []):
        for ex in p["links"].get("extras_not_in_key", []):
            ex.pop("evidence", None)
        if "questions" in p:
            for r in p["questions"].get("per_question", []):
                r.pop("run_error", None)
    return out


def _single_table(name: str, km: Any, orig: Path, work: Path, schema: dict, emit: Callable[[str], None]) -> dict[str, Any]:
    only = [km.SINGLE_TABLE]
    sub = {t: schema[t] for t in only}
    tmap, cmap = make_maps(sub, name + "_single")
    copy = work / "single.sqlite"
    build_copy(orig, copy, sub, tmap, cmap, False, only)
    out = run_builder(copy, emit, "single_table")
    r: dict[str, Any] = {"table": km.SINGLE_TABLE, "rows": schema[km.SINGLE_TABLE]["rows"], "seconds": out["sec"], "peak_mb": out["peak_mb"],
                         "errors": [p for p, _ in out["errors"]], "knowledge": knowledge_summary(out, tmap, cmap)}
    snap = out["snap"]
    answerable = []
    if snap is not None:
        cols = {(t.name, c.name): c for t in snap.tables for c in t.columns}
        date_like = {}
        for qd in km.SINGLE_QUESTIONS:
            have = all((tmap[t], cmap[t][c]) in cols for t, c in qd["cols"])
            needs_time = qd["kind"] in ("month", "two periods", "trend")
            time_ok = True
            if needs_time:
                time_ok = False
                for t, c in qd["cols"]:
                    ci = cols.get((tmap[t], cmap[t][c]))
                    if ci is not None and re.search(r"date|time", ci.type_name or "", re.I):
                        time_ok = True
            answerable.append({"id": qd["id"], "kind": qd["kind"], "columns_in_layer": have, "date_column_recognised": time_ok if needs_time else None,
                               "answerable_from_layer": have and time_ok})
        for qd in km.SINGLE_QUESTIONS:
            for t, c in qd["cols"]:
                ci = cols.get((tmap[t], cmap[t][c]))
                if ci is not None:
                    date_like[c] = {"type": ci.type_name, "distinct": ci.distinct_count, "has_min_max": ci.min_value is not None, "fill_rate": ci.fill_rate}
        r["columns_used"] = date_like
    r["questions"] = answerable
    r["answerable_count"] = sum(1 for a in answerable if a["answerable_from_layer"])
    emit(_ascii("ANYSINGLE " + json.dumps({"db": name, **r}, default=str)))
    return r


def _year_split(orig: Path, work: Path, schema: dict, emit: Callable[[str], None]) -> dict[str, Any]:
    con = sqlite3.connect(orig.resolve().as_uri() + "?mode=ro", uri=True)
    years = [r[0] for r in con.execute("SELECT DISTINCT substr(InvoiceDate,1,4) FROM Invoice ORDER BY 1")]
    con.close()
    sch = {t: dict(d) for t, d in schema.items() if t != "Invoice"}
    for y in years:
        sch[f"Invoice_{y}"] = {**schema["Invoice"], "src": "Invoice", "where": f"substr(InvoiceDate,1,4)='{y}'", "pk": [], "fk_list": []}
    tmap, cmap = make_maps(sch, "chinook_split")
    copy = work / "split.sqlite"
    build_copy(orig, copy, sch, tmap, cmap, False)
    out = run_builder(copy, emit, "year_split")
    tinv, cinv = _inv(tmap, cmap)
    rows = []
    if out["ev"] is not None:
        for e in out["ev"].edges:
            d = demap_edge(e, tinv, cinv)
            if d[0].startswith("Invoice_") or d[2].startswith("Invoice_"):
                rows.append({"edge": f"{d[0]}.{','.join(d[1])} -> {d[2]}.{','.join(d[3])}", "status": edge_status(e), "label": e.trust_level,
                             "inclusion": e.inclusion, "orphans": e.orphan_rows, "cardinality": e.cardinality})
    r = {"years": years, "year_tables": len(years), "seconds": out["sec"], "errors": [p for p, _ in out["errors"]],
         "knowledge": knowledge_summary(out, tmap, cmap), "edges_touching_year_tables": rows,
         "any_edge_between_year_tables": any(x["edge"].split(" -> ")[0].startswith("Invoice_") and x["edge"].split(" -> ")[1].startswith("Invoice_") for x in rows)}
    emit(_ascii("ANYSPLIT " + json.dumps(r, default=str)))
    return r


def prepare_candidate(name: str, emit: Callable[[str], None]) -> None:
    """Download one candidate (zip hash asserted), print its file hash, size and declaration counts. No builder, no questions, no scoring."""
    work = Path(tempfile.mkdtemp(prefix=f"anyprep_{name}_"))
    try:
        path, hashes = obtain(name, work, emit)
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            tabs = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            fk = pk = rows = cols = 0
            for t in tabs:
                fk += len(con.execute(f"PRAGMA foreign_key_list({_q(t)})").fetchall())
                info = con.execute(f"PRAGMA table_info({_q(t)})").fetchall()
                cols += len(info)
                pk += sum(1 for r in info if r[5])
                rows += con.execute(f"SELECT COUNT(*) FROM {_q(t)}").fetchone()[0]
        finally:
            con.close()
        emit(_ascii(f"ANYPREP {name} field={SOURCES[name]['field']} licence={SOURCES[name]['licence']} file_sha256={hashes['db_sha256']} "
                    f"zip_sha256={hashes['download_sha256']} bytes={path.stat().st_size} tables={len(tabs)} columns={cols} rows={rows} "
                    f"declared_fk_columns={fk} declared_pk_columns={pk} url={SOURCES[name]['url']}"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
