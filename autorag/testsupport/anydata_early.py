"""Early reading of the table links (test code only). Adding a database = one entry in anydata.SOURCES plus a 3-line test file.
Public log lines hold counts and rule codes only: no table or column names of the answer key."""

from __future__ import annotations

import collections
import importlib
import random
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from autorag.engine import discovery
from autorag.engine import answer_model as am
from autorag.engine import join_evidence as je
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import metric_guards as mg
from autorag.testsupport import anydata as a

PASSES = {"5": "pk", "4": True}  # 5 = primary keys kept, foreign keys removed; 4 = as declared
FIRST_QUESTIONS = 20  # test measure asked for by the order, not a product setting
N_QUESTIONS = 10
SEED = 20261225


def true_links(name: str, schema: dict) -> dict[frozenset, tuple]:
    """Declared links of the database, plus the undeclared true links of its frozen key module when there is one."""
    out = {c: (t, tuple(fc), p, tuple(pc)) for c, (t, fc, p, pc) in a.declared_links(schema).items()}
    try:
        km = importlib.import_module(f"autorag.tests.anydata_key.key_{name}")
    except ModuleNotFoundError:
        return out
    for t, c, p, d in km.EXTRA_TRUE_LINKS:
        out.setdefault(a.canon(t, [c], p, [d]), (t, (c,), p, (d,)))
    return out


# --------------------------------------------------------------------------------------------------
# Ten simple questions over one or two links, built from the key; reference SQL is written here, not by the product
# --------------------------------------------------------------------------------------------------
def make_questions(orig: Path, schema: dict, links: dict, name: str) -> list[dict[str, Any]]:
    rng = random.Random(f"{SEED}:{name}")
    q = a._q
    con = sqlite3.connect(orig.resolve().as_uri() + "?mode=ro", uri=True)
    used = {(t, c) for t, fc, p, pc in links.values() for c in fc} | {(p, c) for t, fc, p, pc in links.values() for c in pc}

    def labels(table: str) -> list[str]:
        good: list[tuple[int, str]] = []
        for col, typ in schema[table]["cols"]:
            if (table, col) in used or col in schema[table]["pk"] or "BLOB" in typ.upper():
                continue
            n = con.execute(f"SELECT COUNT(DISTINCT {q(col)}) FROM (SELECT {q(col)} FROM {q(table)} LIMIT 20000)").fetchone()[0]
            if 2 <= n <= 500:
                good.append((0 if any(x in typ.upper() for x in ("CHAR", "TEXT", "CLOB")) else 1, col))
        return [c for _, c in sorted(good, key=lambda g: g[0])] or [(schema[table]["pk"] or [schema[table]["cols"][0][0]])[0]]

    def measures(table: str) -> list[str]:
        return [c for c, typ in schema[table]["cols"] if (table, c) not in used and c not in schema[table]["pk"]
                and any(x in typ.upper() for x in ("INT", "REAL", "NUM", "DEC", "FLOA", "DOUB"))]

    single = sorted((v for v in links.values() if v[0] != v[2]), key=repr)
    rng.shuffle(single)
    chains = [(x, y) for x in single for y in single if x[2] == y[0] and y[2] not in (x[0], x[2])]
    rng.shuffle(chains)

    def build(path: list[tuple], variant: int) -> dict[str, Any] | None:
        base, end = path[0][0], path[-1][2]
        cols = labels(end)
        label = cols[variant % len(cols)]
        ms = measures(base)
        agg_sel, agg_ref = "COUNT(*)", "COUNT(*)"
        if ms and variant % 2:
            m = ms[variant % len(ms)]
            agg_sel, agg_ref = f"SUM(<{base}.{m}>)", f"SUM(t0.{q(m)})"
        sql = f"FROM {q(base)} t0"
        for i, (_, fc, p, pc) in enumerate(path, 1):
            sql += f" JOIN {q(p)} t{i} ON " + " AND ".join(f"t{i - 1}.{q(x)} = t{i}.{q(y)}" for x, y in zip(fc, pc))
        ref = f"SELECT t{len(path)}.{q(label)}, {agg_ref} {sql} GROUP BY t{len(path)}.{q(label)}"
        try:
            if not con.execute(f"SELECT 1 {sql} LIMIT 1").fetchone():
                return None
        except sqlite3.Error:
            return None
        hints = tuple((t, x, p, y) for t, fc, p, pc in path for x, y in zip(fc, pc))
        return {"base": base, "tables": tuple(step[2] for step in path), "select": f"<{end}.{label}>, {agg_sel}",
                "group": f"<{end}.{label}>", "where": None, "links": hints, "ref": ref}

    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: list[tuple], variant: int) -> None:
        item = build(path, variant)
        if item and item["ref"] not in seen:
            seen.add(item["ref"])
            out.append(item)

    for i, x in enumerate(single):
        if len(out) >= 6:
            break
        add([x], i)
    for i, (x, y) in enumerate(chains):
        if len(out) >= N_QUESTIONS:
            break
        add([x, y], i)
    for variant in range(1, 6):
        for x in single:
            if len(out) >= N_QUESTIONS:
                break
            add([x], variant)
    con.close()
    return out


