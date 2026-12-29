"""Plain, escaped HTML for the guided Build review pages."""
from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _say(t: Callable[..., str], key: str, **values: Any) -> str:
    return _e(t(key, **values))


def _wording(question: Mapping[str, Any], t: Callable[..., str]) -> str:
    value = question.get("wording")
    if not isinstance(value, str) or not value.strip() or question.get("wording_usable") is False:
        value = t("BUILD-REVIEW-WORDING-FALLBACK")
    return _e(value)


def _question(question: Mapping[str, Any], t: Callable[..., str], guard: str, index: int, total: int,
              primary: bool = True) -> str:
    ident = str(question["id"])
    proposal = str(question["proposal_hash"])
    answer = question.get("answer") or ""
    choices = "".join('<label class="choice"><input type="radio" name="choice" value="{}"{} required>{}<span>{}</span></label>'.format(
        _e(choice["id"]), " checked" if answer == choice["id"] else "", _e(choice["label"]), _e(choice.get("consequence", "")))
        for choice in question.get("choices", ()))
    months = question.get("months", ())
    columns = question.get("columns", ())
    header = "".join("<th scope=\"col\">{}</th>".format(_e(value)) for value in months)
    cells = []
    for column in columns:
        private = column.get("private") is True
        values = (["<span>{}</span>".format(_say(t, "BUILD-REVIEW-PRIVATE-VALUE"))] if private else
                  ["<li>{}</li>".format(_e(value)) for value in column.get("values", ())])
        if not values:
            values = ["<span>{}</span>".format(_say(t, "BUILD-REVIEW-NO-EXAMPLES"))]
        cells.append('<td><strong>{}</strong><ul>{}</ul></td>'.format(_e(column.get("name", "")), "".join(values)))
    table = '<div class="table-scroll"><table><thead><tr>{}</tr></thead><tbody><tr>{}</tr></tbody></table></div>'.format(
        header, "".join(cells)) if cells else ""
    typical = question.get("typical")
    plausibility = ""
    if isinstance(typical, Mapping):
        compare = typical.get("other_months")
        converted = typical.get("converted")
        far = typical.get("far") is True
        not_comparable = typical.get("not_comparable") is True
        plausibility = '<section class="notice" aria-live="polite"><h2>{}</h2><p>{}</p><p>{}</p>{}</section>'.format(
            _say(t, "BUILD-REVIEW-TYPICAL"), _say(t, "BUILD-REVIEW-TYPICAL-VALUES", other=compare, converted=converted),
            _say(t, "BUILD-REVIEW-FAR" if far else "BUILD-REVIEW-NOT-COMPARABLE" if not_comparable
                 else "BUILD-REVIEW-CLOSE"),
            _say(t, "BUILD-REVIEW-SECOND-CHOICE") if far or not_comparable else "")
    elif question.get("typical_missing") is True:
        plausibility = '<section class="notice" role="alert"><h2>{}</h2><p>{}</p></section>'.format(
            _say(t, "BUILD-REVIEW-TYPICAL"), _say(t, "BUILD-REVIEW-TYPICAL-MISSING"))
    if question.get("example_before") is not None and question.get("example_after") is not None:
        plausibility += '<p class="calculation-example">{}</p>'.format(_say(
            t, "BUILD-REVIEW-EXAMPLE", before=question["example_before"], before_unit=question.get("example_before_unit", ""),
            after=question["example_after"], after_unit=question.get("example_after_unit", "")))
    evidence = "".join("<li>{}</li>".format(
        _say(t, "BUILD-REVIEW-PRIVATE-VALUE") if item.get("private") is True else _e(item.get("quote", "")))
        for item in question.get("evidence", ()))
    second = ('<label><input type="checkbox" name="plausibility_confirmed" value="yes" required>{}</label>'.format(
        _say(t, "BUILD-REVIEW-SECOND-CHOICE-ACK")) if isinstance(typical, Mapping)
        and (typical.get("far") is True or typical.get("not_comparable") is True) else "")
    counter = _say(t, "BUILD-REVIEW-COUNTER", left=max(total - index + 1, 0), total=total)
    return ('<article class="card" data-question="{}" data-proposal="{}"><p>{}</p><h2>{}</h2>{}{}{}'
            '<p>{}</p><form method="post" action="/admin/build-review/answer">{}'
            '<input type="hidden" name="question_id" value="{}"><input type="hidden" name="proposal_hash" value="{}">'
            '{}<label>{}<textarea name="verbatim">{}</textarea></label><button{} type="submit">{}</button></form></article>').format(
                _e(ident), _e(proposal), counter, _wording(question, t), table, plausibility,
                '<ul class="evidence">{}</ul>'.format(evidence) if evidence else "",
                _e(question.get("why") or t("BUILD-REVIEW-WHY-FALLBACK")), guard, _e(ident), _e(proposal), choices + second,
                _say(t, "BUILD-REVIEW-OTHER-LABEL"), _e(question.get("verbatim", "")),
                " disabled" if question.get("typical_missing") is True else "" if primary else ' class="secondary"',
                _say(t, "BUILD-REVIEW-SAVE"))


