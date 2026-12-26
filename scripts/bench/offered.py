"""No model: is the right reading AMONG the closed candidates? Per slot (against the key SQL) and complete (some choice of
the offered candidates calculates the key's number through the guarded calculator)."""
from __future__ import annotations

import itertools
import re
import time
from typing import Any

import judge


def gold(sql: str) -> dict[str, Any]:
    """What the key asks for, slot by slot; `other`: a condition no filter or period can say."""
    import sqlglot
    from sqlglot import exp
    tree = sqlglot.parse_one(sql, read="sqlite")
    names = {t.name.casefold() for t in tree.find_all(exp.Table)}
    filters, periods, other = [], [], []
    for where in tree.find_all(exp.Where):
        for part in list(where.this.flatten()) if isinstance(where.this, exp.And) else [where.this]:
            text = part.sql(dialect="sqlite")
            stamp = re.match(r"STRFTIME\('(%Y(?:-%m)?)', ([\w.`\"]+)(?:, [^)]*)?\) (?:=|IN) (.+)$", text, re.I) \
                or re.match(r"STRFTIME\(([\w.`\"]+), '(%Y(?:-%m)?)'\) (?:=|IN) (.+)$", text, re.I)
            if isinstance(part, exp.EQ) and isinstance(part.this, exp.Column) and isinstance(part.expression, exp.Literal):
                filters.append((part.this.name.casefold(), str(part.expression.this).casefold()))
                continue
            found = re.findall(r"'((?:19|20)\d\d)(?:-(\d\d))?'", text)
            columns = [c.name.casefold() for c in part.find_all(exp.Column)]
            if found and columns and ("%Y" in text) and isinstance(part, (exp.EQ, exp.In)):
                periods.append((columns[0], [(int(y), int(m or 0)) for y, m in found]))
                continue
            other.append(text)
    group = [c.name.casefold() for g in tree.find_all(exp.Group) for c in g.find_all(exp.Column)]
    limit = tree.args.get("limit")
    aggregates = []
    for node in tree.find_all(exp.AggFunc):
        column = [c.name.casefold() for c in node.find_all(exp.Column)]
        kind = ("different" if node.find(exp.Distinct) else "rows") if isinstance(node, exp.Count) else \
            {exp.Sum: "sum", exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}.get(type(node), "?")
        aggregates.append((kind, column))
    return {"filters": filters, "periods": periods, "other": other, "group": group, "tables": names,
            "top": int(limit.expression.this) if limit else 0, "aggregates": aggregates}


def _measure_fits(payload: dict[str, Any], key: dict[str, Any]) -> bool:
    operation, column = payload["operation"], payload["column"].casefold()
    for kind, columns in key["aggregates"] or [("?", [])]:
        if operation != kind:
            continue
        if kind == "rows" and column.split(".")[-1] in key["tables"]:
            return True
        if columns and all(re.search(rf"(?<![a-z]){re.escape(c)}(?![a-z])", column) for c in columns):
            return True
    return False


def one(engine: Any, way: Any, user: str, row: dict[str, Any], key_rows: list[Any], most: dict[str, int]) -> dict[str, Any]:
    from autorag.engine import read_candidates as rc

    began = time.monotonic()
    engine._tls.catalogue = None  # noqa: SLF001
    engine._tls.catalogue = engine.catalogue_now()  # noqa: SLF001
    engine._tls.ask_members = None  # noqa: SLF001
    question, view = way.offered_view(row["sentence"], user)
    offered, cut = rc.candidates(question, view, engine._wall().date(), most)  # noqa: SLF001
    seconds = round(time.monotonic() - began, 2)
    by = {slot: [c for c in offered if c["slot"] == slot] for slot in ("measure", "filter", "time", "group", "order")}
    record: dict[str, Any] = {"id": row["id"], "sentence": row["sentence"], "seconds": seconds, "cut": cut,
                              "count": {s: len(v) for s, v in by.items()}, "offered": [c["text"] for c in offered]}
    record["columns"] = [(e["id"], e["role"], bool(e["group"])) for e in view["entries"]]
    record["members"] = {c: sorted({v for d, v in view["members"] if d == c})[:6] for c, _ in view["members"]}
    record["values"] = view["values"]
    key = gold(str(row.get("sql") or row.get("expected")))
    record["other_condition"] = key["other"]
    filters = [[c for c in by["filter"] if (c["payload"]["column"].split(".")[-1].casefold(),
                                           c["payload"]["value"].casefold()) == wanted] for wanted in key["filters"]]
    times = [c for c in by["time"] for column, when in key["periods"] if len(when) == 1
             and c["payload"]["date_column"].split(".")[-1].casefold() == column
             and int(c["payload"]["from"][:4]) == when[0][0]
             and (not when[0][1] or int(c["payload"]["from"][5:7]) == when[0][1])]
    groups = [[c for c in by["group"] if c["payload"].get("column", "").split(".")[-1].casefold() == g] for g in key["group"]]
    record["slots"] = {"measure": any(_measure_fits(c["payload"], key) for c in by["measure"]),
                       "filter": all(filters), "time": bool(times) if key["periods"] else True,
                       "group": bool(by["group"]) if key["group"] and key["top"] else True,
                       "order": bool(by["order"]) if key["top"] else True, "expressible": not key["other"]}
    record["complete"] = None
    group_sets = [[]] if not by["group"] or not (key["top"] or key["group"]) else [[g["id"]] for g in by["group"]]
    order = by["order"][0]["id"] if key["top"] and by["order"] else "none"
    filter_sets = [list(dict.fromkeys(c["id"] for c in pick)) for pick in itertools.product(*filters)][:8] \
        if all(filters) else []
    tries = 0
    for measure, when, picked, grouped in itertools.product(by["measure"], times or [None], filter_sets, group_sets):
        if record["complete"] or tries >= 120 or key["periods"] and not times:
            break
        try:
            form = rc.expand({"filters": picked, "time": when["id"] if when else "none", "measure": measure["id"],
                              "groups": grouped, "order": order if grouped else "none", "unresolved": []}, offered)
        except ValueError:
            continue
        tries += 1
        engine._tls.catalogue = None  # noqa: SLF001
        answer = engine.calculate(form, user).answer
        if answer.message_id is None:
            text = str(answer.text or "")
            if judge._reply_matches({}, {"text": text, "visible": text}, key_rows):  # noqa: SLF001
                record["complete"] = form
    engine._tls.catalogue = None  # noqa: SLF001
    record["tries"] = tries
    return record


def figures(records: list[dict[str, Any]]) -> str:
    n = len(records)
    slots = {s: sum(r["slots"][s] for r in records) for s in ("measure", "filter", "time", "group", "order", "expressible")}
    sizes = sorted(sum(r["count"].values()) for r in records)
    complete = [r["id"] for r in records if r["complete"]]
    cut = sum(bool(r["cut"]) for r in records)
    lines = [f"OFFERED {len(complete)} of {n} complete | per slot " + " ".join(f"{k}={v}" for k, v in slots.items())
             + f" | candidates per question median={sizes[n // 2] if n else 0} max={sizes[-1] if n else 0} | cut in {cut}"
             + f" | seconds max={max((r['seconds'] for r in records), default=0)}", "complete: " + " ".join(complete)]
    for r in records:
        if not r["complete"]:
            missing = [k for k, v in r["slots"].items() if not v]
            lines.append(f"  {r['id']} missing={missing} other={r['other_condition'][:2]} n={sum(r['count'].values())} | {r['sentence']}")
    return "\n".join(lines)
