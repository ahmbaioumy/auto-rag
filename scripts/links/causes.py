"""links36: what the real Build does with every TRUE link of a database, and why.

Usage: python scripts/links/causes.py <out folder> <name> [...]     (the code of the current folder is measured)
True links: the keys the database declares, plus those `written` below from its README / make file.
States: usable (a question over it is answered), no_question (in use, but no question gets through), proposed (waits for a Yes),
kept_out (checked and not offered), not_looked (no candidate was made). `extra` = usable without a Yes and not a true link."""
from __future__ import annotations

import collections
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(Path.cwd() / "scripts" / "catalog"), str(Path.cwd())]

import prove  # noqa: E402
import world as w  # noqa: E402
from autorag.engine import answer_model as am  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine import knowledge_refresh as kr  # noqa: E402
from autorag.tests.test_g2_discovery import _cfg, _sqlite_scan  # noqa: E402
from autorag.tests.test_g2_join_evidence import _propose  # noqa: E402

PRACTICE = ("chinook", "northwind", "sakila", "california_schools", "debit_card_specializing", "european_football_2")


def L(text: str) -> list[tuple[str, str, str, str]]:
    return [(c.split(".")[0], c.split(".")[1], p.split(".")[0], p.split(".")[1]) for c, p in (x.split(">") for x in text.split())]


written = {  # links the README / make file states and the database may not declare
    "exam2": L("machines.site_id>sites.site_id machines.type_cd>machine_types.type_cd parts.supp_id>suppliers.supp_id "
               "work_orders.machine_id>machines.machine_id work_orders.tech_id>technicians.tech_id "
               "work_order_parts.wo_no>work_orders.wo_no work_order_parts.part_id>parts.part_id downtimes.wo_no>work_orders.wo_no "
               "inspections.machine_id>machines.machine_id inspections.tech_id>technicians.tech_id"),
    "contactcentre": L("quality_reviews.agent_id>agents.agent_id sales.agent_id>agents.agent_id"),
    "ivr": [],
    "debit_card_specializing": L("transactions_1k.customerid>customers.customerid transactions_1k.productid>products.productid "
                                 "transactions_1k.gasstationid>gasstations.gasstationid"),
}


def database(name: str, tmp: Path) -> Path:
    if name in PRACTICE:
        return prove.database(name)
    data = HERE / "data" / name
    if name == "table300":
        subprocess.run([sys.executable, str(data / "make.py"), "--output-dir", str(tmp / name)], check=True)
        return tmp / name / "practice.sqlite"
    subprocess.run([sys.executable, "make.py"], cwd=data, check=True)
    return data / {"exam2": "exam2.sqlite", "ivr": "ivr.sqlite", "contactcentre": "contactcentre.sqlite"}[name]


