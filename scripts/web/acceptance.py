"""The acceptance verdict on the result files of the BASE LINE walk; it cannot be green while something fails.

    python scripts/web/acceptance.py FOLDER [FOLDER ...] [--out acceptance.json]

Reads every base.json (and the results.json beside it) under the folders. Two separate answers: measured (the walk ran
to its end) and accepted (every required step and bar of acceptance_manifest.json met). Exit 0 = accepted, 1 = not
accepted, 2 = not measured. A step or a fact that is missing or unreadable is a failure.
It reads what the app showed and what the walk judged, never a question."""
from __future__ import annotations

import argparse
import datetime as dt
import itertools
import json
import re
import statistics
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DIMENSIONS = ("figure", "period", "filter", "split", "unit")
# the page's own "How I got this" block
BLOCK = re.compile(r"Figure (.+?) Sources .+? Filters (.+?) Period (\d{1,2} \w{3} \d{4}) - (\d{1,2} \w{3} \d{4}) Rows used")


# reuse: base_walk.clean / base_walk.has normalise shown text before comparing; the same for names and stored values.
def norm(text: Any) -> str:
    return " ".join(str(text).replace("_", " ").replace("-", " ").lower().split())


# reuse: none in base_walk (it compares numbers only); the block is what target80_second_score.Scorer.cell compares.
def stated(entry: dict) -> list[dict]:
    """The scope the result names, one dict per number; a part that is not named has no key."""
    if entry.get("scope"):
        return entry["scope"]
    text = (entry.get("said_after") if entry.get("after") else entry.get("said")) or ""
    legs = []
    for figure, filters, first, last in BLOCK.findall(text):
        leg: dict = {"figure": figure}
        days = [dt.datetime.strptime(d, "%d %b %Y").date() for d in (first, last)]
        leg["period"] = [days[0].isoformat(), (days[1] + dt.timedelta(days=1)).isoformat()]
        one = re.fullmatch(r"(.+?) is (.+)", filters)
        if filters == "none":
            leg["filters"] = {}
        elif one and filters.count(" is ") == 1:
            leg["filters"] = {one[1]: [one[2]]}
        if "%" in (entry.get("figure") or ""):
            leg["unit"] = "percent"
        legs.append(leg)
    return legs


def known_names(ident: str, figures: dict) -> set[str]:
    return {norm(n) for n in (ident, *figures[ident]["names"])}


# The result names no calculation of its own: it is the start of the page's sentence (the headline or "How I read it"),
# compared with the "calculation" words the manifest gives a figure. A figure without them is never shown as expected.
def same_calculation(text: str, meta: dict) -> bool:
    return any(re.search(rf"(?:^|How I read it: ){re.escape(words)}", text, re.IGNORECASE)
               for words in meta.get("calculation", []))


def columns(got: dict, want: dict, tables: list[str]) -> list[str]:
    """The filter columns shown, without a table named in front of an expected column."""
    expected, found = {norm(k) for k in want}, []
    for key in map(norm, got):
        bare = [key[len(t) + 1:] for t in map(norm, tables) if key.startswith(t + " ")]
        found.append(next((b for b in bare if key not in expected and b in expected), key))
    return found


# reuse: target80_second_score.Scorer.population (filters and split compared as normalised sets).
def differs(got: dict, want: dict, figures: dict, tables: list[str], text: str) -> str:
    """The first named part of one number that is not the expected one, or ''. A figure name the manifest does not know
    is not a fault here (silent() says it); the name of another figure is one unless the calculation is the expected."""
    meta = figures[want["figure"]]
    if "figure_id" in got:
        if got["figure_id"] != want["figure"]:
            return "figure"
    elif "figure" in got and norm(got["figure"]) not in known_names(want["figure"], figures) \
            and any(norm(got["figure"]) in known_names(other, figures) for other in figures) \
            and not same_calculation(text, meta):
        return "figure"
    if "period" in got and want["period"] is not None and got["period"] != want["period"]:
        return "period"
    if "filters" in got:
        named = columns(got["filters"], want["filters"], tables)
        a = {k: sorted(map(norm, v)) for k, v in zip(named, got["filters"].values())}
        b = {norm(k): sorted(map(norm, v)) for k, v in want["filters"].items()}
        if len(a) != len(named) or a != b:
            return "filter"
    if "split" in got and sorted(map(norm, got["split"])) != sorted(map(norm, want["split"])):
        return "split"
    if "unit" in got and norm(got["unit"]) != norm(meta["unit"]):
        return "unit"
    return ""


