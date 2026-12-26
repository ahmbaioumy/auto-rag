"""Fail-closed semantic binding checks for candidate readings before execution."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

import sqlglot
from sqlglot import exp


_SLOTS = {"filter", "time", "measure", "group", "order"}


def _finding(rule: str, *, span: str = "", candidate: str = "", reason: str,
             effect: str = "ask", options: Sequence[str] = ()) -> dict[str, Any]:
    item: dict[str, Any] = {"rule": rule, "reason_id": reason, "effect": effect, "options": list(options)}
    if span:
        item["span"] = span
    if candidate:
        item["candidate"] = candidate
    return item


def _selected(choice: Mapping[str, Any]) -> list[str]:
    out = []
    for field in ("filters", "time", "measure", "groups", "order"):
        value = choice.get(field)
        out.extend(i for i in value if i != "none") if isinstance(value, list) else out.extend([value] if value and value != "none" else [])
    return out


def _payload(plan: Mapping[str, Any], slot: str) -> Any:
    key = {"measure": "measure", "time": "time", "filter": "filters", "group": "groups", "order": "order"}[slot]
    return plan.get(key)


def _norm(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((str(k), _norm(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(sorted((_norm(v) for v in value), key=repr))
    return value.casefold() if isinstance(value, str) else value


def _sql_agrees(plan: Mapping[str, Any], sql: str) -> bool:
    try:
        tree = sqlglot.parse_one(sql, read="tsql")
    except (sqlglot.errors.ParseError, TypeError, ValueError):
        return False
    if not isinstance(tree, exp.Select):
        return False
    measure = plan.get("measure")
    if not isinstance(measure, Mapping):
        return False
    operation = str(measure.get("operation", "")).casefold()
    operation_nodes = {"sum": exp.Sum, "avg": exp.Avg, "average": exp.Avg, "count": exp.Count,
                       "rows": exp.Count, "min": exp.Min, "max": exp.Max}
    expected = operation_nodes.get(operation)
    if expected is None or not any(isinstance(node, expected) for node in tree.find_all(expected)):
        return False
    column = str(measure.get("column", "")).rsplit(".", 1)[-1]
    if operation not in {"count", "rows"} and not any(isinstance(node, exp.Column) and node.name.casefold() == column.casefold()
                                                        for node in tree.find_all(exp.Column)):
        return False
    filters = plan.get("filters", ()) or ()
    where = tree.args.get("where")
    for item in filters:
        if not isinstance(item, Mapping) or not isinstance(where, exp.Where):
            return False
        col = str(item.get("column", "")).rsplit(".", 1)[-1].casefold()
        value = str(item.get("value", "")).casefold()
        op = str(item.get("operator", "=")).casefold()
        matches = False
        for node in where.walk():
            if not isinstance(node, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)):
                continue
            left, right = node.this, node.expression
            if isinstance(left, exp.Literal) and isinstance(right, exp.Column):
                left, right = right, left
            actual_op = {exp.EQ: "=", exp.NEQ: "!=", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<="}[type(node)]
            if isinstance(left, exp.Column) and left.name.casefold() == col and actual_op == op \
                    and isinstance(right, exp.Literal) and str(right.this).casefold() == value:
                matches = True
                break
        if not matches:
            return False
    time = plan.get("time")
    if time:
        if not isinstance(time, Mapping):
            return False
        date_column = str(time.get("date_column", "")).rsplit(".", 1)[-1].casefold()
        bounds = {str(value) for value in (time.get("from"), time.get("to")) if value}
        sql_bounds = {str(node.this) for node in tree.find_all(exp.Literal) if node.is_string}
        date_columns = {node.name.casefold() for node in tree.find_all(exp.Column)}
        if date_column not in date_columns or not bounds <= sql_bounds or len(bounds) != 2:
            return False
    where = tree.args.get("where")
    comparisons = [node for node in where.walk() if isinstance(node, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE))] \
        if isinstance(where, exp.Where) else []
    expected_comparisons = len(filters) + (2 if time else 0)
    if len(comparisons) != expected_comparisons:
        return False
    for group in plan.get("groups", ()) or ():
        identifier = str(group.get("column", "") if isinstance(group, Mapping) else group).rsplit(".", 1)[-1].casefold()
        grouping = tree.args.get("group")
        if not isinstance(grouping, exp.Group) or not any(isinstance(node, exp.Column) and node.name.casefold() == identifier
                                                          for node in grouping.find_all(exp.Column)):
            return False
    return True


def _followup_changed_slots(plan: Mapping[str, Any], previous: Mapping[str, Any]) -> set[str]:
    old = previous.get("plan")
    if not isinstance(old, Mapping):
        return set(_SLOTS)
    mapping = {"filters": "filter", "time": "time", "measure": "measure", "groups": "group", "order": "order"}
    return {slot for key, slot in mapping.items() if _norm(plan.get(key)) != _norm(old.get(key))}


def check(question: str, spans: Sequence[Mapping[str, Any]], candidates: Sequence[Mapping[str, Any]],
          choice: Mapping[str, Any], plan: Mapping[str, Any], sql: str, card: Mapping[str, Any] | str,
          previous: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Return findings unless every binding, plan, executed SQL, and card is supported and consistent."""
    findings: list[dict[str, Any]] = []
    if not all(isinstance(value, Mapping) for value in (choice, plan)):
        return [_finding("contract", reason="binding_contract_invalid", effect="refuse")]
    span_by_id = {str(item.get("id", "")): item for item in spans if isinstance(item, Mapping)}
    candidate_by_id = {str(item.get("id", "")): item for item in candidates if isinstance(item, Mapping)}
    if len(span_by_id) != len(spans) or len(candidate_by_id) != len(candidates):
        return [_finding("contract", reason="duplicate_or_invalid_ids", effect="refuse")]
    unresolved = choice.get("unresolved", ())
    if not isinstance(unresolved, (list, tuple)) or any(i not in span_by_id for i in unresolved):
        findings.append(_finding("coverage", reason="unresolved_span_invalid", effect="refuse"))
        unresolved = ()
    selected = _selected(choice)
    if len(selected) != len(set(selected)) or any(identifier not in candidate_by_id for identifier in selected):
        findings.append(_finding("choice", reason="candidate_selection_invalid", effect="refuse"))
    if set(unresolved) & {sid for identifier in selected if identifier in candidate_by_id
                         for sid in candidate_by_id[identifier].get("spans", ())}:
        findings.append(_finding("coverage", reason="unresolved_candidate_executable", effect="refuse"))
    covered: set[str] = set()
    for identifier in selected:
        item = candidate_by_id.get(identifier)
        if item is None:
            continue
        slot = item.get("slot")
        ids = item.get("spans")
        if slot not in _SLOTS or not isinstance(ids, (list, tuple)) or any(sid not in span_by_id for sid in ids):
            findings.append(_finding("candidate", candidate=identifier, reason="candidate_shape_invalid", effect="refuse"))
            continue
        evidence = item.get("evidence")
        if not isinstance(evidence, Mapping):
            findings.append(_finding("candidate", candidate=identifier, reason="evidence_missing", effect="ask"))
            continue
        for sid in ids:
            source = span_by_id[sid]
            start, end = source.get("start"), source.get("end")
            if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start \
                    or end > len(question) or question[start:end] != source.get("text"):
                findings.append(_finding("candidate", candidate=identifier, span=sid, reason="span_source_mismatch", effect="refuse"))
            covered.add(sid)
        kind = evidence.get("kind")
        if kind == "typo":
            said, meant = evidence.get("said"), evidence.get("meant")
            card_text = card.get("sentence", "") if isinstance(card, Mapping) else card
            if not isinstance(said, str) or not isinstance(meant, str) or not said or not meant \
                    or said.casefold() not in question.casefold() or meant.casefold() not in str(item.get("text", "")).casefold() \
                    or not isinstance(card_text, str) or not card_text.strip():
                findings.append(_finding("typo", candidate=identifier, reason="typo_evidence_or_card_missing", effect="ask", options=[identifier]))
            else:
                findings.append(_finding("typo", candidate=identifier, reason="typo_requires_confirmation", effect="ask", options=[identifier]))
    meaningful = {sid for sid, item in span_by_id.items() if item.get("role") == "meaning"}
    for sid in sorted(meaningful - covered - set(unresolved)):
        findings.append(_finding("coverage", span=sid, reason="meaning_span_unbound", effect="ask"))
    for sid in sorted(set(unresolved) & meaningful):
        findings.append(_finding("coverage", span=sid, reason="meaning_unresolved", effect="ask"))
    for identifier, item in candidate_by_id.items():
        if identifier not in selected:
            continue
        ids = item.get("spans", ())
        if item.get("evidence", {}).get("kind") == "inherited":
            real_follow = bool(previous and previous.get("follow") and isinstance(previous.get("plan"), Mapping))
            if not real_follow or not ids:
                findings.append(_finding("inheritance", candidate=identifier, reason="inherited_without_confirmed_followup", effect="ask"))
        elif not ids:
            findings.append(_finding("support", candidate=identifier, reason="candidate_without_question_support", effect="ask"))
    by_span: dict[str, list[str]] = {}
    for identifier, item in candidate_by_id.items():
        if item.get("slot") == "filter" and isinstance(item.get("evidence"), Mapping):
            for sid in item.get("spans", ()):
                by_span.setdefault(sid, []).append(identifier)
    for sid, identifiers in by_span.items():
        role_keys = {_norm(candidate_by_id[i].get("payload", {}).get("role")) for i in identifiers
                     if isinstance(candidate_by_id[i].get("payload"), Mapping)}
        if len(role_keys) > 1:
            findings.append(_finding("role", span=sid, reason="ambiguous_value_role", options=identifiers))
    time_spans = {sid for i in selected if candidate_by_id.get(i, {}).get("slot") == "time"
                  for sid in candidate_by_id[i].get("spans", ())}
    for identifier in selected:
        item = candidate_by_id.get(identifier, {})
        if item.get("slot") == "filter" and set(item.get("spans", ())) & time_spans:
            evidence = item.get("evidence", {})
            if not isinstance(evidence, Mapping) or evidence.get("kind") not in {"exact_value", "approved_alias", "typo"}:
                findings.append(_finding("event_filter", candidate=identifier, reason="event_span_reused_as_filter", effect="ask"))
            else:
                # A typed value on the event phrase alone is not independent restriction evidence.
                independent = any(sid not in time_spans for sid in item.get("spans", ()))
                if not independent:
                    findings.append(_finding("event_filter", candidate=identifier, reason="event_span_reused_as_filter", effect="ask"))
    measures = [candidate_by_id[i] for i in selected if candidate_by_id.get(i, {}).get("slot") == "measure"]
    for item in measures:
        payload = item.get("payload", {})
        if isinstance(payload, Mapping) and str(payload.get("operation", "")).casefold() in {"avg", "average"}:
            # An average has a specified input grain only when the selected measure supplies a per-level or first stage.
            if not payload.get("per") and not payload.get("first"):
                findings.append(_finding("average", candidate=str(item.get("id", "")), reason="average_grain_undecided", effect="ask",
                                         options=[str(c.get("id", "")) for c in candidates if c.get("slot") == "measure"]))
    for slot in _SLOTS:
        chosen_for_slot = [candidate_by_id[i] for i in selected if i in candidate_by_id and candidate_by_id[i].get("slot") == slot]
        expected = _payload(plan, slot)
        values = [item.get("payload") for item in chosen_for_slot]
        if slot == "filter":
            matches = _norm(values) == _norm(expected or ())
        elif slot == "group":
            actual = [value.get("column", value.get("time_step")) if isinstance(value, Mapping) else value for value in values]
            expected_values = [value.get("column", value.get("time_step")) if isinstance(value, Mapping) else value
                               for value in (expected or ())]
            matches = _norm(actual) == _norm(expected_values)
        else:
            matches = _norm(values[0] if values else None) == _norm(expected)
        if not matches:
            findings.append(_finding("payload", reason="candidate_plan_payload_mismatch", effect="refuse"))
    if previous and previous.get("follow"):
        changed = _followup_changed_slots(plan, previous)
        explicitly_changed = {candidate_by_id[i].get("slot") for i in selected if i in candidate_by_id}
        if changed - explicitly_changed:
            findings.append(_finding("followup", reason="unrequested_followup_change", effect="ask"))
    sentence = plan.get("sentence")
    card_sentence = card.get("sentence") if isinstance(card, Mapping) else card
    if not isinstance(sentence, str) or not sentence or card_sentence != sentence:
        findings.append(_finding("card", reason="card_sentence_mismatch", effect="refuse"))
    if not isinstance(sql, str) or not _sql_agrees(plan, sql):
        findings.append(_finding("execution", reason="plan_sql_mismatch", effect="refuse"))
    return findings






