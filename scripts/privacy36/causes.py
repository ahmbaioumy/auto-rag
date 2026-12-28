"""Every column of invented databases after a Build without AI: open or closed, and the rule (file:line) that closes it.

    python scripts/privacy36/causes.py --out <file.json> [--root <tree>] <database.sqlite | builder:billing|retail|g2> ...
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("databases", nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--person6", type=Path, help="folder of the person6 sets (for set:own, set:twin, set:twin2)")
    parser.add_argument("--ask", default="", help="questions, |-separated, asked of each database; the answers are printed")
    args = parser.parse_args()
    root = args.root.resolve()
    sys.path[:0] = [str(root), str(root / "scripts" / "catalog")]
    import world as cat_world
    from autorag.engine import generated_measures as gm
    from autorag.engine import knowledge_build as kb
    from autorag.engine import person_evidence as pe

    code, lines = pe.judge.__code__, {}
    last: dict[str, int] = {}

    def watch(frame, event, _arg):
        if frame.f_code is not code:
            return None

        def line(f, ev, _a):
            found = f.f_locals
            if "why" in found and "c" in found and "place" in found:
                key = (found["place"][1], found["c"].name)
                if found["why"] and found["why"] != lines.get(key, ("",))[0]:
                    lines[key] = (found["why"], last.get("line", 0))
            last["line"] = f.f_lineno
            return line

        return line

    out = {}
    work = Path(tempfile.mkdtemp())
    expected, specs = {}, []
    for spec in args.databases:
        if not spec.startswith("set:"):
            specs.append(spec)
            continue
        sys.path.insert(0, str(args.person6.resolve()))
        import measure

        for path, expect in measure.databases(spec.split(":", 1)[1], work / spec.split(":", 1)[1]):
            specs.append(path)
            expected[Path(path).stem] = expect
    for spec in specs:
        if spec.startswith("builder:"):
            kind = spec.split(":", 1)[1]
            path = work / f"{kind}.sqlite"
            if kind == "billing":
                from autorag.tests import test_run_catalog as trc

                trc._billing(path, "")  # noqa: SLF001
            elif kind == "retail":
                from autorag.tests.fixtures.f1_retail import build_f1_retail_sqlite

                build_f1_retail_sqlite(path)
            else:
                from autorag.tests.fixtures.g2_discovery import build_g2_sqlite

                build_g2_sqlite(path)
        else:
            path = Path(spec).resolve()
        lines.clear()
        world, _auth = None, None
        sys.settrace(watch)
        try:
            world, _auth = cat_world.start(path)
        finally:
            sys.settrace(None)
        generation = world.store.active_generation()
        snap = kb.read_structure(world.store, generation, cat_world.trm.SRC)
        build = world.model()
        settings = gm.Settings.read(world.svc)
        offered = {(d.table, d.column): "group" for d in build.model.dimensions}
        offered.update({(m.table, m.column): "figure" for m in build.model.measures if m.column})
        roles = {(e.table, e.column): e.role for e in build.entries if e.column}
        cards = {p.table: p.column for p in build.proposals if p.kind == gm.P_NAMES}
        columns = []
        for t in snap.tables:
            plan = t.name
            for c in t.columns:
                why, at = lines.get((t.name, c.name), ("", 0))
                personal = gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)
                rule = ""
                if c.sensitive:
                    rule = f"sensitive:{c.sensitive_reason}"
                elif c.unreadable:
                    rule = "unreadable"
                elif personal:
                    if gm._has(c.name, settings.personal_words):  # noqa: SLF001
                        rule = "word:personal_words"
                    elif c.about_a_person:
                        rule = f"person:{c.person or 'address_values'} person_evidence.py:{at}"
                    elif gm._name_parts(c.name) & settings.identity_words:  # noqa: SLF001
                        rule = "word:identity_words"
                    else:
                        rule = "word:person_columns+person_table"
                columns.append({"table": t.name, "column": c.name, "type": c.type_name, "rows": t.row_count,
                                "distinct": c.distinct_count, "persons_table": t.persons, "crowd": c.crowd,
                                "cleared": c.cleared, "closed": rule, "offered": offered.get((plan, c.name), ""),
                                "role": roles.get((plan, c.name), ""), "names_card": c.name in cards.get(plan, "")})
        name = spec if spec.startswith("builder:") else path.stem
        out[name] = columns
        for column in columns:  # the set's own labels: what must stay closed and what is harmless
            for side, label in (("protect", "protect"), ("open", "open")):
                if f"{column['table']}.{column['column']}" in expected.get(name, {}).get(side, {}):
                    column["label"] = label
        print(spec, len(columns), "columns", sum(bool(c["closed"]) for c in columns), "closed", flush=True)
        if args.ask:  # as the admin does before anybody asks: "Use the recommended choices"
            cat_world.confirm(world, everything=False)
        engine = world.engine(_auth) if args.ask else None  # one engine: a card's button belongs to it
        for question in filter(None, args.ask.split("|")):
            answer = engine.answer(question, "ann", conversation_id=question)
            print("ASK", name, "|", question, "|", answer.message_id or "answered", "|",
                  " ".join(str(answer.message or answer.text).split())[:200], "| choices:",
                  [c.label[:60] for c in answer.choices or ()], flush=True)
            if len(answer.choices or ()) == 2:  # the card "Do you mean ...": one click
                clicked = engine.answer(answer.choices[0].value, "ann", conversation_id=question)
                print("ASK", name, "|", question, "| one click |", clicked.message_id or "answered", "|",
                      " ".join(str(clicked.message or clicked.text).split())[:200], flush=True)
        world.close()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