def page(data: Mapping[str, Any], t: Callable[..., str], csrf: str, *, index: int = 0) -> str:
    """Render count, one question, batch choice, private columns and copy consistency notice."""
    guard = '<input type="hidden" name="csrf_token" value="{}">'.format(_e(csrf))
    questions = list(data.get("questions", ()))
    open_questions = [q for q in questions if q.get("state", "open") == "open" or q.get("stale") is True
                      or q.get("state") == "answered" and q.get("editable") is True]
    stale = [q for q in questions if q.get("stale") is True]
    body = '<h1>{}</h1><p>{}</p>'.format(_say(t, "BUILD-REVIEW-HEADING"),
        _say(t, "BUILD-REVIEW-COUNT", count=data.get("pending_count", len(open_questions) + bool(data.get("clear_matches")))))
    if data.get("click_count") is not None:
        body += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-CLICKS", count=data["click_count"]))
    if stale:
        body += '<p class="notice" role="alert">{}</p>'.format(_say(t, "BUILD-REVIEW-STALE"))
    batch = list(data.get("clear_matches", ()))
    copy = data.get("copy_consistency")
    copy_unstable = isinstance(copy, Mapping) and copy.get("unstable") is True
    if batch:
        question_id = str(batch[0]["question_id"])
        items = "".join('<li><label><input type="checkbox" name="include:{}" value="yes" checked>{}</label></li>'.format(
            _e(match["target_id"]), _e(match["label"])) for match in batch if match.get("question_id") == question_id)
        body += ('<section class="card"><h2>{}</h2><form method="post" action="/admin/build-review/batch">{}'
                 '<input type="hidden" name="question_id" value="{}"><ul>{}</ul><button{} type="submit">{}</button></form></section>').format(
                     _say(t, "BUILD-REVIEW-BATCH"), guard, _e(question_id), items,
                     ' class="secondary"' if copy_unstable else "",
                     _say(t, "BUILD-REVIEW-BATCH-CONFIRM"))
    if open_questions and not batch:
        current = min(max(index, 0), len(open_questions) - 1)
        body += _question(open_questions[current], t, guard, current + 1, len(open_questions),
                          primary=not copy_unstable)
        if current:
            body += '<a class="button-link secondary" href="/admin/build-review?question={}">{}</a>'.format(
                _e(open_questions[current - 1]["id"]), _say(t, "BUILD-REVIEW-BACK"))
    private = list(data.get("private_columns", ()))
    if private:
        rows = []
        for number, column in enumerate(private):
            warning = _say(t, "BUILD-REVIEW-PRIVATE-STRONG" if column.get("strong_warning") else "BUILD-REVIEW-PRIVATE-WARNING")
            action = "close" if column.get("open") else "open"
            button = _say(t, "BUILD-REVIEW-CLOSE" if action == "close" else "BUILD-REVIEW-OPEN")
            acknowledgement = ('<label><input type="checkbox" name="acknowledged" value="yes" required>{}</label>'.format(
                _say(t, "BUILD-REVIEW-ACKNOWLEDGE")) if action == "open" else "")
            rows.append('<li><p>{}</p><p>{}</p><p>{}</p><p>{}</p><form method="post" action="/admin/build-review/private">{}'
                        '<input type="hidden" name="column_id" value="{}"><input type="hidden" name="action" value="{}">'
                        '{}<button{} type="submit">{}</button></form></li>'.format(
                _e(column.get("name", "")), _e(column.get("reason", "")), warning,
                _say(t, "BUILD-REVIEW-PRIVATE-AUDIT", who=column.get("last_opened_by", ""),
                     when=column.get("last_opened_at", "")), guard, _e(column["id"]), action,
                acknowledgement,
                "" if number == 0 and not (open_questions or batch or copy_unstable) else ' class="secondary"', button))
        body += '<section class="card"><h2>{}</h2><ul>{}</ul></section>'.format(_say(t, "BUILD-REVIEW-PRIVATE-HEADING"), "".join(rows))
    if copy_unstable:
        copy_note = (_say(t, "BUILD-REVIEW-COPY-INCONSISTENT-NOTE")
                     if copy.get("note") == "BUILD-REVIEW-COPY-INCONSISTENT-NOTE" else _e(copy.get("note", "")))
        body += '<section class="notice" role="alert"><h2>{}</h2><p>{}</p><p>{}</p>{}</section>'.format(
            _say(t, "BUILD-REVIEW-COPY-UNSTABLE"), _say(t, "BUILD-REVIEW-COPY-NOTE"),
            _say(t, "BUILD-REVIEW-COPY-KEPT-NOTE", note=copy_note),
            '<form method="post" action="/admin/build-review/use-anyway">{}<button class="secondary">{}</button></form>'.format(
                guard, _say(t, "BUILD-REVIEW-COPY-USE")))
        body += '<form method="post" action="/admin/build-review/retry">{}<button type="submit">{}</button></form>'.format(
            guard, _say(t, "BUILD-REVIEW-COPY-RETRY"))
    return body
