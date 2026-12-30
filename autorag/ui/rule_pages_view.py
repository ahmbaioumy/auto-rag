"""Small, escaped admin pages for report rules. Inputs are plain dictionaries from engine/report_rules."""
from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping

PATH = "/admin/report-rules"


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _hidden(csrf: str, **values: str) -> str:
    return "".join(f'<input type="hidden" name="{_e(n)}" value="{_e(v)}">' for n, v in {"csrf_token": csrf, **values}.items())


def _button(label: str, red: bool, name: str = "", value: str = "") -> str:
    fields = f' name="{_e(name)}" value="{_e(value)}"' if name else ""
    kind = "" if red else ' class="secondary"'
    return f'<button type="submit"{fields}{kind}>{label}</button>'


def _link(href: str, label: str, red: bool = False) -> str:
    return '<a class="button-link{}" href="{}">{}</a>'.format("" if red else " secondary", href, label)


def _row(*parts: str) -> str:
    """Buttons side by side with a gap, never touching."""
    return '<div class="button-row">{}</div>'.format("".join(parts))


def _overview(data: Mapping[str, Any], say: Callable[..., str], csrf: str, page_size: int, page: int) -> str:
    out = ["<p>{}</p>".format(_e(say("waiting", count=data["waiting"]) if data["waiting"] else say("nothing_waits")))]
    items = [(report["name"], item) for report in data["reports"] for item in report["items"]]
    shown = items[page * page_size:(page + 1) * page_size]
    red_given = False
    for report in data["reports"]:
        rows = []
        for name, item in shown:
            if name != report["name"]:
                continue
            why = f"<p>{_e(item['why'])}</p>" if item["why"] else ""
            where = f"<p>{_e(say('in_cell' if item.get('cell') else 'in_macro', macro=item['macro']))}</p>" if item["macro"] else ""
            action = ""
            if item["link"]:
                action = _link(f"{PATH}?question={_e(item['link'])}", _e(say("answer_now")), not red_given)
                red_given = True
            warn = f'<p class="notice"><strong>{_e(item["warn"])}</strong></p>' if item.get("warn") else ""
            lines = ('<details><summary class="button-link secondary">{}</summary><pre class="excel-preview">{}</pre>'
                     '</details>').format(_e(say("show_lines")), _e(item["lines"])) if item.get("lines") else ""
            rows.append('<section class="card"><h3>{}</h3><p><strong>{}</strong></p>{}{}{}{}{}</section>'.format(
                _e(item["name"]), _e(say("state_" + item["state"])), warn, why, where,
                _row(action) if action else "", lines))
        if rows:
            out.append("<h2>{}</h2>{}".format(_e(report["name"]), "".join(rows)))
    if page:
        out.append(_row(_link(f"{PATH}?page={page - 1}", _e(say("previous")))))
    if (page + 1) * page_size < len(items):
        out.append(_row(_link(f"{PATH}?page={page + 1}", _e(say("next")))))
    if data["changed"]:
        out.append('<form method="post" action="{}/publish">{}<p>{}</p>{}</form>'.format(
            PATH, _hidden(csrf), _e(say("publish_text")), _row(_button(_e(say("publish")), not red_given))))
        red_given = True
    out.append(_row(_link(f"{PATH}/add", _e(say("add")), not red_given)))
    return "".join(out)


def _question(data: Mapping[str, Any], say: Callable[..., str], csrf: str) -> str:
    sides = "".join('<section class="card"><h2>{}</h2>{}<p>{}</p></section>'.format(
        _e(side["head"]), '<p><strong style="font-size:2em">{}</strong> {}</p>'.format(_e(side["number"]), _e(side["label"]))
        if side["number"] else "", _e(side["text"])) for side in data["sides"])
    choices = data["choices"]
    buttons = "".join(  # one red button; where no answer is better than another it is "Later", the last one
        _button(_e(label), at == (len(choices) - 1 if data.get("no_default") else 0), "choice", value)
                      for at, (value, label) in enumerate(choices))
    warn = f'<p class="notice"><strong>{_e(data["warn"])}</strong></p>' if data.get("warn") else ""
    return '<h1>{}</h1>{}<p>{}</p>{}<form method="post" action="{}/answer">{}{}</form>{}'.format(
        _e(data["title"]), warn, _e(data.get("text", "")), sides, PATH, _hidden(csrf, question_id=data["id"]),
        _row(buttons), _row(_link(PATH, _e(say("back")))))


def page(data: Mapping[str, Any], say: Callable[..., str], csrf: str, page_number: int = 0, page_size: int = 25) -> str:
    screen = str(data.get("screen", "empty"))
    title = "<h1>{}</h1>".format(_e(say("title")))
    if screen == "add":
        return ('<h1>{}</h1><p>{}</p><p><strong>{}</strong></p><form method="post" action="{}/add" id="rule-add" '
                'data-upload>{}<label for="report">{}</label><input id="report" type="file" multiple>'
                '<div id="rule-files"></div>{}</form><script src="/static/report-rules.js"></script>{}').format(
            _e(say("add")), _e(say("read_detail")), _e(say("never_run")), PATH, _hidden(csrf), _e(say("file")),
            _row(_button(_e(say("add_button")), True)), _row(_link(PATH, _e(say("back")))))
    if screen == "overview":
        return title + _overview(data, say, csrf, page_size, page_number)
    if screen == "question":
        return _question(data, say, csrf)
    if screen == "no_build":
        return title + "<p>{}</p>{}".format(_e(say("no_build")), _link("/admin/sources", _e(say("to_sources")), True))
    if screen == "error":
        return title + '<p class="notice" role="alert">{}</p>{}'.format(_e(say("error")), _link(PATH, _e(say("back")), True))
    return title + "<p>{}</p><p>{}</p>{}".format(_e(say("empty")), _e(say("never_run")),
                                                  _link(f"{PATH}/add", _e(say("add")), True))
