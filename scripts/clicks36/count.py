"""clicks36: how many clicks the admin's confirming takes on our own databases, and why each waiting column waits.

Real Build, no pack, AI off. Per database: the columns, what the one button takes, what is still asked one by one (and why),
what is not asked at all (stays closed). Then the button is pressed and the open questions of "What I understood" are listed.
Run from the product root:  python scripts/clicks36/count.py [--data <folder with contactcentre/ ivrdata/ examdata2/>] [name ...]"""
from __future__ import annotations

import argparse
import contextlib
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "catalog"))
sys.path.insert(0, str(ROOT / "scripts" / "count31"))
sys.path.insert(0, str(ROOT / "scripts" / "web"))

import world as cw  # noqa: E402
import waits  # noqa: E402  (the six practice databases)
import links_real  # noqa: E402  (the 60-column database of the clicks check)
from autorag import app_main  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.tests import test_app3_rights as tr, test_run_measures as trm  # noqa: E402
from autorag.ui import columns_view, understood_pages  # noqa: E402

OWN = {"contactcentre": "contactcentre/contactcentre.sqlite", "ivr": "ivrdata/ivr.sqlite", "maintenance": "examdata2/exam2.sqlite"}


def made(make):
    def build(path: Path) -> None:
        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
            make(conn)
    return build


def databases(data: Path):
    for name, place in OWN.items():
        yield name, lambda path, place=place: shutil.copyfile(data / place, path)
    for name, make, _asked in waits.SIX:
        yield name, made(make)
    yield "wide60", links_real.make_wide


def state(world):
    build = world.model()
    knowledge = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
    return build, knowledge, understood_pages.collect(knowledge, "ann")


def cards(data, build):
    """The open questions of "What I understood": one line per Yes."""
    by_subject = {p.subject: p for p in gm.list_proposals(build)}
    out = []
    for d in data["doubts"]:
        items = d.get("items", (d,))
        words = []
        for item in items:
            p = by_subject.get(item["subject"])
            entry = data["entries"][item["subject"]]
            words.append(item["subject"] + (f" [{p.kind}/{p.certainty}{'/' + item['adding'] if item.get('adding') else ''}"
                                            f"{'/click' if item.get('click') else ''}{'/basis=' + entry.basis if entry.basis else ''}]"
                                            if p is not None else ""))
        out.append(("group " if "items" in d else "") + d["cause"] + ": " + ", ".join(words))
    return out


def press_all(world) -> tuple[int, list[str], int]:
    """Yes on every question that has one, card by card: (clicks, the column decisions stored then, personal ones among them)."""
    clicks, done = 0, set()
    while True:
        build, knowledge, data = state(world)
        doubt = next((d for d in data["doubts"] if d["key"] not in done and ("items" in d or d["yes"] is not None)), None)
        if doubt is None:
            break
        done.add(doubt["key"])
        generation = str(data["generation"])
        if "items" in doubt:
            fields = {"key": doubt["key"], "choice": "yes"}
            for n, item in enumerate(doubt["items"]):
                fields.update({f"s_{n}": item["subject"], f"m_{n}": item["mark"], f"t_{n}": "1"})
            said = understood_pages.answer_sums(knowledge, "ann", fields)
        else:
            said = understood_pages.answer(knowledge, "ann", doubt["key"], "yes", generation)
        if not said.startswith("saved"):
            print(f"  NOT SAVED {doubt['key']}: {said}", flush=True)
        clicks += 1
    stored = [p for p in gm.list_proposals(build) if p.decision]
    return clicks, sorted(f"{p.subject}={p.decision}" for p in stored), sum(p.kind == gm.P_PERSONAL for p in stored)


def count(name: str, make) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / f"{name}.sqlite"
        make(db)
        world, _auth = cw.start(db)
        try:
            build, knowledge, data = state(world)
            proposals = gm.list_proposals(build)
            entries = [e for _t, es in knowledge.columns("ann")["tables"] for e in es]
            button = [p for p in proposals if p.certainty == gm.CLEAR and p.proposal not in ("", gm.HIDDEN) and not p.decision]
            waiting = [e["proposal"] for e in entries if not e["choice"] and not columns_view.quiet(e)
                       and not columns_view.folded(e) and e["proposal"] not in button]
            closed = [e["proposal"] for e in entries if not e["choice"] and (columns_view.quiet(e) or columns_view.folded(e))]
            offered = knowledge.recommendation()
            before = cards(data, build)
            knowledge.accept_all(str(world.store.active_generation()), offered["shown"], by="ann")
            build, knowledge, data = state(world)
            after = cards(data, build)
            pressed, decisions, personal = press_all(world)
        finally:
            world.close()
    print(f"\n## {name}: columns {len(entries)}, button {len(button)}, links {len(offered['links'])}, ways {len(offered['ways'])}, "
          f"asked singly on Confirm data {len(waiting)}, not asked (closed) {len(closed)}, "
          f"questions on What I understood {len(before)} -> after the button {len(after)}", flush=True)
    for label, found in (("asked", waiting), ("closed", closed)):
        for p in found:
            print(f"  {label} {p.subject} [{p.kind}] {p.reason}")
    for line in after:
        print("  card " + line, flush=True)
    print(f"  pressed {pressed} personal-decided {personal}\n  DECIDED {name} " + " ".join(decisions), flush=True)
    return {"name": name, "columns": len(entries), "button": len(button), "waiting": Counter(p.kind for p in waiting),
            "closed": Counter(p.kind for p in closed), "cards": after, "before": before, "pressed": pressed, "personal": personal}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=str(ROOT.parent / "hunt2" / "scripts"))
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    tr.setUpModule()
    totals = [count(name, make) for name, make in databases(Path(args.data)) if not args.names or name in args.names]
    print("\n| database | columns | button | asked singly | not asked | Yes on What I understood | personal decided |\n|---|---|---|---|---|---|---|")
    for r in totals:
        print(f"| {r['name']} | {r['columns']} | {r['button']} | {sum(r['waiting'].values())} {dict(r['waiting'])} | "
              f"{sum(r['closed'].values())} {dict(r['closed'])} | {r['pressed']} | {r['personal']} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