def ask(questions: list[dict], orig: Path, copy: Path, schema: dict, live: list, offered: list) -> dict[str, int]:
    """right / wrong = answered over the usable links; asked = only a path with an offered link exists; refused = no path."""
    tid = {t: t for t in schema}
    cid = {t: {c: c for c, _ in d["cols"]} for t, d in schema.items()}
    ocon = sqlite3.connect(orig.resolve().as_uri() + "?mode=ro", uri=True)
    ccon = sqlite3.connect(copy.resolve().as_uri() + "?mode=ro", uri=True)
    count = collections.Counter({"right": 0, "wrong": 0, "asked": 0, "refused": 0})
    for qd in questions:
        sql = a._compose(qd, live, tid, cid, {})
        if sql is None:
            count["asked" if a._compose(qd, live + offered, tid, cid, {}) else "refused"] += 1
            continue
        ref = ocon.execute(qd["ref"]).fetchall()
        try:
            got = a._run_limited(ccon, sql)
            count["right" if a._rows_equal(ref, got) else "wrong"] += 1
        except sqlite3.Error:
            count["wrong"] += 1
    ocon.close()
    ccon.close()
    return dict(count)


def product_ask(questions: list[dict], orig: Path, copy: Path, snap: Any, ev: Any, cfg: Any, confirmed: list) -> dict[str, int]:
    """The same questions over the PRODUCT's own model (built from the published items, as the started app does) and the
    product's own route rule: only a route it calls "up" is answered; "yes" is given to exactly the `confirmed` links."""
    imported = ki.import_knowledge(config=cfg, config_service=a.SVC, snapshot=snap, relationships=ev)
    wanted = {e.rel_id for e in confirmed}
    hashes = {km.sha256_hex(f"hidden-edge:{x}") for x in wanted}
    yes = tuple(am.Confirmation(am.Q_LINK, i.item_id, am.ACCEPT) for i in imported.items
                if i.kind == "relationship" and (i.content.get("rel_id") in wanted or i.content.get("hidden_edge") in hashes))
    model = am.build_answer_model(list(imported.items), snap, am.classes_from_column_info(snap), {"standard_fields": {}}, yes,
                                  config_service=a.SVC, hidden_names=imported.hidden_names).model
    world = mg._World(model)
    names = {t.name.lower(): t.name for t in model.tables}
    ocon = sqlite3.connect(orig.resolve().as_uri() + "?mode=ro", uri=True)
    ccon = sqlite3.connect(copy.resolve().as_uri() + "?mode=ro", uri=True)
    count = collections.Counter({"right": 0, "wrong": 0, "asked": 0, "refused": 0, "unconfirmed": 0, "ambiguous": 0})
    q = a._q
    schema = a.read_schema(orig)
    tid = {t: t for t in schema}
    cid = {t: {c: c for c, _ in d["cols"]} for t, d in schema.items()}
    for qd in questions:
        base, end = names.get(qd["base"].lower()), names.get(qd["tables"][-1].lower())
        if base is None or end is None:
            count["refused"] += 1
            continue
        how, path = world.route(base, end)
        if how != "up":
            count["asked" if how in ("unconfirmed", "ambiguous") else "refused"] += 1
            count[how] += 1
            continue
        sql = f"SELECT {a._sub(qd['select'], tid, cid)} FROM {q(base)} "
        sql += " ".join(f"JOIN {q(k.parent_table)} ON {q(k.child_table)}.{q(k.child_column)} = {q(k.parent_table)}.{q(k.parent_column)}"
                        for k in path)
        sql += f" GROUP BY {a._sub(qd['group'], tid, cid)}"
        try:
            count["right" if a._rows_equal(ocon.execute(qd["ref"]).fetchall(), a._run_limited(ccon, sql)) else "wrong"] += 1
        except sqlite3.Error:
            count["wrong"] += 1
    ocon.close()
    ccon.close()
    return dict(count)


