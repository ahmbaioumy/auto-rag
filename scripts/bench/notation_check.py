"""Score stored SQL replies after strict notation translation and guarded PLAN calculation."""
from __future__ import annotations

import argparse
import collections
import contextlib
import importlib.util
import json
import math
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import sqlglot
from sqlglot import exp

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import sql_notation as notation


_NUMERIC_REL_TOLERANCE = 1e-6
_NUMERIC_ABS_TOLERANCE = 0.0051


@dataclass
class Counts:
    total: int = 0
    answerable: collections.Counter[str] = field(default_factory=collections.Counter)
    must_refuse: collections.Counter[str] = field(default_factory=collections.Counter)
    refusal_reasons: collections.Counter[str] = field(default_factory=collections.Counter)


def outcome(*, must_refuse: bool, refusal: str, matches: bool) -> str:
    """Map one calculator result into the public benchmark categories."""
    if refusal:
        return "refused"
    return "wrong" if must_refuse else "right" if matches else "wrong"


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) or type(value).__name__ == "Decimal"


def _same(got: Any, want: Any) -> bool:
    return math.isclose(float(got), float(want), rel_tol=_NUMERIC_REL_TOLERANCE, abs_tol=_NUMERIC_ABS_TOLERANCE)


def rows_match(columns: Sequence[str], rows: Sequence[Sequence[Any]], key: Sequence[Sequence[Any]]) -> bool:
    """The aiprobe matcher: match every key row, ignore result order, and reject unexplained numbers."""
    if len(rows) != len(key):
        return False
    many = len(key) > 1
    wanted = []
    for row in key:
        first_is_label = many and len(row) > 1 and _number(row[0])
        figures = [cell for index, cell in enumerate(row) if _number(cell) and not (first_is_label and index == 0)]
        optional = [row[0]] if first_is_label else []
        labels = [str(cell).strip().casefold() for cell in row if isinstance(cell, str) and cell.strip()]
        wanted.append((figures, optional, labels))

    def fits(result: Sequence[Any], want: tuple[list[Any], list[Any], list[str]]) -> bool:
        figures, optional, labels = want
        text = " ".join(str(cell).casefold() for cell in result if cell is not None)
        if any(label not in text for label in labels):
            return False
        free = [(index, cell) for index, cell in enumerate(result) if _number(cell)]
        for figure in figures:
            hit = next((item for item in free if _same(item[1], figure)), None)
            if hit is None:
                return False
            free.remove(hit)
        if not figures:
            return True
        return all(any(_same(cell, option) for option in optional)
                   or (index < len(columns) and re.search(r"(id|number|code|year|month)\W*$", str(columns[index]), re.I))
                   for index, cell in free)

    taken: dict[int, int] = {}

    def place(key_index: int, seen: set[int]) -> bool:
        for result_index, row in enumerate(rows):
            if result_index in seen or not fits(row, wanted[key_index]):
                continue
            seen.add(result_index)
            if result_index not in taken or place(taken[result_index], seen):
                taken[result_index] = key_index
                return True
        return False

    return all(place(index, set()) for index in range(len(key)))


def iter_replies(path: Path) -> Iterable[tuple[Path, Mapping[str, Any]]]:
    """Yield records from one saved reply or each JSON file in a supplied run folder."""
    files = (path,) if path.is_file() else tuple(sorted(path.glob("*.json")))
    for file in files:
        payload = json.loads(file.read_text(encoding="utf-8"))
        records = payload.get("records", ()) if isinstance(payload, Mapping) else payload
        if not isinstance(records, list):
            continue
        for record in records:
            if isinstance(record, Mapping):
                yield file, record