def truth(db: Path, name: str) -> dict[tuple, str]:
    out: dict[tuple, str] = {}
    with sqlite3.connect(db) as conn:
        tables = {r[0].casefold(): r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        keys = {t: [r[1] for r in sorted(conn.execute(f'PRAGMA table_info("{real}")'), key=lambda r: r[5]) if r[5]]
                for t, real in tables.items()}
        for t, real in tables.items():
            found = collections.defaultdict(list)
            for r in conn.execute(f'PRAGMA foreign_key_list("{real}")'):
                found[r[0]].append(r)
            for rows in found.values():
                parent = rows[0][2].casefold()
                if len(rows) == 1 and parent in tables:
                    target = rows[0][4] or (keys[parent] or [""])[0]
                    out[(t, rows[0][3].casefold(), parent, target.casefold())] = "declared"
    for link in written.get(name, []):
        out.setdefault(tuple(x.casefold() for x in link), "written")
    return out


def key_of(child: str, column: str, parent: str, target: str) -> tuple:
    return tuple(x.split(".")[-1].casefold() for x in (child, column, parent, target))


def ask(engine, catalogue, child: str, parent: str) -> tuple[bool, str]:
    """Count the child rows split by a column of the parent table, or of a table further up over links in use: the plainest
    questions that need the link."""
    up = [k for k in catalogue.model.links if k.accepted and not k.private]
    tables, seen = [parent], {child, parent}
    for table in tables:
        for k in up:
            if k.child_table == table and k.parent_table not in seen:
                seen.add(k.parent_table)
                tables.append(k.parent_table)
    why: list[str] = []
    tried = 0
    for table in tables:
        cols = [e for e in catalogue.entries if e.kind == gm.COLUMN and e.table == table]
        cols.sort(key=lambda e: (e.role != gm.R_GROUP, e.role == gm.R_ID))
        for e in cols[:4]:
            if tried == 10:
                break
            tried += 1
            plan = {"operation": "rows", "column": child, "filters": [], "split": [e.id], "year": 0, "month": 0, "top": 0, "per": ""}
            try:
                result = engine.calculate(plan, w.USER)
            except Exception as error:  # noqa: BLE001
                why.append(f"{e.id} {type(error).__name__}: {error}"[:200])
                continue
            if not result.answer.message_id:
                return True, e.id
            why.append(f"{e.id} {result.answer.message_id}")
    return False, "; ".join(why) or "parent has no column in the catalogue"


def reason_of(detail: str) -> str:
    """Why no question got through, the most telling refusal first."""
    for code, name in (("TWO-WAYS", "two ways (admin picks one)"), ("MSG-GRD-05", "another link on the way is not confirmed"),
                       ("MSG-SEM-02", "check of a long list took too long"), ("MSG-SEM-01", "check of a long list failed"),
                       ("PROTECTED", "names protected"), ("TOO-FEW", "groups too small")):
        if code in detail:
            return name
    return "no column to group by" if "REFUSE-GROUP" in detail or "no column" in detail else "other"


def closed(build, snap, parent: str) -> list[str]:
    """Text columns of the parent table no question may group by: whether one Yes of the admin opens them, or nothing does."""
    table = next((t for t in snap.tables if t.name.casefold() == parent), None)
    offered = {p.column.casefold(): p for p in gm.list_proposals(build) if p.table.split(".")[-1].casefold() == parent}
    out = []
    for c in table.columns if table else ():
        if not any(x in c.type_name.upper() for x in ("CHAR", "TEXT", "CLOB")):
            continue
        p = offered.get(c.name.casefold())
        names = next((q for q in offered.values() if q.kind == gm.P_NAMES), None)
        out.append(f"{c.name}: scan={c.sensitive_reason if c.sensitive else 'open'}"
                   f" page={p.kind + '/' + ','.join(p.allowed) if p else ('names card' if names else 'none')}")
    return out


def evidence(db: Path, tmp: Path):
    ext = tmp / "empty.db"
    sqlite3.connect(ext).close()
    g2 = types.SimpleNamespace(main_path=db, ext_path=ext, ext_alias="ext")
    cfg = _cfg()
    snap = _sqlite_scan(g2, cfg)
    return _propose(g2, cfg, snap=snap)


def not_looked(snap, child: str, column: str, parent: str, target: str) -> str:
    tables = {t.name.casefold(): t for t in snap.tables}
    ends = []
    for table, name in ((child, column), (parent, target)):
        t = tables.get(table)
        c = next((c for c in t.columns if c.name.casefold() == name), None) if t else None
        if c is None:
            return f"{table}.{name}: not scanned"
        ends.append(f"{table}.{name} type={c.type_name} hidden={c.sensitive_reason if c.sensitive else ''}"
                    f"{' unreadable' if c.unreadable else ''}{' not_comparable' if c.not_comparable else ''}"
                    f"{' unchecked' if not c.checked else ''}")
    return "; ".join(ends)


def classify(world, auth, snap, edges, wanted) -> tuple[list[dict], list[str]]:
    """Every true link and every usable link that is not true, as the answer model is now."""
    build = world.model()
    engine = world.engine(auth)
    catalogue = engine.catalogue_now()
    states = {key_of(s.child, s.child_column, s.parent, s.parent_column): s for s in build.link_states if s.child_column}
    hidden = {(s.child.split(".")[-1].casefold(), s.parent.split(".")[-1].casefold()): s
              for s in build.link_states if not s.child_column}
    links = {key_of(k.child_table, k.child_column, k.parent_table, k.parent_column): k for k in build.model.links}
    one_click = {s.subject for s in am.recommended_links(build.link_states)} | {s.subject for s in am.listed_links(build.link_states)}
    rows = []
    for key, source in sorted(wanted.items()):
        edge, state, link = edges.get(key), states.get(key), links.get(key)
        if state is None and link is not None and not link.accepted:
            state = hidden.get((key[0], key[2]))
        flags = sorted(set(edge.corroboration_flags)) if edge else []
        row = {"link": "%s.%s>%s.%s" % key, "source": source, "flags": flags,
               "trust": edge.trust_level if edge else "", "share": round(edge.inclusion, 3) if edge and edge.inclusion is not None else None}
        if link is not None and link.accepted and not (link.found and not link.proven):
            ok, detail = ask(engine, catalogue, link.child_table, link.parent_table)
            why = "private" if link.private else "proven" if link.found else "declared or confirmed"
            row.update(state="usable" if ok else "no_question", why=why, detail=detail)
            if not ok:
                row.update(reason="private (hidden key column)" if link.private else reason_of(detail),
                           closed=closed(build, snap, key[2]))
        elif state is not None and state.can_accept and state.state in (am.L_WAITING, am.L_UNCONFIRMED) and state.why not in am.WEAK:
            row.update(state="proposed", why=state.why + (" one-click" if state.subject in one_click else " single"))
        elif edge is not None or state is not None:
            why = (state.why + (" not-askable" if not state.can_accept else " folded")) if state is not None else "no state"
            row.update(state="kept_out", why=why, dropped=bool(edge and edge.dropped), detail=not_looked(snap, *key))
        else:
            row.update(state="not_looked", why=not_looked(snap, *key))
        rows.append(row)
    # the way back through a pure link table (one row at most per key) is the app's own, not a link of the database
    extra = sorted("%s.%s>%s.%s" % k for k, x in links.items()
                   if x.accepted and not (x.found and not x.proven) and k not in wanted
                   and (k[2], k[3], k[0], k[1]) not in wanted)
    return rows, extra


def why_refused() -> None:
    """A Build refused at publishing says nothing: print how large the capture was."""
    original = kr.RefreshCoordinator._validate_capture  # noqa: SLF001

    def checked(cap, **limits):
        ok = original(cap, **limits)
        if not ok:
            kinds = collections.Counter(r.kind for page in cap.pages for r in page.records)
            print("REFUSED capture: pages", len(cap.pages), "records", sum(kinds.values()), dict(kinds), limits.get("max_pages"),
                  limits.get("max_records"), flush=True)
        return ok

    kr.RefreshCoordinator._validate_capture = staticmethod(checked)  # noqa: SLF001


def one(name: str, tmp: Path) -> dict:
    db = database(name, tmp).resolve()
    wanted = truth(db, name)
    started = time.monotonic()
    world, auth = w.start(db)
    seconds = round(time.monotonic() - started, 1)
    snap, ev = evidence(db, tmp)
    edges = {key_of(e.from_table, e.from_cols[0], e.to_table, e.to_cols[0]): e for e in ev.edges if len(e.from_cols) == 1}
    rows, extra = classify(world, auth, snap, edges, wanted)
    w.say_yes_to_name_cards(world)
    w.confirm(world, everything=False)  # "use the recommended choices": the one common Yes
    after, extra_after = classify(world, auth, snap, edges, wanted)
    for row, then in zip(rows, after):
        row.update(after=then["state"], after_why=then["why"], after_detail=then.get("detail", ""),
                   after_reason=then.get("reason", ""), after_closed=then.get("closed", []))
    tables = len(world.model().model.tables)
    world.close()
    return {"database": name, "build_seconds": seconds, "tables": tables, "true_links": len(wanted),
            "counts": dict(collections.Counter(r["state"] for r in rows)),
            "after_yes": dict(collections.Counter(r["after"] for r in rows)), "extra": extra, "extra_after_yes": extra_after,
            "no_question_reasons": dict(collections.Counter(r["after_reason"] for r in rows if r["after"] == "no_question")),
            "counter": ev.candidate_counts, "links": rows}


def main(out: str, names: list[str]) -> None:
    target = Path(out).resolve()
    target.mkdir(parents=True, exist_ok=True)
    why_refused()
    for name in names:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                report = one(name, Path(tmp))
            except Exception as error:  # noqa: BLE001 - one database must not stop the others
                import traceback

                traceback.print_exc()
                report = {"database": name, "error": f"{type(error).__name__}: {error}"[:600]}
        (target / f"{name}.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
        print("LINKS", name, json.dumps({k: v for k, v in report.items() if k not in ("links", "counter")}), flush=True)
        for r in report.get("links", []):
            if r["after"] != "usable" and name != "table300" or r["state"] != "usable" and name != "table300":
                print("  ", r["state"], "->", r["after"], r["link"], r["source"], r["why"], "|", r.get("detail", ""), "|",
                      r["after_why"], r["after_detail"], ",".join(r["flags"]), flush=True)
        groups = collections.Counter((r["state"], r["after"], r["why"] if r["state"] != "not_looked" else "", ",".join(r["flags"]))
                                     for r in report.get("links", []))
        for key, count in groups.most_common():
            print("  GROUP", count, *key, flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
