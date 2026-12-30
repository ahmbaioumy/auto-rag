"""Does the one table account for every source row and every sum, and what the admin can read about it.

source = accepted + replaced + rejected + left out, per table and in total. The sums of the final table are read from the
table itself and compared with the sums of all converted rows minus the replaced and the rejected ones. Where a column came
over with a plain factor, the source column is summed again from the copy, on a path of its own.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation
from pathlib import Path

from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import register_exact_sum
from autorag.engine.execution_map import ApprovedMap, read_readiness, text
from autorag.engine.mapped_relation import copy_layout, quote

_EXACT = Context(prec=100)


@dataclass(frozen=True)
class Reconciliation:
    ok: bool
    tables: tuple[tuple[str, int, int, int, int, int], ...]  # table, source, accepted, replaced, rejected, left out
    totals: tuple[int, int, int, int, int]
    sums: tuple[tuple[str, str, str, str, str], ...]  # column, all converted, replaced, rejected, in the table
    in_more_than_one_source: int
    failures: tuple[str, ...]
    report: str


def _decimal(value: object) -> Decimal:
    return Decimal(0) if value is None else _EXACT.create_decimal(str(value))


def reconcile(copy_path: str | Path, approved: ApprovedMap, *, service: ConfigService | None = None) -> Reconciliation:
    service = service or ConfigService()
    group = approved.map.group
    failures: list[str] = []

    def fail(key: str, **values: object) -> None:
        failures.append(text(service, key, **values))

    with closing(sqlite3.connect(f"{Path(copy_path).resolve().as_uri()}?mode=ro", uri=True)) as db:
        register_exact_sum(db)
        name, map_hash, rows, _namespace = db.execute(
            "SELECT table_name,map_hash,rows,identity_namespace FROM topic_tables WHERE group_id=?", (group.id,)).fetchone()
        if map_hash != approved.map.hash:
            fail("other_map")
        tables = tuple(db.execute("SELECT table_id,source,accepted,superseded,rejected,left_out FROM topic_counts WHERE "
                                  "group_id=? ORDER BY table_id", (group.id,)).fetchall())
        in_table = dict(db.execute(f"SELECT source_table,COUNT(*) FROM {quote(name)} GROUP BY source_table"))
        stored = dict(db.execute("SELECT table_id,rows FROM copy_tables"))
        approved_members = {m.table_id for m in group.members if m.state == "approved"}
        for table_id, source, accepted, replaced, rejected, left in tables:
            if source != accepted + replaced + rejected + left or source != stored.get(table_id, 0) or left < 0:
                fail("rows_not_accounted", table=table_id)
            if in_table.get(table_id, 0) != accepted:
                fail("rows_not_in_table", table=table_id, accepted=accepted, found=in_table.get(table_id, 0))
            if table_id in approved_members and left:
                fail("rows_not_accounted", table=table_id)
        totals = tuple(sum(row[i] for row in tables) for i in range(1, 6))
        if totals[1] != rows or sum(in_table.values()) != rows:
            fail("rows_not_in_table", table=name, accepted=totals[1], found=sum(in_table.values()))

        columns: dict[str, tuple[str, int]] = {}  # column id -> (name, places a stored whole number is shifted by)
        for column_id, column_name, sql_type, places in db.execute(
                "SELECT column_id,name,sql_type,scale FROM topic_columns WHERE group_id=?", (group.id,)):
            columns[column_id] = (column_name, places if sql_type == "INTEGER" else 0)
        parts: dict[str, list[Decimal]] = {}
        final: dict[str, dict[str, Decimal]] = {}
        converted: dict[tuple[str, str], Decimal] = {}
        for table_id, column_id, accepted, replaced, rejected in db.execute(
                "SELECT table_id,column_id,accepted,superseded,rejected FROM topic_sums WHERE group_id=?", (group.id,)):
            if column_id not in final:
                final[column_id] = {table: _decimal(total).scaleb(-columns[column_id][1], _EXACT) for table, total in db.execute(
                    f"SELECT source_table,exact_sum({quote(columns[column_id][0])}) FROM {quote(name)} GROUP BY source_table")}
            if final[column_id].get(table_id, Decimal(0)) != _decimal(accepted):
                fail("sum_differs", column=columns[column_id][0], table=table_id)
            total = parts.setdefault(column_id, [Decimal(0)] * 3)
            for i, value in enumerate((accepted, replaced, rejected)):
                total[i] = _EXACT.add(total[i], _decimal(value))
            converted[(table_id, column_id)] = _EXACT.add(_EXACT.add(_decimal(accepted), _decimal(replaced)),
                                                          _decimal(rejected))

        layout = copy_layout(db)
        for mapping in group.mappings:  # the source column again, straight from the copy
            key = (mapping.table_id, mapping.canonical_column_id)
            place = layout.get(mapping.table_id, {}).get(mapping.source_column_id)
            # a mapping that was not approved puts nothing into the table (mapped_relation), so there is nothing to compare
            if key not in converted or place is None or mapping.codes or mapping.decision.state != "approved":
                continue
            physical, short, storage, scale = place
            if sum(m.table_id == key[0] and m.canonical_column_id == key[1] for m in group.mappings) > 1:
                continue
            try:
                raw, count = db.execute(f"SELECT exact_sum({short}),COUNT({short}) FROM {physical}").fetchone()
                raw = _decimal(raw)
            except (sqlite3.OperationalError, InvalidOperation):
                continue  # a value that is no number: it stands in the exceptions
            if storage == "scaled_integer":
                raw = raw.scaleb(-(scale or 0), _EXACT)
            expected = _EXACT.add(_EXACT.multiply(raw, Decimal(mapping.scale)),
                                  _EXACT.multiply(Decimal(mapping.offset), Decimal(count)))
            got = converted[key]
            exceptions = db.execute("SELECT COUNT(*) FROM copy_exceptions WHERE table_id=? AND column_id=?", key).fetchone()[0]
            if not exceptions and storage != "float64" and expected != got:
                fail("sum_differs", column=columns[key[1]][0], table=key[0])
            elif not exceptions and storage == "float64" and abs(expected - got) > Decimal("1e-6"):
                fail("sum_differs", column=columns[key[1]][0], table=key[0])

        identity = [columns[i][0] for i in group.identity.canonical_key_ids if i in columns]
        shared = 0
        if identity:
            keys = ",".join(quote(n) for n in identity)
            sources = {m.table_id: m.source_id for m in group.members}
            db.execute("CREATE TEMP TABLE of_source (table_id TEXT PRIMARY KEY,source_id TEXT)")
            db.executemany("INSERT INTO of_source VALUES(?,?)", list(sources.items()))
            shared = db.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {quote(name)} t JOIN of_source o ON "
                                f"o.table_id=t.source_table GROUP BY {keys} HAVING COUNT(DISTINCT o.source_id)>1)").fetchone()[0]
            by = keys if group.identity.namespace == "group" else f"o.source_id,{keys}"
            twice = db.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {quote(name)} t JOIN of_source o ON "
                               f"o.table_id=t.source_table GROUP BY {by} HAVING COUNT(*)>1)").fetchone()[0]
            if twice:
                fail("identity_repeats", count=twice, start="")
        ready = read_readiness(db, group.id)
        exceptions = db.execute("SELECT state,reason,COUNT(*) FROM copy_exceptions GROUP BY state,reason").fetchall()

    sums = tuple((columns[c][0], *(format(x, "f") for x in
                  (_EXACT.add(_EXACT.add(v[0], v[1]), v[2]), v[1], v[2], v[0]))) for c, v in sorted(parts.items()))
    lines = [f"Table {name}: {totals[0]} source rows = {totals[1]} accepted + {totals[2]} replaced + {totals[3]} rejected "
             f"+ {totals[4]} left out."]
    lines += [f"  {t}: {s} = {a} + {r} + {j} + {l}" for t, s, a, r, j, l in tables]
    lines += [f"Sum of {c}: all rows {a}, replaced {r}, rejected {j}, in the table {f}." for c, a, r, j, f in sums]
    lines.append(f"Identities that stand in more than one database: {shared} ({group.identity.namespace}-wide identity).")
    lines += [f"Exception: {state}, {reason}: {count} rows." for state, reason, count in exceptions]
    lines += [f"Blocked: {reason}" for reason in dict.fromkeys(block.reason for block in ready.blocks)]
    lines += [f"FAILED CHECK: {failure}" for failure in failures] or ["All counts and sums agree."]
    return Reconciliation(not failures, tables, totals, sums, shared, tuple(failures), "\n".join(lines))