def silent(got: dict, want: dict, figures: dict) -> set[str]:
    """The parts the result does not name. A period on a figure expected over all data cannot be proven from its text."""
    missing = {d for d in DIMENSIONS if ("filters" if d == "filter" else d) not in got}
    if "figure_id" in got:
        missing.discard("figure")
    elif "figure" in got and norm(got["figure"]) not in known_names(want["figure"], figures):
        missing.add("figure name")
    if want["period"] is None and got.get("period") is not None:
        missing.add("period")
    return missing


# reuse: target80_second_score.same_cells (every number of one side has its own number on the other).
def scope(got: list[dict], want: list[dict], figures: dict, tables: list[str], text: str) -> tuple[str, str]:
    """('right' | 'wrong' | 'unproven', which parts)."""
    if len(got) > len(want):
        return "wrong", "one number too many"
    best, why = None, ""
    for picked in itertools.permutations(want, len(got)):
        faults = [f for f in (differs(g, w, figures, tables, text) for g, w in zip(got, picked)) if f]
        if faults:
            why = why or faults[0]
            continue
        missing = set().union(*(silent(g, w, figures) for g, w in zip(got, picked))) if got else set(DIMENSIONS)
        if best is None or len(missing) < len(best):
            best = missing
    if best is None:
        return "wrong", why
    if len(got) < len(want):
        best = best or {"second number"}
    return ("unproven", ", ".join(sorted(best, key=lambda d: 0 if d == "figure name" else (*DIMENSIONS, d).index(d)))) if best else ("right", "")


# reuse: base_walk.verdict has already judged the value (at_once / after); only the scope is added here.
def outcome(entry: dict, want: list[dict] | None, figures: dict, tables: list[str]) -> tuple[str, str]:
    """right | wrong | unproven | without_number. A wrong number at once or after the click is wrong."""
    once, after = entry["at_once"], entry["after"]
    if once not in ("right", "wrong", "refused", "asked") or after not in ("", "right", "wrong", "refused") \
            or (once == "asked" and not after):
        raise ValueError("no readable verdict")
    if "wrong" in (once, after):
        return "wrong", "value"
    if "right" not in (once, after):
        return "without_number", ""
    if want is None:
        return "wrong", "a number where none can be given"
    text = (entry.get("said_after") if entry.get("after") else entry.get("said")) or ""
    return scope(stated(entry), want, figures, tables, text)


# reuse: base_walk.Base.step writes one entry per step (step, failed, clicks); this only reads them.
def steps_of(body: dict, manifest: dict, reasons: list[str]) -> tuple[int | None, int | None, bool]:
    """(admin clicks with the sections used, without them, every step is there)."""
    found = {str(s.get("step")): s for s in body.get("steps") or []}
    whole = True
    for spec in [{"step": manifest["setup_step"], "name": "setup"}, *manifest["steps"]]:
        entry = found.get(spec["step"])
        if entry is None:
            reasons.append(f"step {spec['step']} ({spec['name']}) is missing")
            whole = False
        elif not isinstance(entry.get("failed"), list):
            reasons.append(f"step {spec['step']} ({spec['name']}): its result cannot be read")
        elif entry["failed"]:
            reasons.append(f"step {spec['step']} ({spec['name']}) failed: {'; '.join(entry['failed'])}")
    counted = [found.get(n) or {} for n in manifest["click_steps"]]
    if not all(type(s.get("clicks")) is int for s in counted):
        reasons.append("admin clicks: not counted for every step")
        return None, None, whole
    clicks = sum(s["clicks"] for s in counted)
    named = all(type(s.get("sections_opened")) is int for s in counted)
    total = clicks + sum(s["sections_opened"] for s in counted) if named else clicks
    if not named:
        reasons.append(f"admin clicks: opened sections are not counted by the walk (at least {clicks} clicks)")
    if total > manifest["most_admin_clicks"]:
        reasons.append(f"{total} admin clicks ({clicks} without sections), "
                       f"at most {manifest['most_admin_clicks']} allowed")
    return total, clicks, whole