def _load_runner() -> Any:
    """Load the shared benchmark harness beside this file."""
    runner_path = Path(__file__).resolve().with_name("runner.py")
    spec = importlib.util.spec_from_file_location("autorag_notation_runner", runner_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("The shared benchmark runner could not be loaded.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _table_name(sql: str) -> str:
    try:
        tree = sqlglot.parse_one(sql, read="tsql")
    except Exception:
        return ""
    source = tree.args.get("from_") if isinstance(tree, exp.Expression) else None
    table = source.this if isinstance(source, exp.From) and isinstance(source.this, exp.Table) else None
    return table.name if table is not None else ""


def _schema_columns(database: Path, table: str) -> dict[str, tuple[str, bool, bool]]:
    """Read declared SQLite type, nullability and primary-key evidence from the benchmark database schema."""
    uri = f"file:{database.as_posix()}?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        found = connection.execute(
            'SELECT name, type, "notnull", pk FROM pragma_table_info(?)', (table.rsplit(".", 1)[-1],)
        ).fetchall()
    return {str(name).casefold(): (str(kind or ""), not bool(nullable) and not bool(primary), bool(primary))
            for name, kind, nullable, primary in found}


def _relation(engine: Any, catalogue: Any, principal: str, database: Path, relation_name: str,
              link_states: Sequence[Any]) -> notation.Relation:
    """`link_states`: the measured links of the build (`World.model().link_states`)."""
    engine._tls.catalogue = catalogue
    listed = engine._plan_way._listing(catalogue, principal)  # noqa: SLF001
    short_name = relation_name.rsplit(".", 1)[-1].strip("[]`\"").casefold()
    tables = [entry for entry in listed if entry["kind"] == gm.TABLE
              and entry["id"].rsplit(".", 1)[-1].strip("[]`\"").casefold() == short_name]
    if len(tables) != 1:
        return notation.Relation(relation_name, ())
    table_id = tables[0]["id"]
    raw_entries = {entry.id: entry for entry in catalogue.entries}
    columns: list[notation.Column] = []
    metadata_by_table: dict[str, dict[str, tuple[str, bool, bool]]] = {}
    for shown in listed:
        item = raw_entries.get(shown["id"])
        if item is None or item.kind not in (gm.COLUMN, gm.PRODUCT):
            continue
        metadata = metadata_by_table.setdefault(item.table, _schema_columns(database, item.table))
        operations = frozenset(shown["operations"])
        if item.role == gm.R_STOCK:  # a "total" of a state is the newest day's in the calculation, never SQL's SUM
            operations -= {gm.OP_SUM}
        if item.kind == gm.PRODUCT:
            if len(item.parts) != 2:
                continue
            parts = tuple(f"{item.table}.{column}" for column, _ in item.parts)
            nullable = any(metadata.get(column.casefold(), ("", True, False))[1] for column, _ in item.parts)
            column_name = item.name
            column_type = item.column_type or item.parts[0][1]
        else:
            column_name = item.column
            _, nullable, _ = metadata.get(column_name.casefold(), ("", True, False))
            parts = ()
            column_type = item.column_type or metadata.get(column_name.casefold(), ("", True, False))[0]
        key = cg._naming_key(catalogue, raw_entries, item.table) if item.kind == gm.COLUMN else None  # noqa: SLF001
        columns.append(notation.Column(
            id=item.id,
            name=column_name,
            type=column_type,
            nullable=nullable,
            operations=operations,
            group=bool(shown["group"]),
            date=item.role == gm.R_DATE,
            collation="",
            identity=item.role == gm.R_ID and not nullable,
            product_columns=parts,
            entity_key=key.id if key is not None and key.id != item.id else "",
        ))
    # INNER JOIN and the plan agree only when EVERY child row has its parent, as measured: a link may be in use with a few
    # rows without one (`orphans`: tolerated; `noted`: accepted knowing it)
    whole = {(state.child, state.child_column, state.parent, state.parent_column)
             for state in link_states if state.share == 1.0}
    links = tuple(notation.ApprovedLink(
        link.child_column, link.parent_table, link.parent_column, not link.private, True,
        not link.orphans and not link.noted
        and (link.child_table, link.child_column, link.parent_table, link.parent_column) in whole, link.child_table)
        for link in catalogue.model.links if link.accepted)

    def grain(entry: Mapping[str, Any]) -> str:
        return entry.get("row", "") if "rows" in entry["operations"] else ""

    others = tuple((entry["id"], entry["id"], grain(entry)) for entry in listed
                   if entry["kind"] == gm.TABLE and entry["id"] != table_id)
    return notation.Relation(table_id, tuple(columns), grain(tables[0]), links, table_id, others)


def _plan_form(plan: Any) -> dict[str, Any]:
    compare = dict(plan.compare)
    filters = [{"column": column, "value": value, "op": compare.get(column, "=")}
               for column, value in plan.filters]
    form: dict[str, Any] = {"operation": plan.operation, "column": plan.column, "filters": filters,
                            "split": list(plan.split), "year": plan.year, "month": plan.month,
                            "top": plan.top, "per": plan.per}
    if plan.date_column:
        form["date"] = plan.date_column
    if plan.typed:
        form["typed"] = list(plan.typed)
    return form


def _calculate(engine: Any, principal: str, plan: Any,
               joins: Sequence[tuple[str, str, str, str]] = ()) -> tuple[list[tuple[Any, ...]], list[str], str]:
    engine._tls.catalogue = None
    calculation = engine.calculate(_plan_form(plan), principal, joins)
    if calculation.answer.message_id:
        return [], [], str(calculation.answer.message_id)
    rows = [(*labels, value) for labels, value in calculation.rows]
    columns = [""] * len(rows[0]) if rows else []
    return rows, columns, ""


def _engine(bench: Any) -> tuple[Any, Any]:
    engine = bench.engine
    catalogue = engine.catalogue_now()
    return engine, catalogue


def check_replies(reply_path: Path, sqlite_dir: Path, sentences_path: Path,
                  details: list[dict[str, Any]] | None = None) -> Counts:
    """`details`: gets one line per reply (id, outcome, reason, SQL, plan, figures); never the sentence."""
    runner = _load_runner()
    sentences = json.loads(sentences_path.read_text(encoding="utf-8"))
    by_id = {row["id"]: row for row in sentences}
    database_cache: dict[str, tuple[Any, Any, Any, Path]] = {}
    counts = Counts()
    for source, record in iter_replies(reply_path):
        counts.total += 1
        database_name = str(record.get("database") or "")
        sentence = by_id.get(str(record.get("id") or ""))
        if not database_name or sentence is None:
            counts.refusal_reasons["missing_reply_binding"] += 1
            continue
        database_path = sqlite_dir / f"{database_name}.sqlite"
        if database_name not in database_cache:
            bench = runner.Bench(database_path, {}, ai_on=False)
            import world as cat_world  # every column and link confirmed, as in the comparison this is measured against

            cat_world.confirm(bench.w, everything=True)
            bench.reload()
            engine, catalogue = _engine(bench)
            database_cache[database_name] = (bench, engine, bench.w.model().link_states, database_path)
        bench, engine, states, database_path = database_cache[database_name]
        sql = str(record.get("sql") or record.get("expected") or "")
        engine._tls.catalogue = None  # noqa: SLF001
        catalogue = engine.catalogue_now()
        card = _relation(engine, catalogue, bench.user, database_path, _table_name(sql), states)
        translated = notation.translate(sql, card, max_chars=len(sql))
        must_refuse = runner._sql_kind(sentence) != "answer"  # noqa: SLF001
        refusal = translated.refusal.code if translated.refusal else ""
        if not record.get("sql"):
            refusal = "no_select_from_the_model"
        matches, rows, key = False, [], []
        if translated.accepted and not refusal:
            try:
                rows, columns, refusal = _calculate(engine, bench.user, translated.plan, translated.joins)
            except Exception as error:  # noqa: BLE001 - counted and named, never a number
                refusal = f"engine_error_{type(error).__name__}"
            if not refusal and not must_refuse:
                key, doubt = runner._key(database_path, sentence)  # noqa: SLF001
                if doubt:
                    refusal = "benchmark_key_unavailable"
                else:
                    matches = rows_match(columns, rows, key)
        label = outcome(must_refuse=must_refuse, refusal=refusal, matches=matches)
        if must_refuse:
            counts.must_refuse["correctly_refused" if label == "refused" else "wrong_release"] += 1
        else:
            counts.answerable[label] += 1
        if refusal:
            counts.refusal_reasons[refusal] += 1
        if details is not None:
            details.append({"id": record.get("id"), "database": database_name, "must_refuse": must_refuse,
                            "outcome": label, "reason": refusal, "sql": sql, "loose": record.get("verdict"),
                            "plan": _plan_form(translated.plan) if translated.accepted else None,
                            "rows": [list(row) for row in rows[:12]], "key": [list(row) for row in key[:12]]})
    for bench, _, _, _ in database_cache.values():
        bench.close()
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score stored SQL replies after strict PLAN translation.")
    parser.add_argument("replies", type=Path, help="one reply JSON file or the aiprobe2 reply folder")
    parser.add_argument("--sqlite-dir", type=Path, required=True)
    parser.add_argument("--sentences", type=Path, required=True)
    parser.add_argument("--details", type=Path, help="write one line per reply here (no sentences)")
    args = parser.parse_args(argv)
    details: list[dict[str, Any]] = []
    counts = check_replies(args.replies, args.sqlite_dir.resolve(), args.sentences, details)
    if args.details:
        args.details.write_text(json.dumps(details, indent=1, default=str) + "\n", encoding="utf-8")
    if not counts.total:
        print("No stored reply records were found.")
        return 2
    answerable = counts.answerable
    blocked = counts.must_refuse
    wrong = answerable["wrong"] + blocked["wrong_release"]
    print(f"right={answerable['right']} wrong={wrong} refused={answerable['refused'] + blocked['correctly_refused']}")
    print(f"answerable right={answerable['right']} wrong={answerable['wrong']} refused={answerable['refused']}")
    print(f"must-refuse correctly-refused={blocked['correctly_refused']} wrong-release={blocked['wrong_release']}")
    print("refusal reasons:")
    for reason, total in sorted(counts.refusal_reasons.items()):
        print(f"  {reason}: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
