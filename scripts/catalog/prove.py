"""run-catalog point 5: on one public practice database, every plan of plans.yaml through `engine.calculate` against its own SQL.

    python scripts/catalog/prove.py <database>

Writes catalog-output/<database>.json: how many plans are right / refused / WRONG, how many practice questions can be expressed
(after "use the recommended choices" only, and after the admin also confirmed the other figures), and which groups changed."""
from __future__ import annotations

import collections
import datetime as _dt
import hashlib
import json
import shutil
import sqlite3
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import yaml

import world as w
from autorag.engine import answer_model as am
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg

HERE = Path(__file__).resolve().parent
DATA = w.ROOT / "catalog-data"
OUT = w.ROOT / "catalog-output"
BLOCK = 1 << 20
MODES = ("recommended", "cards", "admin_confirmed")
TOLERANCE = 0.005
AGENT = {"User-Agent": "measurement-program"}


def read(name: str):
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


def fetch(url: str, target: Path, sha256: str) -> Path:
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=600) as source, target.open("wb") as out:
            shutil.copyfileobj(source, out, BLOCK)
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        while block := handle.read(BLOCK):
            digest.update(block)
    if digest.hexdigest() != sha256.lower():
        raise SystemExit(f"SHA-256 mismatch: {target.name}")
    return target


def database(name: str) -> Path:
    spec = read("databases.yaml")
    target = DATA / f"{name}.sqlite"
    if name in spec["sources"]:
        return fetch(spec["sources"][name]["url"], target, spec["sources"][name]["sha256"])
    bird = spec["bird"]
    if not target.is_file():
        inner = DATA / "dev_databases.zip"
        if not inner.is_file():
            with zipfile.ZipFile(fetch(bird["url"], DATA / "dev.zip", bird["zip_sha256"])) as outer:
                with outer.open(bird["inner"]) as source, inner.open("wb") as out:
                    shutil.copyfileobj(source, out, BLOCK)
        with zipfile.ZipFile(inner) as archive:
            member = next(i for i in archive.namelist() if i.endswith(f"{name}/{name}.sqlite") and "__MACOSX" not in i)
            with archive.open(member) as source, target.open("wb") as out:
                shutil.copyfileobj(source, out, BLOCK)
    return fetch("", target, bird["databases"][name])


def request(plan: dict) -> dict:
    return {"operation": plan["o"], "column": plan["c"], "filters": [{"column": c, "value": str(v)} for c, v in plan.get("w", [])],
            "split": plan.get("s", []), "year": plan.get("y", 0), "month": plan.get("m", 0), "top": plan.get("t", 0),
            "per": plan.get("per", "")}


def number(value) -> float | str:
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)[:10]


def expected(db: Path, sql: str, groups: int, top: int) -> dict:
    with sqlite3.connect(db) as conn:
        rows = conn.execute(sql).fetchall()
    if top and "LIMIT" not in sql and len(rows) > top:  # the SQL is ordered: ties at the last place belong to the answer
        rows = [r for r in rows if r[-1] >= rows[top - 1][-1]]
    return {tuple("" if v is None else str(v).strip().casefold() for v in r[:groups]): number(r[-1]) for r in rows}


def same(left: dict, right: dict) -> bool:
    def equal(a, b):
        if isinstance(a, float) and isinstance(b, float):
            return abs(a - b) <= TOLERANCE + 1e-9 * abs(b)
        return a == b

    return left.keys() == right.keys() and all(equal(left[k], right[k]) for k in left)


def run(engine, db: Path, item: dict) -> dict:
    plan = item["plan"]
    started = time.monotonic()
    try:
        result = engine.calculate(request(plan), w.USER)
    except Exception as error:  # noqa: BLE001 - one plan that fails is a finding, the others are still measured
        return {"q": item.get("q"), "plan": plan, "outcome": "error", "why": f"{type(error).__name__}: {error}"[:300]}
    out = {"q": item.get("q"), "plan": plan, "seconds": round(time.monotonic() - started, 1)}
    if item.get("expect") == "no_rows":
        right = result.answer.message_id is not None or [v for _, v in result.rows] == [0]
        return {**out, "outcome": "right" if right else "WRONG", "got": str(result.rows)[:200]}
    if result.answer.message_id:
        return {**out, "outcome": "refused", "why": f"{result.answer.message_id} {result.answer.message}"[:300]}
    want = expected(db, item["sql"], len(plan.get("s", [])), plan.get("t", 0))
    got = {tuple(label.strip().casefold() for label in labels): number(value) for labels, value in result.rows}
    if same(got, want):
        return {**out, "outcome": "right"}
    return {**out, "outcome": "WRONG", "got": str(sorted(got.items())[:6]), "want": str(sorted(want.items())[:6]),
            "rows": [len(got), len(want)], "notes": [n.message_id for n in result.answer.answer_notes]}


