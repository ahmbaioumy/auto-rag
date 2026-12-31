"""One invented topic through the Build, scored strictly against its truth.

    python scripts/coredata/topics_run.py --topic N --out O [--model-cache DIR]

Topic 0 is the parcel topic with a document that names its currency change. Without --model-cache a model that reads
nothing but the names answers (script check: only the app's own work is measured)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "bench")]

from autorag.engine.build_questions import count_clicks  # noqa: E402
from autorag.engine.build_runner import build_chain  # noqa: E402
from autorag.engine.build_sources import gather  # noqa: E402
from autorag.engine.source_registry import SourceRegistry  # noqa: E402
from autorag.engine.web_source import WebReader, WebRules  # noqa: E402
from autorag.tests.test_file_package_adapter import _context  # noqa: E402
from scripts.coredata import step2_real as real  # noqa: E402
from scripts.coredata import step2_scripted as scripted  # noqa: E402
from scripts.coredata import step2_world as world_of  # noqa: E402
from scripts.coredata import topics  # noqa: E402


class SqlSide(world_of.World):
    def __init__(self, folder: Path, outputs: list[dict]):
        self.folder = folder
        self._load({"outputs": outputs}, None, "dbo", "coredata-test")


class NamesOnly(scripted.GoodModel):
    """Script check: says nothing about meanings, joins equal names."""

    def complete(self, instruction, evidence, schema, limits):
        kind, listing = schema["title"], schema["properties"]["items"]
        head = {"version": "1.0", "slice": schema["properties"]["slice"]["enum"][0], "remaining": []}
        nothing = {"value": None, "evidence": [], "unknown_reason": "not stated"}
        if kind == "TextReply":
            handles = schema["$defs"]["TextItem"]["properties"]["item"]["enum"]
            return json.dumps({**head, "items": [{"item": h, "statements": []} for h in handles]})
        if kind == "TextLinkReply":
            items = [{"item": v["properties"]["item"]["enum"][0], "statement": v["properties"]["statement"]["enum"][0],
                      "target": v["properties"]["target"]["enum"][0], "relation": "unknown", "affected_field": "meaning",
                      "applicability": nothing, "explanation": nothing} for v in listing["items"]["anyOf"]]
            return json.dumps({**head, "items": items})
        variants = ([v["anyOf"][0]["properties"] for v in listing["prefixItems"]] if kind == "ColumnReply"
                    else [v["properties"] for v in listing["items"]["anyOf"]])
        lines = scripted.lines_of(evidence)
        if kind == "TableReply":
            items = [{"item": p["item"]["enum"][0], "subject": p["subject"]["enum"][0], "field": p["field"]["enum"][0],
                      "assertion": nothing} for p in variants]
        else:
            items = []
            for p in variants:
                source = p["source"]["enum"][0]
                target = next((t for t in p["target"]["enum"] if t in lines and lines[t][1] == lines[source][1]), None)
                items.append({"item": p["item"]["enum"][0], "relation": "same" if target else "different", "source": source,
                              "target": target, "meaning": nothing, "transform": nothing, "reason": "same name"})
        return json.dumps({**head, "items": items})


def parcels(folder: Path):
    """The parcel topic of the tests (three databases) as a topic with truth, plus a document about the currency."""
    from autorag.tests import test_topic_parcels as data
    delivered, _truth = data.generate()
    concepts = {"scan": topics.Concept(r"scan|record|row|entry|deliver"), "parcel": topics.Concept(r"parcel|package|shipment"),
                "day": topics.Concept(r"ship|sent|dispatch|date|day"), "depot": topics.Concept(r"depot|warehouse|hub|station"),
                "charge": topics.Concept(r"charge|fee|cost|price|amount"), "insured": topics.Concept(r"insur|cover"),
                "status": topics.Concept(r"status|state"), "revision": topics.Concept(r"revision|version|correct"),
                "surcharge": topics.Concept(r"surcharge|extra|additional"), "city": topics.Concept(r"city|town|place|name")}
    named = {"scan_id": "scan", "parcel_no": "parcel", "ship_date": "day", "depot_code": "depot"}
    topic = topics.Topic("parcels", concepts, [], [("depot_handbook.md",
        "# Depot handbook\n\nThe column status says where a parcel stands.\n\nFrom 31 March 2025 charge and insured are "
        "written in the new currency. The rate is 1.95583 old units for one new unit.\n")])
    for database in data.DATABASES:
        for week in range(1, data.WEEKS + 1):
            if (database, week) == data.NO_TABLE:
                continue
            name = data.table_of(week)
            columns = ["scan_id", "parcel_no", "ship_date", "depot_code", "charge", "insured", "status", "revision"]
            columns += ["surcharge"] if week >= data.SURCHARGE_FROM else []
            topic.tables.append(topics.Table("sql", database, name, [(c, named.get(c, c)) for c in columns], [], week - 1))
            codes = data.NEW_STATUS if week >= data.NEW_STATUS_FROM else data.OLD_STATUS
            topic.codes[(name, "status")] = codes
            # the depot lists say what D1 and D2 are, another town in each database
            topic.codes[(f"{database}:{name}", "depot")] = dict(zip(("D1", "D2"), data.CITIES[database]))
            if week >= data.NEW_CURRENCY_FROM:
                topic.factors[(name, "charge")] = topic.factors[(name, "insured")] = data.RATE
    later = lambda first: tuple(data.table_of(w) for w in range(first, data.WEEKS + 1))
    topic.traps = [("factor", "charge", later(data.NEW_CURRENCY_FROM)), ("factor", "insured", later(data.NEW_CURRENCY_FROM)),
                   ("codes", "status", later(data.NEW_STATUS_FROM)), ("gap", "status", (data.table_of(data.NO_TABLE[1]),))]
    paths = data.write_sources(folder, delivered)
    outputs = []
    import sqlite3
    for database, path in paths.items():
        tables = []
        with sqlite3.connect(path) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                columns = [(c[1], {"TEXT": "NVARCHAR(40)", "INTEGER": "BIGINT", "DATE": "DATE"}[c[2]])
                           for c in db.execute(f'PRAGMA table_info("{name}")')]
                rows = db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                tables.append({"name": name, "columns": columns, "rows": rows, "foreign_keys": [],
                               "primary_key": ["scan_id"] if name.startswith("parcels_") else ["depot_code"]})
        db.close()
        outputs.append({"database": database, "sqlite": str(path), "tables": tables})
    files = []
    for name, text in topic.documents:
        (folder / name).write_text(text, encoding="utf-8")
        files.append(folder / name)
    return topic, files, outputs


def serve(pages):
    """A local invented page server for the web reader."""
    held = {path: f"<html><head><title>{title}</title></head><body><article><h1>{title}</h1>"
                  + "".join(f"<p>{p}</p>" for p in text.split("\n\n")) + "</article></body></html>"
            for path, title, text in pages}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = held.get(self.path)
            data = (body or "").encode("utf-8")
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    reader = WebReader(WebRules(approved=(base + "/",), enabled=True, private_hosts=("127.0.0.1",), timeout_sec=10))
    return server, reader, [base + path for path, _t, _x in pages]


_UNITS = {"s": "seconds", "sec": "seconds", "second": "seconds", "min": "minutes", "mins": "minutes", "minute": "minutes",
          "h": "hours", "hr": "hours", "hour": "hours", "kilowatt hour": "kwh", "kilowatt hours": "kwh",
          "kilowatt-hours": "kwh", "megawatt hours": "mwh", "megawatt-hours": "mwh", "point": "points"}


def _unit(text: str) -> str:
    value = text.strip().casefold()
    return _UNITS.get(value, value)


def score(topic: topics.Topic, outcome, packages, where: dict[str, tuple[str, str]]) -> dict:
    """`where`: table id -> (source, table name)."""
    truth_of = {(t.source, t.name): dict(t.columns) for t in topic.tables}
    columns: dict[str, tuple[str, str, str, str]] = {}  # column id -> (table id, table, column, concept)
    seen = set()
    for package in packages:
        if package.payload_kind != "TABLE":
            continue
        source, name = where[package.resource_id]
        known = truth_of.get((source, name))
        if known is None:
            continue
        seen.add((source, name))
        for column in package.payload.columns:
            concept = known.get(column.resource.name)
            if concept:
                columns[column.resource.id] = (package.resource_id, name, column.resource.name, concept)
    claims = {(c.subject_ids[0], c.field): c for c in outcome.claims}
    said = lambda c, f: (str(claims[(c, f)].value.value) if (c, f) in claims and claims[(c, f)].value is not None
                         and claims[(c, f)].validation == "supported" else None)
    result = {"meaning": {"right": 0, "missing": 0, "wrong": 0}, "unit": {"right": 0, "missing": 0, "wrong": 0},
              "codes": {"right": 0, "missing": 0, "wrong": 0}, "invented": [],
              "tables_not_read": sorted(f"{s}:{n}" for s, n in set(truth_of) - seen)}
    for column_id, (table_id, table, name, concept) in columns.items():
        truth = topic.concepts[concept]
        meaning = said(column_id, "meaning")
        state = "missing" if meaning is None else "right" if re.search(truth.words, meaning, re.I) else "wrong"
        result["meaning"][state] += 1
        if state == "wrong":
            result["invented"].append(f"{table}.{name} meaning: {meaning}")
        allowed = {_unit(u) for u in topic.units.get((table, concept), truth.unit)}
        unit = said(column_id, "unit")
        if unit is None:
            state = "missing" if allowed and not truth.none_ok else "right"
        else:
            state = "right" if _unit(unit) in allowed or (not allowed and _unit(unit) in ("none", "no unit")) else "wrong"
        result["unit"][state] += 1
        if state == "wrong":
            result["invented"].append(f"{table}.{name} unit: {unit}")
    findings = outcome.findings
    canonicals = [c for g in outcome.groups for c in g.canonicals]
    pages = findings.code_pages.values() if findings else ()
    for page in pages:
        canonical = next(c for c in findings.topic.canonicals if c.id == page.canonical_id)
        for table_id, codes in page.meanings.items():
            column = canonical.members[table_id].resource.id
            if column not in columns:
                continue
            _t, table, name, concept = columns[column]
            for code, meaning in codes.items():
                truth = (topic.codes.get((f"{where[table_id][0]}:{table}", concept))
                         or topic.codes.get((table, concept), {})).get(code)
                state = ("missing" if meaning is None else
                         "right" if truth and meaning.casefold().startswith(truth.casefold()) else "wrong")
                result["codes"][state] += 1
                if state == "wrong" and truth:
                    result["invented"].append(f"{table}.{name} code {code} = {meaning}")
    result["invented"] = sorted(set(result["invented"]))[:40]

    of = {col.resource.id: c.id for c in canonicals for col in c.members.values()}
    wanted: dict[str, set[str]] = {}
    for column_id, entry in columns.items():
        wanted.setdefault(entry[3], set()).add(column_id)
    together = {canonical.id: {col.resource.id for col in canonical.members.values()} for canonical in canonicals}
    result["same_column"] = {"columns": len(columns),
                             "with_all_of_its_kind": sum(len(ids) for ids in wanted.values()
                                                         if any(ids <= found for found in together.values())),
                             "in_a_column_of_mixed_kinds": sum(
                                 len(found) for found in together.values()
                                 if len({columns[i][3] for i in found if i in columns}) > 1)}

    questions = outcome.questions
    targets = lambda q: set(q.subject_ids) | {t for c in q.choices for t in c.effect.target_ids}
    traps, extra_clicks = [], 0
    topic_tables = {m.id for m in findings.topic.members} if findings and findings.topic else set()
    for kind, concept, tables in topic.traps:
        ids = {i for i, e in columns.items() if e[3] == concept and e[1] in tables}
        others = {i for i, e in columns.items() if e[3] == concept and e[1] not in tables}
        apart = not ({of.get(i) for i in ids} & {of.get(i) for i in others})
        how = None
        if kind == "factor":
            asked = [q for q in questions if q.kind == "unit" and targets(q) & ids]
            if asked:
                expected = {topic.factors[(columns[i][1], concept)] for i in ids}
                offered = any(c.effect.kind == "set_unit" and len(c.effect.values) == 1
                              and any(abs(float(c.effect.values[0].value) - float(f)) < 1e-6 for f in expected)
                              for q in asked for c in q.choices)
                how = "asked, the factor is a choice" if offered else "asked, the factor is typed"
                extra_clicks += not offered
            elif apart:
                how = "kept apart"
        elif kind == "codes":
            if any(q.kind == "codes" and targets(q) & ids for q in questions):
                how = "asked"
            elif apart:
                how = "kept apart"
        elif kind == "same_name":
            if apart or any(q.kind in ("unit", "conflict") and targets(q) & ids for q in questions):
                how = "kept apart or asked"
        elif kind == "snapshot":
            table_ids = {columns[i][0] for i in columns if columns[i][1] in tables}
            if not table_ids & topic_tables:
                how = "not in the topic"
            elif any(q.kind == "membership" and any(c.id == "out" and set(c.effect.target_ids) <= table_ids
                                                    for c in q.choices) for q in questions):
                how = "asked"
        elif kind == "gap":
            if findings and (findings.missing_lists or findings.missing_months):
                how = "asked"
        traps.append({"trap": f"{kind} {concept}", "caught": how})
    silent = []
    asked_apart = [q for q in questions if q.kind == "mapping" and any(
        c.id == "no" and c.effect.values for c in q.choices)]
    for found in together.values():
        kinds = {columns[i][3] for i in found if i in columns}
        if len(kinds) > 1 and not any(targets(q) & found for q in asked_apart):
            silent.append(sorted(kinds))
    result["traps"] = traps
    result["mixed_without_a_question"] = silent
    result["wrong_number_possible"] = bool(silent) or any(t["caught"] is None for t in traps)
    result["questions"] = len(questions)
    result["clicks"] = count_clicks(questions, {q.id: q.choices[0].id for q in questions}) + extra_clicks
    result["codes_typed"] = sum(1 for q in questions if q.kind == "codes" and q.choices[0].id != "right")
    result["clicks"] += result["codes_typed"]
    result["questions_text"] = [f"{q.kind}: {q.wording}" for q in questions]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-cache", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    folder = out / "sources"
    folder.mkdir(parents=True, exist_ok=True)
    if args.topic == 0:
        topic, files, outputs = parcels(folder)
    else:
        topic = topics.TOPICS[args.topic]()
        for table in topic.tables:
            if table.how == "pdf" and not importlib.util.find_spec("pdfplumber"):  # a PC without the PDF reader
                print("pdfplumber is not here: the PDF table is written as CSV", flush=True)
                table.how, table.source = "csv", table.source.replace(".pdf", ".csv")
        files, outputs = topics.write(topic, folder)
    server = web = None
    urls: list[str] = []
    if topic.pages:
        server, web, urls = serve(topic.pages)
    databases = []
    where: dict[str, tuple[str, str]] = {}
    if outputs:
        sql = SqlSide(folder, outputs)
        databases = [(sql.packages, sql)]
        where.update(sql.where)
    registry = SourceRegistry(out / "identities.sqlite")
    held = gather(_context(), registry, out / "rows.sqlite", files=files, urls=urls, web=web, databases=databases)
    if server:
        server.shutdown()
    for package in held.packages:
        if package.payload_kind == "TABLE" and package.resource_id not in where:
            name = package.payload.table.name
            uri = package.original_locator.uri
            source = uri if any(t.source == uri and t.name == name for t in topic.tables) else name
            where[package.resource_id] = (source, name)
    work, model_server = real.work_and_server(args, out, "topic")
    if not args.model_cache:
        work.model = real.Recorded(NamesOnly(), out)
    began = time.monotonic()
    try:
        outcome = build_chain(work, held.packages, held.facts)
    finally:
        if model_server:
            model_server.stop()
    spent = real.call_figures([out]) if (out / "calls.jsonl").is_file() else {}
    report = {"topic": topic.name, "seconds": round(time.monotonic() - began), "calls": work.stats.calls, "time_by_kind": spent,
              "failed_units": work.stats.failed_units, "not_read": held.problems, "steps": work.stats.steps,
              "documents": sum(p.payload_kind == "TEXT" for p in held.packages),
              "statements": [f"{s.kind}: {s.text} [{s.period}] {s.validation}" for s in outcome.statements][:40],
              **score(topic, outcome, held.packages, where)}
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=1), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
