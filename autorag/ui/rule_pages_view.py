"""Small, escaped admin pages for report rules. Inputs are plain dictionaries from rule services."""
from __future__ import annotations

import re
from html import escape
from typing import Any, Callable, Mapping

PATH = "/admin/report-rules"


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _say(t: Callable[..., str], key: str, **values: Any) -> str:
    return _e(t(key, **values))


def _button(label: str, red: bool, name: str = "", value: str = "") -> str:
    fields = f' name="{_e(name)}" value="{_e(value)}"' if name else ""
    return f'<button type="submit"{fields}{"" if red else " class=\"secondary\""}>{label}</button>'


def red_button_count(html: str) -> int:
    page = re.sub(r"<details\b.*?</details>", "", html, flags=re.S)
    return sum("secondary" not in attrs for attrs in re.findall(r"<button([^>]*)>", page)) + sum(
        "secondary" not in attrs for attrs in re.findall(r'<a class="button-link([^\"]*)"', page))


def _rule_rows(rules: list[Mapping[str, Any]], t: Callable[..., str], page: int, page_size: int) -> str:
    start = page * page_size
    shown = rules[start:start + page_size]
    groups: dict[str, list[str]] = {"understood": [], "needs_answer": [], "unreadable": []}
    for rule in shown:
        state = str(rule.get("state", "unreadable"))
        bucket = state if state in groups else "unreadable"
        detail = ""
        if rule.get("reason"):
            detail = " <span>{}</span>".format(_e(rule["reason"]))
        groups[bucket].append("<li>{}{}</li>".format(_e(rule.get("name", "")), detail))
    labels = {"understood": "understood", "needs_answer": "answer", "unreadable": "unreadable"}
    content = "".join('<section class="card"><h2>{}</h2><ul>{}</ul></section>'.format(
        _say(t, labels[state]), "".join(rows)) for state, rows in groups.items() if rows)
    last = (len(rules) - 1) // page_size if rules else 0
    links = []
    if page:
        links.append(f'<a class="button-link secondary" href="{PATH}?page={page - 1}">{_say(t, "previous")}</a>')
    links.append("<span>{}</span>".format(_say(t, "page", current=page + 1)))
    if page < last:
        links.append(f'<a class="button-link secondary" href="{PATH}?page={page + 1}">{_say(t, "next")}</a>')
    return content + '<nav aria-label="{}">{}</nav>'.format(_say(t, "rules_navigation"), " ".join(links))


def _overview(data: Mapping[str, Any], t: Callable[..., str], page: int, page_size: int, step_limit: int) -> str:
    reports = data.get("reports", ())
    if not reports:
        return "<p>{}</p>".format(_say(t, "empty"))
    out = []
    for report in reports:
        steps = "".join("<li>{}</li>".format(_e(step)) for step in list(report.get("steps", ()))[:step_limit])
        counts = "<dl><dt>{}</dt><dd>{}</dd><dt>{}</dt><dd>{}</dd><dt>{}</dt><dd>{}</dd></dl>".format(
            _say(t, "understood"), _e(report.get("understood", 0)), _say(t, "answer"),
            _e(report.get("needs_answer", 0)), _say(t, "unreadable"), _e(report.get("unreadable", 0)))
        reasons = "".join("<li>{}</li>".format(_e(reason)) for reason in report.get("reasons", ()))
        private = "<p><strong>{}</strong>: {}</p>".format(_say(t, "private"), _say(t, "private_detail")) \
            if report.get("private") else ""
        original = ""
        if report.get("original") and not report.get("private"):
            original = '<details><summary>{}</summary><pre>{}</pre></details>'.format(
                _say(t, "show_original"), _e(report["original"]))
        body = '<article class="card"><h2>{}</h2><h3>{}</h3><ol>{}</ol>{}<ul>{}</ul>{}{}</article>'.format(
            _e(report.get("name", "")), _say(t, "steps"), steps, counts, reasons, private,
            _rule_rows(list(report.get("rules", ())), t, page, page_size) if report.get("rules") else original)
        out.append(body)
    return "".join(out)


def page(data: Mapping[str, Any], t: Callable[..., str], csrf: str, page_number: int,
         page_size: int, step_limit: int) -> str:
    screen = str(data.get("screen", "empty"))
    if screen == "add":
        return '<h1>{}</h1><form method="post" enctype="multipart/form-data" action="{}/add">'.format(
            _say(t, "add"), PATH) + '<input type="hidden" name="csrf_token" value="{}">'.format(_e(csrf)) + \
            '<label for="report">{}</label><input id="report" name="report" type="file">'.format(
                _say(t, "file")) + '<label for="folder">{}</label><input id="folder" name="folder" type="file" webkitdirectory multiple>'.format(
                _say(t, "folder")) + '<h2>{}</h2><p>{}</p><p><strong>{}</strong></p>'.format(
                    _say(t, "read"), _say(t, "read_detail"), _say(t, "never_run")) + \
            _button(_say(t, "add_button"), True) + "</form>"
    if screen == "overview":
        body = "<h1>{}</h1>{}".format(_say(t, "overview"), _overview(data, t, page_number, page_size, step_limit))
        return body + f'<a class="button-link" href="{PATH}/add">{_say(t, "add")}</a>'
    if screen == "question":
        sides = "".join('<section class="card"><h2>{}</h2><p>{}</p></section>'.format(
            _say(t, label), _e(data.get(key, ""))) for label, key in (("report_a", "left"), ("report_b", "right")))
        title = _e(data.get("title", ""))
        today = "<p>{}</p>".format(_e(data["today"])) if data.get("today") else ""
        return '<h1>{}</h1><h2>{}</h2>{}{}<form method="post" action="{}/answer">'.format(
            _say(t, "question"), title, today, sides, PATH) + \
            '<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="question_id" value="{}">'.format(
                _e(csrf), _e(data.get("id", ""))) + "".join(
                    _button(_say(t, key), key == "yes", "choice", key) for key in ("yes", "no", "later")) + "</form>"
    if screen == "comparison":
        rows = "".join("<tr><th>{}</th><td>{}</td></tr>".format(_say(t, key), _e(data.get(field, ""))) for key, field in (
            ("saved", "saved"), ("calculated", "calculated"), ("difference", "difference"), ("place", "place")))
        reasons = "".join("<li>{}</li>".format(_e(reason)) for reason in data.get("possible_reasons", ()))
        same = '<p><strong>{}</strong> {}</p>'.format(_say(t, "same"), _say(t, "same_note")) if data.get("same") else ""
        return '<h1>{}</h1>{}<table>{}</table><h2>{}</h2><ul>{}</ul>{}'.format(
            _say(t, "comparison"), same, rows, _say(t, "possible"), reasons, _back(t))
    if screen == "private":
        return '<h1>{}</h1><p>{}</p>{}'.format(_say(t, "private"), _say(t, "private_detail"), _back(t))
    if screen == "error":
        return '<h1>{}</h1><p class="notice" role="alert">{}</p>{}'.format(
            _say(t, "overview"), _say(t, "error"), _cta(t))
    return '<h1>{}</h1><p>{}</p>{}'.format(_say(t, "overview"), _say(t, "empty"), _cta(t))


def _cta(t: Callable[..., str]) -> str:
    return '<a class="button-link" href="{}/add">{}</a>'.format(PATH, _say(t, "add"))


def _back(t: Callable[..., str]) -> str:
    return '<a class="button-link" href="{}">{}</a>'.format(PATH, _say(t, "back"))