def questions(world) -> dict:
    """What the admin is asked after a Build: every tick and every Yes, folded ones too; the one click counts once."""
    build = world.model()
    asked: collections.Counter = collections.Counter()
    for p in gm.list_proposals(build):
        if gm.is_asked(p):
            asked[f"column:{p.kind}"] += 1
    easy = am.recommended_links(build.link_states)
    for s in build.link_states:
        if s not in easy and am.is_asked(s):
            asked[f"link:{s.why}"] += 1
    ways = len(mg.usual_way_questions(build.model)) - len(mg.recommended_ways(build.model))
    if ways > 0:
        asked["way"] = ways
    clear = any(p.certainty == gm.CLEAR and p.proposal not in ("", gm.HIDDEN) and not p.decision for p in gm.list_proposals(build))
    if clear or easy:
        asked["one_click"] = 1
    tables = len(build.model.tables)
    total = sum(asked.values())
    return {"tables": tables, "total": total, "per_20_tables": round(total * 20 / max(tables, 1), 1), "kinds": dict(asked.most_common())}


def shown(mode: str, result: dict) -> dict:
    print(mode, result["outcome"], result.get("seconds"), json.dumps(result["plan"]), flush=True)
    return result


def main(name: str) -> int:
    db = database(name)
    items = read("plans.yaml")[name]
    started = time.monotonic()
    world, auth = w.start(db)
    built = round(time.monotonic() - started, 1)
    report: dict = {"database": name, "made": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
                    "build_seconds": built}
    report["questions"] = questions(world)
    final = world.model()  # as the Build left it, before any Yes
    columns = [e for e in final.entries if e.kind == gm.COLUMN]
    report["figures"] = {"layer_states": dict(collections.Counter(e.state for e in columns)),
                         "personal": [e.id for e in columns if e.role == gm.R_PERSONAL],
                         "open_names_and_texts": [e.id for e in columns if e.role in (gm.R_NAME, gm.R_TEXT, gm.R_GROUP)]}
    print("figures", json.dumps(report["figures"], ensure_ascii=False))
    for mode in MODES:  # the recommended choices; then the name cards; then every other figure one by one
        if mode == "cards":
            w.say_yes_to_name_cards(world)
        else:
            w.confirm(world, everything=mode == "admin_confirmed")
        engine = world.engine(auth)
        report[mode] = [shown(mode, run(engine, db, item)) for item in items if "plan" in item]
    catalogue = engine.catalogue_now()
    after = sorted(f"{d.table}.{d.column}" for d in catalogue.model.dimensions)
    before = sorted(read("before_groups.yaml")[name])
    report["groups_removed"] = sorted(set(before) - set(after))
    report["groups_added"] = sorted(set(after) - set(before))
    report["waiting_personal"] = [f"{e.table}.{e.column}" for e in catalogue.entries if e.role == "personal"]
    report["products"] = [(e.id, e.meaning) for e in catalogue.entries if e.kind == "product"]
    report["listing"] = cg.listing(catalogue, lambda table, column: True)
    report["cannot"] = {item["q"]: item["why"] for item in items if "why" in item}
    world.close()
    OUT.mkdir(exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    bad = 0
    for mode in MODES:
        counts = {k: sum(r["outcome"] == k for r in report[mode]) for k in ("right", "refused", "WRONG", "error")}
        counts["questions_right"] = sum(r["outcome"] == "right" and r["q"] is not None for r in report[mode])
        print(name, mode, counts)
        for r in report[mode]:
            if r["outcome"] != "right" and (mode == "admin_confirmed" or r["outcome"] != "refused"):
                print("  ", mode, json.dumps(r, ensure_ascii=False, default=str)[:600])
        bad += counts["WRONG"] + counts["error"]
    print("groups removed", report["groups_removed"])
    print("groups added", report["groups_added"])
    print("products", report["products"])
    print("build seconds", report["build_seconds"])
    print("questions", report["questions"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1]))