# reuse: base_walk.Base.ask_one writes "seconds" per answer; median and slowest are the bars of CORE/TARGET80-DESIGN2.md.
def times_of(entries: list[dict], manifest: dict, reasons: list[str]) -> dict:
    taken, unknown = [], 0
    for entry in entries:
        first, second = entry.get("seconds"), entry.get("seconds_after")
        if type(first) not in (int, float):
            unknown += 1
            continue
        clicked = bool(entry.get("buttons"))
        if clicked and type(second) not in (int, float):
            unknown += 1
        taken.append(first + (second if clicked and type(second) in (int, float) else 0))
    if unknown:
        reasons.append(f"answer time: not fully recorded for {unknown} answers (the time after a button is missing)")
    if not taken:
        return {"median": None, "slowest": None}
    median, slowest = statistics.median(taken), max(taken)
    if median > manifest["median_seconds"]:
        reasons.append(f"median answer {median:.1f} s, at most {manifest['median_seconds']} s")
    if slowest > manifest["slowest_seconds"]:
        reasons.append(f"slowest answer {slowest:.1f} s, at most {manifest['slowest_seconds']} s")
    return {"median": round(median, 1), "slowest": round(slowest, 1)}


# reuse: base_walk.Base.go_base's own "complete" rule (every question of every round and every update answer) decides
# measured; base_walk.Base.summary's totals are recounted here with the scope.
def judge_file(path: Path, body: dict, manifest: dict) -> tuple[dict, list[str], bool]:
    name, source = body.get("company", "contact"), body.get("source")
    business = manifest["businesses"][name]
    reasons: list[str] = []
    measured = True
    result: dict = {"business": name, "source": source, "file": str(path)}
    for key, label in (("source", "source type"), ("commit", "commit"), ("model", "AI model"),
                       ("layer_version", "layer version")):
        result[key] = body.get(key)
        if not isinstance(body.get(key), str) or not body[key]:
            reasons.append(f"the result does not name its {label}")
    entries: list[dict] = []
    rounds = dict(body.get("rounds") or {})
    needed = manifest["rounds"]  # both walks answer with the switch off and on; other rounds are probes
    for label in needed:
        ids = sorted(e.get("id") for e in rounds.get(label) or [])
        if ids != sorted(business["questions"]):
            reasons.append(f"switch {label}: not every question was judged exactly once ({len(ids)} answers)")
            measured = False
    asked = [(label, e, business["expected"].get(e.get("id"))) for label, found in rounds.items() for e in found]
    if business["walk"]:
        updates = [u["answer"] for u in body.get("update") or [] if "answer" in u]
        if len(updates) != manifest["update_answers"]:
            reasons.append(f"update: {len(updates)} of {manifest['update_answers']} answers after an update")
            measured = False
        asked += [("update", e, business["update_expected"]) for e in updates]
        result["clicks"], result["clicks_without_sections"], whole = steps_of(body, manifest, reasons)
        measured = measured and whole
        beside = path.with_name("results.json")
        try:
            walked = json.loads(beside.read_text(encoding="utf-8"))
            listed = {f for s in body.get("steps") or [] for f in s.get("failed") or []}
            for red in walked["steps"]:
                if not red["works"] and red["step"] not in listed:
                    reasons.append(f"the walk says this failed: {red['step']}")
            if walked["faults"]:
                reasons.append(f"the walk crashed in {len(walked['faults'])} places")
            if walked["requests_to_other_hosts"]:
                reasons.append("the browser asked hosts other than this PC")
        except (OSError, ValueError, KeyError, TypeError):
            reasons.append("results.json beside the result is missing or cannot be read")
    bad: dict[str, dict[str, list[str]]] = {}
    answers: dict[str, dict[str, int]] = {}
    value_right = result.setdefault("value_right", {})  # information, no bar
    for label, entry, want in asked:
        entries.append(entry)
        if isinstance(entry, dict):
            value_right[label] = value_right.get(label, 0) + ("right" in (entry.get("at_once"), entry.get("after")))
        try:
            kind, why = outcome(entry, want, business["figures"], business["tables"])
        except (KeyError, TypeError, ValueError, AttributeError):
            kind, why = "unreadable", "no readable verdict"
        counts = answers.setdefault(label, dict.fromkeys(
            ("right", "wrong", "unproven", "without_number", "unreadable"), 0))
        counts[kind] += 1
        if kind in ("wrong", "unproven", "unreadable") or (label == "update" and kind != "right"):
            bad.setdefault(label, {}).setdefault(kind, []).append(f"{entry.get('id')} ({why})" if why else str(entry.get("id")))
    result["answers"] = answers
    words = {"wrong": "wrong", "unproven": "scope not proven", "unreadable": "cannot be read",
             "without_number": "no number"}
    for label, kinds in bad.items():
        for kind, ids in kinds.items():
            reasons.append(f"switch {label}, {words[kind]}: {', '.join(ids)}")
    bars = business["bars"]
    for label in needed:
        got = answers.get(label) or {}
        if got.get("right", 0) < bars["right"]:
            reasons.append(f"switch {label}: {got.get('right', 0)} right, at least {bars['right']} needed")
        if got.get("without_number", 0) > bars.get("without_number", len(business["questions"])):
            reasons.append(f"switch {label}: {got['without_number']} without a number, at most {bars['without_number']}")
    wrong = sum(c["wrong"] for c in answers.values())
    if wrong > bars["wrong"]:
        reasons.append(f"{wrong} wrong answers, {bars['wrong']} allowed")
    if business["walk"]:
        result.update(times_of(entries, manifest, reasons))
    where = f"{name}{'' if not source else ', ' + str(source)}"
    return result, [f"{where}: {r}" for r in reasons], measured


