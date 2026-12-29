"""why41, analysis only (nothing of this is in the product): per sentence the offered candidates, what the words alone decide,
and every choice of candidates that calculates the key's number."""
from __future__ import annotations

import itertools
from typing import Any

import judge
import offered as off

LARGE = {"measure": 40, "filter": 30, "time": 10, "group": 20, "order": 4}
SLOTS = ("measure", "filter", "time", "group", "order")


def _number(engine: Any, user: str, form: dict[str, Any], key_rows: list[Any]) -> str:
    engine._tls.catalogue = None  # noqa: SLF001
    try:
        answer = engine.calculate(form, user).answer
        if answer.message_id is not None:
            return "cannot"
        text = str(answer.text or "")
        return "right" if judge._reply_matches({}, {"text": text, "visible": text}, key_rows) else "wrong"  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return "cannot"
    finally:
        engine._tls.catalogue = None  # noqa: SLF001


def one(engine: Any, way: Any, user: str, row: dict[str, Any], key_rows: list[Any], answerable: bool) -> dict[str, Any]:
    from autorag.engine import plan_rules, plan_way, question_plan as qp
    from autorag.engine import read_candidates as rc

    engine._tls.catalogue = None  # noqa: SLF001
    engine._tls.catalogue = engine.catalogue_now()  # noqa: SLF001
    engine._tls.ask_members = None  # noqa: SLF001
    question, view = way.offered_view(row["sentence"], user)
    words, entries = view["words"], view["entries"]
    cand, _ = rc.candidates(question, view, engine._wall().date(), LARGE)  # noqa: SLF001
    said_values = " ".join(v for _, v in view["values"]).casefold()
    early = bool([w for w in plan_way._said(question, words["personal"]) if w not in said_values]  # noqa: SLF001
                 or plan_way._cannot(question, words)  # noqa: SLF001
                 or plan_rules.undefined(question, entries, [v for _, v in view["values"]]))
    gates = rc.cannot(question) or ("" if rc.has_content(question, words) else "no content")
    verb_dates = [d for d in dict.fromkeys(plan_rules.date_choice(question, entries, c["payload"]["column"])[0]
                                           for c in cand if c["slot"] == "measure") if d]
    asked = plan_rules.asked_operations(question, qp.listed(entries), words)
    by = {s: [c for c in cand if c["slot"] == s] for s in SLOTS}
    fit: dict[str, list[dict[str, Any]]] = {s: [c for c in by[s] if c["spans"]] for s in SLOTS}
    decided: dict[str, list[str]] = {}
    open_: dict[str, list[list[str]]] = {}  # slot -> the button lists of its open questions, in the present order

    named = [c for c in fit["measure"] if c["payload"]["operation"] in asked] if asked else []
    measures = named or fit["measure"]
    if len(measures) == 1:
        decided["measure"] = [measures[0]["id"]]
    elif by["measure"]:
        open_["measure"] = [[c["id"] for c in (measures or by["measure"])]]
    fit["measure"] = measures
    groups: dict[tuple[str, ...], list[str]] = {}
    for c in fit["filter"]:
        groups.setdefault(tuple(c["spans"]), []).append(c["id"])
    decided["filter"] = [ids[0] for ids in groups.values() if len(ids) == 1]
    if any(len(ids) > 1 for ids in groups.values()):
        open_["filter"] = [ids for ids in groups.values() if len(ids) > 1]
    times = [c for c in by["time"] if c["payload"]["date_column"] in verb_dates]
    if by["time"] and len(times) > 1:
        open_["time"] = [[c["id"] for c in times]]
    fit["time"] = times[:1] if times else []
    # no verb names a date: the calculator takes the table's usual date, as the word way does
    decided["time"] = [times[0]["id"]] if len(times) == 1 else []
    period = bool(by["time"])
    splitting = bool(by["group"])
    decided["group"] = []
    if splitting:
        if len(fit["group"]) == 1:
            decided["group"] = [fit["group"][0]["id"]]
        else:
            open_["group"] = [[c["id"] for c in (fit["group"] or by["group"])]]
    decided["order"] = [by["order"][0]["id"]] if by["order"] else []

    def form_of(picks: dict[str, list[str]]) -> dict[str, Any] | None:
        try:
            form = rc.expand({"filters": picks.get("filter", []), "measure": (picks.get("measure") or ["none"])[0],
                              "time": (picks.get("time") or ["none"])[0], "groups": picks.get("group", []),
                              "order": (picks.get("order") or ["none"])[0] if picks.get("group") else "none",
                              "unresolved": []}, cand)
        except ValueError:
            return None
        if period and not form["year"]:  # the period the person said, on the usual date
            year = int(by["time"][0]["payload"]["from"][:4])
            month = 0 if by["time"][0]["payload"]["from"][5:] == "01-01" \
                and int(by["time"][0]["payload"]["to"][:4]) == year + 1 else int(by["time"][0]["payload"]["from"][5:7])
            form = {**form, "year": year, "month": month}
        return form

    record: dict[str, Any] = {
        "id": row["id"], "sentence": row["sentence"], "answerable": answerable, "early": early, "gates": gates,
        "candidates": [{k: c[k] for k in ("id", "slot", "spans", "text", "payload")} for c in cand],
        "fit": {s: [c["id"] for c in fit[s]] for s in SLOTS}, "decided": decided, "open": open_,
        "code": None, "code_verdict": "open" if open_ else "none", "right_forms": []}
    if not open_ and decided.get("measure"):
        form = form_of(decided)
        record["code"] = form
        record["code_verdict"] = "none" if form is None else (
            _number(engine, user, form, key_rows) if answerable else "offers")
    if not answerable:
        return record
    key = off.gold(str(row.get("sql") or row.get("expected")))
    filters = [[c for c in by["filter"] if (c["payload"]["column"].split(".")[-1].casefold(),
                                           c["payload"]["value"].casefold()) == wanted] for wanted in key["filters"]]
    when = [c for c in by["time"] for column, spans_ in key["periods"] if len(spans_) == 1
            and c["payload"]["date_column"].split(".")[-1].casefold() == column
            and int(c["payload"]["from"][:4]) == spans_[0][0]
            and (not spans_[0][1] or int(c["payload"]["from"][5:7]) == spans_[0][1])]
    group_sets = [[g["id"]] for g in by["group"]] if by["group"] and (key["top"] or key["group"]) else [[]]
    filter_sets = [list(dict.fromkeys(c["id"] for c in pick)) for pick in itertools.product(*filters)][:6] \
        if all(filters) else []
    tries = 0
    for measure, time_, picked, grouped in itertools.product(by["measure"], when or [None], filter_sets, group_sets):
        if tries >= 90 or len(record["right_forms"]) >= 6 or key["periods"] and not when:
            break
        picks = {"measure": [measure["id"]], "filter": picked, "time": [time_["id"]] if time_ else [], "group": grouped,
                 "order": [by["order"][0]["id"]] if key["top"] and by["order"] and grouped else []}
        form = form_of(picks)
        if form is None:
            continue
        tries += 1
        if _number(engine, user, form, key_rows) == "right":
            record["right_forms"].append({**picks, "date": time_["payload"]["date_column"] if time_ else ""})
    return record
