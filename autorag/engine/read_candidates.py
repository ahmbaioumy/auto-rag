"""Closed, phrase-backed readings for one question; the model selects candidate ids only."""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_list
from autorag.engine.config import get_engine_setting

_TOKEN = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


def spans(question: str, words: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return numbered, original-offset spans. All alternate contiguous boundaries remain available."""
    tokens = list(_TOKEN.finditer(question))
    grammar = [*words.get("rank", ()), *words.get("time", ()), *words.get("split", ())]
    grammar += [w for values in words.get("operations", {}).values() for w in values]
    grammar += [w for values in words.get("numbers", {}).values() for w in values]
    grammar += [w for values in words.get("roles", {}).values() for w in values]
    grammar += [w for w in language.load().months]
    grammar_tokens = {token.casefold() for phrase in grammar for token in _TOKEN.findall(phrase)}
    out = []
    for start_index, start_match in enumerate(tokens):
        for end_index in range(start_index, len(tokens)):
            end_match = tokens[end_index]
            text = question[start_match.start():end_match.end()]
            role = "grammar" if all(t.group().casefold() in grammar_tokens for t in tokens[start_index:end_index + 1]) else "meaning"
            out.append({"id": f"w{len(out) + 1}", "start": start_match.start(), "end": end_match.end(),
                        "text": text, "role": role})
    return out


def _candidate(slot: str, source: str, payload: Mapping[str, Any], evidence: Mapping[str, Any], text: str,
               needs: Sequence[str] = (), sure: bool = True) -> dict[str, Any]:
    return {"id": "", "slot": slot, "spans": [source] if source else [], "payload": dict(payload), "evidence": dict(evidence),
            "needs": list(needs), "sure": sure, "text": text}


def _source(question: str, phrase: str, spans_found: Sequence[Mapping[str, Any]]) -> str:
    if not phrase:
        return ""
    match = plan_list.found(question, phrase)
    return next((item["id"] for item in spans_found if item["text"].casefold() == match.casefold()), "")


def _from_product_view(question: str, view: Mapping[str, Any], clock: dt.date | dt.datetime,
                       previous: Mapping[str, Any] | None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Adapt the rights-filtered view and calculator-approved readings produced by PlanWay."""
    from autorag.engine import catalogue as cg
    from autorag.engine import followup, plan_rules, plan_way

    entries, values, words = view["entries"], view["values"], view["words"]
    dated_question = plan_way.dated(question, clock, first=True)
    years = _YEAR.findall(question)
    plans, _ = plan_way.candidates(dated_question, entries, values, words) if len(years) < 2 else ([], [])
    whole = spans(question, words)
    known = {entry["id"]: entry for entry in entries}
    follow_form = None
    prior_form = getattr(previous, "form", previous.get("form", previous) if isinstance(previous, Mapping) else {}) if previous else {}
    if previous and hasattr(previous, "principal_id") and hasattr(previous, "conversation_id"):
        follow_question = plan_way.dated(question, clock, first=False)
        followed = followup.read(previous, follow_question, principal_id=previous.principal_id,
            conversation_id=previous.conversation_id, mark=previous.mark,
            now=clock if isinstance(clock, dt.datetime) else dt.datetime.combine(clock, dt.time.min),
            entries=entries, values=values, words=words,
            settings=get_engine_setting("answer", "followup"),
            whole=get_engine_setting("answer", "read_whole_sentence") == "on")
        if followed.kind == followup.PLAN:
            follow_form = followed.form
    provisional: list[tuple[dict[str, Any], str]] = []
    measure_alias: dict[str, str] = {}
    for form, explained in plans:
        column = known.get(form["column"])
        if column is None:
            continue
        figure_phrase = " ".join(explained) or column.get("name", column["id"])
        figure_source = _source(question, figure_phrase, whole) or _source(question, column.get("name", ""), whole)
        if not figure_source:
            figure_source = next((item["id"] for item in whole if item["role"] == "meaning"), "")
        measure_id = f"m{len([1 for item, _ in provisional if item['slot'] == 'measure']) + 1}"
        per = form.get("per", "")
        count_text = column.get("name", column["id"])
        measure = _candidate("measure", figure_source,
            {"operation": form["operation"], "column": form["column"], "counts": count_text,
             "per": per or "record", "first": gm.OP_SUM if per else None},
            {"kind": "column_name" if column["kind"] != gm.TABLE else "table_name", "column": form["column"],
             "said": figure_phrase, "meant": column.get("name", column["id"])},
            f"{form['operation']} {count_text}" + (f" per {per}" if per else " per record"), sure=True)
        measure["id"] = measure_id
        duplicate_measure = next((old for old, _ in provisional if old["slot"] == "measure" and old["payload"] == measure["payload"]), None)
        if duplicate_measure is not None:
            measure_alias[measure_id] = duplicate_measure["id"]
        else:
            provisional.append((measure, json.dumps(form, sort_keys=True, ensure_ascii=False)))
        for filter_form in form.get("filters", ()):
            entry = known.get(filter_form["column"])
            source = _source(question, filter_form["value"], whole)
            if not entry or not source:
                continue
            candidate = _candidate("filter", source,
                {"column": entry["id"], "operator": "=", "value": filter_form["value"],
                 "role": {"thing": entry.get("table", ""), "path": tuple(entry.get("parents", ())) }},
                {"kind": "exact_value", "column": entry["id"], "said": filter_form["value"], "meant": filter_form["value"]},
                f"Filter {entry.get('name', entry['id'])} to {filter_form['value']}.", [measure_id])
            candidate["needs"] = [measure_alias.get(need, need) for need in candidate["needs"]]
            provisional.append((candidate, json.dumps(form, sort_keys=True, ensure_ascii=False)))
        if form.get("date") and (form.get("year") or form.get("month")):
            date_choice, two = plan_rules.date_choice(dated_question, entries, form["column"])
            if date_choice and not two and date_choice == form["date"]:
                date_entry = known.get(date_choice)
                source = _source(question, date_entry.get("name", "") if date_entry else "", whole)
                if not source:
                    source = next((item["id"] for item in whole if re.search(r"\d", item["text"])), "")
                interval = cg.span(form["year"], form["month"])
                if date_entry and source and interval:
                    time_candidate = _candidate("time", source,
                        {"date_column": date_choice, "event": date_entry.get("name", date_entry["table"]),
                         "from": interval[0].isoformat(), "to": interval[1].isoformat()},
                        {"kind": "date_word", "column": date_choice, "said": question, "meant": date_entry.get("name", date_choice)},
                        f"Use {date_entry.get('name', date_choice)} for this period.", [measure_alias.get(measure_id, measure_id)])
                    provisional.append((time_candidate, json.dumps(form, sort_keys=True)))
        for group in form.get("split", ()):
            entry = known.get(group)
            if not entry:
                continue
            phrase = next((word for word in words.get("split", ()) if plan_list.found(question, word)), "")
            source = _source(question, phrase, whole)
            if source:
                group_candidate = _candidate("group", source, {"column": group},
                    {"kind": "grammar_phrase", "column": group, "said": phrase, "meant": entry.get("name", group)},
                    f"Group by {entry.get('name', group)}.", [measure_alias.get(measure_id, measure_id)])
                provisional.append((group_candidate, json.dumps(form, sort_keys=True)))
        if form.get("top"):
            rank_phrase = next((word for word in words.get("rank", ()) if plan_list.found(question, word)), "")
            source = _source(question, rank_phrase, whole)
            if source:
                lowest_words = words.get("operations", {}).get(gm.OP_MIN, ())
                direction = "ascending" if any(plan_list.found(question, word) for word in lowest_words) else "descending"
                order_candidate = _candidate("order", source,
                    {"by": measure_id, "direction": direction, "limit": form["top"]},
                    {"kind": "grammar_phrase", "column": form["column"], "said": rank_phrase, "meant": direction},
                    f"Order {direction} and return {form['top']}.", [measure_alias.get(measure_id, measure_id)])
                provisional.append((order_candidate, json.dumps(form, sort_keys=True)))
    if previous:
        prior_column = known.get(prior_form.get("column", ""))
        if prior_column:
            inherited_measure_id = "m_inherited"
            prior_per = prior_form.get("per", "")
            inherited_measure = _candidate("measure", "",
                {"operation": prior_form["operation"], "column": prior_form["column"],
                 "counts": prior_column.get("name", prior_form["column"]), "per": prior_per or "record",
                 "first": gm.OP_SUM if prior_per else None},
                {"kind": "inherited", "column": prior_form["column"], "said": "confirmed plan",
                 "meant": prior_column.get("name", prior_form["column"])},
                f"Keep {prior_form['operation']} {prior_column.get('name', prior_form['column'])} from the confirmed plan.")
            inherited_measure["id"] = inherited_measure_id
            provisional.append((inherited_measure, "inherited"))
            for prior_filter in prior_form.get("filters", ()):
                entry = known.get(prior_filter["column"])
                if entry:
                    provisional.append((_candidate("filter", "",
                        {"column": prior_filter["column"], "operator": "=", "value": prior_filter["value"],
                         "role": {"thing": entry.get("table", ""), "path": tuple(entry.get("parents", ())) }},
                        {"kind": "inherited", "column": prior_filter["column"], "said": "confirmed plan",
                         "meant": prior_filter["value"]}, f"Keep the confirmed filter {entry.get('name', entry['id'])} = {prior_filter['value']}.",
                        [inherited_measure_id]), "inherited"))
            for prior_group in prior_form.get("split", ()):
                if prior_group not in (cg.YEAR, cg.MONTH) and prior_group in known:
                    entry = known[prior_group]
                    provisional.append((_candidate("group", "", {"column": prior_group},
                        {"kind": "inherited", "column": prior_group, "said": "confirmed plan",
                         "meant": entry.get("name", prior_group)}, f"Keep the confirmed group {entry.get('name', prior_group)}.",
                        [inherited_measure_id]), "inherited"))
            if prior_form.get("date") and prior_form.get("year"):
                interval = cg.span(prior_form["year"], prior_form.get("month", 0))
                date_entry = known.get(prior_form["date"])
                if interval and date_entry:
                    provisional.append((_candidate("time", "",
                        {"date_column": prior_form["date"], "event": date_entry.get("name", date_entry["table"]),
                         "from": interval[0].isoformat(), "to": interval[1].isoformat()},
                        {"kind": "inherited", "column": prior_form["date"], "said": "confirmed plan",
                         "meant": date_entry.get("name", prior_form["date"])},
                        f"Keep the confirmed period on {date_entry.get('name', prior_form['date'])}.",
                        [inherited_measure_id]), "inherited"))
            if prior_form.get("top"):
                provisional.append((_candidate("order", "",
                    {"by": inherited_measure_id, "direction": "descending", "limit": prior_form["top"]},
                    {"kind": "inherited", "column": prior_form["column"], "said": "confirmed plan", "meant": "order"},
                    f"Keep the confirmed limit of {prior_form['top']}.", [inherited_measure_id]), "inherited"))
            if follow_form:
                changed_measure = any(prior_form.get(key) != follow_form.get(key) for key in ("operation", "column", "per"))
                if changed_measure:
                    changed_entry = known.get(follow_form["column"])
                    if changed_entry:
                        phrase = next((word for group in words.get("operations", {}).values() for word in group
                                       if plan_list.found(question, word)), "")
                        source = _source(question, phrase, whole) or next(
                            (span["id"] for span in whole if span["role"] == "meaning"), "")
                        provisional.append((_candidate("measure", source,
                            {"operation": follow_form["operation"], "column": follow_form["column"],
                             "counts": changed_entry.get("name", follow_form["column"]),
                             "per": follow_form.get("per") or "record",
                             "first": gm.OP_SUM if follow_form.get("per") else None},
                            {"kind": "column_name", "column": follow_form["column"], "said": phrase or question,
                             "meant": changed_entry.get("name", follow_form["column"])},
                            f"Change the measure to {follow_form['operation']} {changed_entry.get('name', follow_form['column'])}."),
                            "followup"))
                old_filters = {(item["column"], item["value"]) for item in prior_form.get("filters", ())}
                for changed_filter in follow_form.get("filters", ()):
                    pair = (changed_filter["column"], changed_filter["value"])
                    entry = known.get(pair[0])
                    if pair not in old_filters and entry:
                        source = _source(question, pair[1], whole)
                        if source:
                            provisional.append((_candidate("filter", source,
                                {"column": pair[0], "operator": "=", "value": pair[1],
                                 "role": {"thing": entry.get("table", ""), "path": tuple(entry.get("parents", ())) }},
                                {"kind": "exact_value", "column": pair[0], "said": pair[1], "meant": pair[1]},
                                f"Add filter {entry.get('name', pair[0])} = {pair[1]}.", [inherited_measure_id]), "followup"))
                if (prior_form.get("date"), prior_form.get("year"), prior_form.get("month")) != (
                        follow_form.get("date"), follow_form.get("year"), follow_form.get("month")):
                    date_entry = known.get(follow_form.get("date", ""))
                    interval = cg.span(follow_form.get("year", 0), follow_form.get("month", 0))
                    source = next((span["id"] for span in whole if re.search(r"\d", span["text"])), "")
                    if date_entry and interval and source:
                        provisional.append((_candidate("time", source,
                            {"date_column": follow_form["date"], "event": date_entry.get("name", date_entry["table"]),
                             "from": interval[0].isoformat(), "to": interval[1].isoformat()},
                            {"kind": "date_word", "column": follow_form["date"], "said": question,
                             "meant": date_entry.get("name", follow_form["date"])},
                            f"Change the period for {date_entry.get('name', follow_form['date'])}.",
                            [inherited_measure_id]), "followup"))
    setting = get_engine_setting("answer", "question_plan_choices")
    limits = {slot: int(setting) for slot in ("filter", "time", "measure", "group", "order")}
    by_slot: dict[str, list[dict[str, Any]]] = {slot: [] for slot in limits}
    for candidate, key in provisional:
        if not any(old["payload"] == candidate["payload"] and old["slot"] == candidate["slot"]
                   and old["evidence"]["kind"] == candidate["evidence"]["kind"] for old in by_slot[candidate["slot"]]):
            by_slot[candidate["slot"]].append(candidate)
    cut: dict[str, int] = {}
    result = []
    for slot, choices in by_slot.items():
        if len(choices) > limits[slot]:
            cut[slot] = len(choices) - limits[slot]
        result.extend(choices[:limits[slot]])
    reissued: dict[str, str] = {}
    for slot in limits:
        for index, candidate in enumerate((item for item in result if item["slot"] == slot), 1):
            old = candidate["id"]
            candidate["id"] = f"{slot[0]}{index}"
            if old:
                reissued[old] = candidate["id"]
    kept = []
    for candidate in result:
        if any(need not in reissued for need in candidate["needs"]):
            cut[candidate["slot"]] = cut.get(candidate["slot"], 0) + 1
            continue
        candidate["needs"] = [reissued[need] for need in candidate["needs"]]
        if candidate["slot"] == "order":
            candidate["payload"]["by"] = reissued.get(candidate["payload"].get("by", ""), candidate["payload"].get("by"))
        kept.append(candidate)
    return kept, cut


def candidates(question: str, view: Mapping[str, Any], clock: dt.date | dt.datetime,
               previous: Mapping[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build phrase-supported candidates and a per-slot count of candidates removed by the cap."""
    if isinstance(view, Mapping) and {"entries", "values", "words"} <= set(view):
        return _from_product_view(question, view, clock, previous)
    raise ValueError("a rights-filtered product view is required")


def response_schema(filter_ids: Sequence[str], time_ids: Sequence[str], measure_ids: Sequence[str], group_ids: Sequence[str],
                    order_ids: Sequence[str], span_ids: Sequence[str]) -> dict[str, Any]:
    def pick(ids: Sequence[str]) -> dict[str, Any]:
        return {"type": "string", "enum": ["none", *ids]}
    def many(ids: Sequence[str]) -> dict[str, Any]:
        return {"type": "array", "maxItems": len(ids), "items": {"type": "string", "enum": list(ids) or ["none"]}}
    fields = {"filters": many(filter_ids), "time": pick(time_ids), "measure": pick(measure_ids), "groups": many(group_ids),
              "order": pick(order_ids), "unresolved": many(span_ids)}
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def expand(choice: Mapping[str, Any], offered: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Validate closed selections and return the calculator's existing plan form."""
    expected = {"filters", "time", "measure", "groups", "order", "unresolved"}
    if set(choice) != expected:
        raise ValueError("choice fields")
    ids = {c["id"]: c for c in offered}
    if len(ids) != len(offered) or any(not isinstance(identifier, str) for identifier in ids):
        raise ValueError("duplicate offered ids")
    for key in ("filters", "groups", "unresolved"):
        if not isinstance(choice[key], list) or "none" in choice[key] or len(set(choice[key])) != len(choice[key]):
            raise ValueError("invalid list selection")
    singles = [choice["time"], choice["measure"], choice["order"]]
    if any(not isinstance(value, str) for value in singles):
        raise ValueError("invalid single selection")
    selected_ids = [*choice["filters"], *choice["groups"], *choice["unresolved"], *(x for x in singles if x != "none")]
    if len(set(selected_ids)) != len(selected_ids) or any(x not in ids for x in selected_ids):
        raise ValueError("foreign or repeated selection")
    if choice["unresolved"]:
        raise ValueError("unresolved spans")
    by_slot = {"filter": choice["filters"], "group": choice["groups"], "time": [] if choice["time"] == "none" else [choice["time"]],
               "measure": [] if choice["measure"] == "none" else [choice["measure"]],
               "order": [] if choice["order"] == "none" else [choice["order"]]}
    if not by_slot["measure"]:
        raise ValueError("missing measure")
    selected = {slot: [ids[x] for x in picks] for slot, picks in by_slot.items()}
    if any(candidate.get("slot") != slot for slot, picks in selected.items() for candidate in picks):
        raise ValueError("candidate in wrong field")
    chosen_ids = set(selected_ids)
    if any(not set(candidate.get("needs", ())) <= chosen_ids for picks in selected.values() for candidate in picks):
        raise ValueError("missing dependencies")
    for inherited in (candidate for candidate in offered if candidate.get("evidence", {}).get("kind") == "inherited"):
        slot = inherited.get("slot")
        payload = inherited.get("payload", {})
        chosen = selected.get(slot, ())
        if slot == "filter":
            kept = any(item["payload"].get("column") == payload.get("column") for item in chosen)
        elif slot == "group":
            kept = any(item["payload"].get("column") == payload.get("column") for item in chosen)
        elif slot in ("time", "order", "measure"):
            kept = bool(chosen)
        else:
            kept = True
        if not kept:
            raise ValueError("inherited plan part omitted")
    filter_columns = [candidate["payload"].get("column") for candidate in selected["filter"]]
    if len(set(filter_columns)) != len(filter_columns):
        raise ValueError("conflicting filters")
    measure = selected["measure"][0]["payload"]
    time = selected["time"][0]["payload"] if selected["time"] else {}
    filters = [{"column": c["payload"]["column"], "value": c["payload"]["value"]} for c in selected["filter"]]
    groups = [c["payload"].get("column", c["payload"].get("time_step")) for c in selected["group"]]
    order = selected["order"][0]["payload"] if selected["order"] else {}
    if order and order.get("by") not in {selected["measure"][0]["id"], measure.get("column"), measure.get("operation")}:
        raise ValueError("order measure mismatch")
    if order and order.get("direction") != "descending":
        raise ValueError("unsupported order direction")
    for candidate in selected["filter"]:
        if not {"column", "operator", "value", "role"} <= set(candidate["payload"]):
            raise ValueError("invalid filter candidate")
    if selected["time"]:
        begin, end = selected["time"][0]["payload"].get("from"), selected["time"][0]["payload"].get("to")
        if not isinstance(begin, str) or not isinstance(end, str) or not begin < end:
            raise ValueError("invalid interval")
    period_start = time.get("from", "0001-01-01") if time else "0001-01-01"
    month = int(period_start[5:7]) if time and period_start[5:7] != "01" else 0
    return {"operation": measure["operation"], "column": measure["column"], "filters": filters, "split": groups,
            "year": int(period_start[:4]) if time else 0, "month": month,
            "date": time.get("date_column", ""), "top": order.get("limit", 0),
            "per": measure.get("per", "") if measure.get("first") else ""}