# --------------------------------------------------------------------------------------------------
# Where each true link ends
# --------------------------------------------------------------------------------------------------
def reason(snap: Any, ev: Any, edges: list, link: tuple, schema: dict) -> str:
    if not edges:
        tid = {t: t for t in schema}
        cid = {t: {c: c for c, _ in d["cols"]} for t, d in schema.items()}
        causes = a.no_candidate_cause(snap, link, tid, cid)
        order = ("HIDDEN by rule", "TYPE", "EMPTY", "NEARLY EMPTY", "SELF_REFERENCE", "COMPOSITE", "PARENT_NOT_A_KEY", "NAME")
        for key in order:
            for c in causes:
                if key in c:
                    if key == "HIDDEN by rule":
                        return "never a candidate: hidden column, rule " + c.split("rule ")[1].split()[0]
                    return "never a candidate: " + key
        cut = any(b.reason_id == "limit_reached" for b in ev.blind_spots)
        return "never a candidate: " + ("candidate or time limit reached" if cut else "no cause found by the checks")
    e = edges[0]
    failed = sorted({x.kind for x in e.evidence if not x.ok})
    flags = sorted(e.corroboration_flags)
    if e.trust_level == je.REJECTED:
        return f"candidate rejected: failed={','.join(failed)}"
    if e.rel_id not in {x.rel_id for x in ev.shown_edges()}:
        cols = {(t.name, c.name): c for t in snap.tables for c in t.columns}
        rules = sorted({f"{side}={cols[(t, c)].sensitive_reason}" for side, t, cs in (("child", e.from_table, e.from_cols), ("parent", e.to_table, e.to_cols))
                        for c in cs if (t, c) in cols and cols[(t, c)].sensitive})
        return f"link touches a hidden column (never written out): {', '.join(rules)}"
    if e.dropped:
        return f"candidate dropped: flags={','.join(flags)}"
    return f"open candidate in no list: flags={','.join(flags)}"