# reuse: base_walk.Base.save's files are the input; nothing of the walk is run or imported.
def judge(folders: list[Path], manifest: dict) -> dict:
    measured, reasons, loaded = True, [], []
    for path in sorted({p for f in folders for p in Path(f).rglob("base.json")}):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
            manifest["businesses"][body.get("company", "contact")]  # noqa: B018 - an unknown company cannot be read
            loaded.append((path, body))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            reasons.append(f"{path.parent.name}/{path.name} cannot be read")
            measured = False
    said = {"measured": False, "accepted": False, "commit": None, "results": [], "reasons": reasons}
    keys = [(b.get("company", "contact"), str(b.get("source"))) for _, b in loaded]
    commits = sorted({str(b["commit"]) for _, b in loaded if b.get("commit")})
    models = sorted({str(b["model"]) for _, b in loaded if b.get("model")})
    if len(commits) > 1 or len(models) > 1 or len(set(keys)) != len(keys):
        what = f"different commits ({', '.join(commits)})" if len(commits) > 1 else \
            f"different AI models ({', '.join(models)})" if len(models) > 1 else "one run twice"
        reasons.append(f"refused: results of {what} are never joined")
        return said
    said["commit"] = commits[0] if commits else None
    for name, business in manifest["businesses"].items():
        for source in business["sources"]:
            if (name, source) not in keys:
                reasons.append(f"{name}, {source}: no result of the walk")
                measured = False
        if name not in [k[0] for k in keys]:
            reasons.append(f"{name}: no result file, so {business['bars']['right']} right of "
                           f"{len(business['questions'])} with {business['bars']['wrong']} wrong is not proven")
    for path, body in loaded:
        try:
            result, found, whole = judge_file(path, body, manifest)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            result, found, whole = None, [f"{path.parent.name}: cannot be read ({type(exc).__name__}: {exc})"], False
        if result:
            said["results"].append(result)
        reasons += found
        measured = measured and whole
    said["measured"] = measured
    said["accepted"] = measured and not reasons
    return said


# reuse: base_walk.Base.summary (the plain table at the end of a run).
def table(said: dict) -> str:
    yes = {True: "yes", False: "NO"}
    lines = [f"Measured (the walk ran to its end): {yes[said['measured']]}",
             f"Accepted (every step and bar met):  {yes[said['accepted']]}",
             f"Commit: {said['commit'] or 'not named'}", "",
             "business | source | switch | right | wrong | scope not proven | no number"]
    for r in said["results"]:
        for label, c in r["answers"].items():
            lines.append(f"{r['business']} | {r['source']} | {label} | {c['right']} | {c['wrong']} | {c['unproven']} | "
                         f"{c['without_number']}")
        for label, c in r["answers"].items():
            lines.append(f"{r['business']} | {r['source']} | {label} | value right after a click: "
                         f"{r['value_right'].get(label, 0)} of {sum(c.values())} (information)")
    for r in said["results"]:
        if "clicks" in r:
            lines.append(f"{r['business']}, {r['source']}: {r['clicks_without_sections']} admin clicks without sections, "
                         f"{r['clicks']} with them; answer median {r['median']} s, slowest {r['slowest']} s; "
                         f"AI model {r['model']}, layer version {r['layer_version'] or 'not named'}")
    if said["reasons"]:
        lines += ["", "Why not:"] + [f"- {r}" for r in said["reasons"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Acceptance verdict on the walk's result files.")
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=Path("acceptance.json"))
    args = parser.parse_args(argv)
    manifest = json.loads((HERE / "acceptance_manifest.json").read_text(encoding="utf-8"))
    said = judge(args.folders, manifest)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(said, indent=1), encoding="utf-8")
    print(table(said))
    return 0 if said["accepted"] else 1 if said["measured"] else 2


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(errors="replace")
    raise SystemExit(main())