def one_pass(k: str, orig: Path, work: Path, schema: dict, links: dict, questions: list, name: str, emit: Callable[[str], None]) -> list[str]:
    tid = {t: t for t in schema}
    cid = {t: {c: c for c, _ in d["cols"]} for t, d in schema.items()}
    copy = work / f"pass{k}.sqlite"
    a.build_copy(orig, copy, schema, tid, cid, PASSES[k])
    cfg = a.SVC.load()
    t0 = time.perf_counter()
    st, snap = a._timed(lambda: discovery.scan(a.connector(copy, [], cfg), data_connector_factory=lambda x: a.connector(copy, x, cfg),
                                               config_service=a.SVC, config=cfg), 90.0)
    if st != "ok":
        emit(f"ANYEARLY {name} pass{k} state=scan_{st}")
        return [f"pass{k}: scan {st}"]
    st, ev = a._timed(lambda: je.propose_joins(snap, data_connector_factory=lambda x: a.connector(copy, x, cfg), config_service=a.SVC,
                                               config=cfg), 600.0)
    sec = time.perf_counter() - t0
    if st != "ok":
        emit(f"ANYEARLY {name} pass{k} state=join_{st} sec={sec:.0f}")
        return [f"pass{k}: join {st}"]
    by_canon: dict[frozenset, list] = collections.defaultdict(list)
    admin_only = {e.rel_id for e in [*ev.edges, *ev.undecided()]
                  if je.HIDDEN_LINK_ONLY in e.corroboration_flags or je.UNDECIDED in e.corroboration_flags}
    for e in [*ev.edges, *ev.undecided()]:
        by_canon[a.canon(e.from_table, e.from_cols, e.to_table, e.to_cols)].append(e)
    live = [e for e in ev.edges if e.accepted and not e.dropped]
    wrong = {a.canon(e.from_table, e.from_cols, e.to_table, e.to_cols) for e in live} - set(links)
    position: dict[str, int] = {}
    for i, g in enumerate(ev.question_groups):
        for ln in g["links"]:
            position.setdefault(ln["rel_id"], i)
    more = {ln["rel_id"] for item in ev.further for ln in item["links"]}
    n = collections.Counter()
    reasons: collections.Counter = collections.Counter()
    confirmed, offered = [], []
    by_admin_record: list = []
    live_ids = {e.rel_id for e in live}
    offered = [e for e in ev.edges if e.rel_id not in live_ids and (e.rel_id in position or e.rel_id in more)]
    for c, link in links.items():
        es = by_canon.get(c, [])
        if any(e.rel_id in live_ids for e in es):
            n["live"] += 1
            continue
        asked = [e for e in es if e.rel_id in position or e.rel_id in more]
        quiet = [e for e in es if e.rel_id in admin_only and e.rel_id not in position and e.rel_id not in more]
        if not asked and quiet:  # a question of its own for the administrator, not in the question list
            n["admin_only"] += 1
            by_admin_record.append(quiet[0])
        elif asked:
            best = min(asked, key=lambda e: position.get(e.rel_id, 10**9))
            confirmed.append(best)
            if best.rel_id in position:
                n["offered"] += 1
                n["first20"] += position[best.rel_id] < FIRST_QUESTIONS
            else:
                n["only_more"] += 1
        else:
            n["never"] += 1
            reasons[reason(snap, ev, es, link, schema)] += 1
    before = ask(questions, orig, copy, schema, live, offered)
    sure = live + confirmed
    after = ask(questions, orig, copy, schema, sure, [e for e in offered if e not in confirmed])
    prod_before = product_ask(questions, orig, copy, snap, ev, cfg, [])
    prod_after = product_ask(questions, orig, copy, snap, ev, cfg, confirmed + by_admin_record)
    kept = ev.undecided()  # what the new rule costs: the same questions without the never-decided pointers
    ev.keep_undecided([])
    prod_without = product_ask(questions, orig, copy, snap, ev, cfg, confirmed + by_admin_record)
    ev.keep_undecided(kept)
    emit(f"ANYRULE {name} pass{k} pointers={len(kept)} after_without_rule="
         + "/".join(str(prod_without[x]) for x in ("right", "wrong", "asked", "refused")))
    emit(f"ANYPRODUCT {name} pass{k} admin_only={n['admin_only']} n={len(questions)} before="
         + "/".join(str(prod_before[x]) for x in ("right", "wrong", "asked", "refused"))
         + " after=" + "/".join(str(prod_after[x]) for x in ("right", "wrong", "asked", "refused"))
         + f" after_asked_unconfirmed={prod_after.get('unconfirmed', 0)} after_asked_two_ways={prod_after.get('ambiguous', 0)}")
    emit(f"ANYEARLY {name} pass{k} key={len(links)} live_right={n['live']} live_wrong={len(wrong)} offered={n['offered']} "
         f"first20={n['first20']} only_show_more={n['only_more']} never_offered={n['never']} groups={len(ev.question_groups)} "
         f"show_more_items={len(ev.further)} sec={sec:.0f} state=ok")
    emit(f"ANYQ {name} pass{k} n={len(questions)} before=" + "/".join(str(before[x]) for x in ("right", "wrong", "asked", "refused"))
         + " after=" + "/".join(str(after[x]) for x in ("right", "wrong", "asked", "refused")))
    for code, count in sorted(reasons.items()):
        emit(f"ANYREASON {name} pass{k} {count} {code}")
    red = [f"pass{k}: {len(wrong)} live link(s) outside the key"] if wrong else []
    if prod_before["wrong"] or prod_after["wrong"]:
        red.append(f"pass{k}: a wrong total from the product's own route")
    return red


def run(name: str, emit: Callable[[str], None]) -> list[str]:
    work = Path(tempfile.mkdtemp(prefix=f"anyearly_{name}_"))
    a._DEADLINE[0] = time.monotonic() + 840
    try:
        orig, _ = a.obtain(name, work, emit)
        schema = a.read_schema(orig)
        links = true_links(name, schema)
        questions = make_questions(orig, schema, links, name)
        red: list[str] = []
        for k in PASSES:
            red += one_pass(k, orig, work, schema, links, questions, name, emit)
        return red
    finally:
        shutil.rmtree(work, ignore_errors=True)
