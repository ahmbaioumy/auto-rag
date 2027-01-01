"""Plain, escaped HTML for the guided Build review pages: one screen, one red button."""
from __future__ import annotations

import re
from html import escape
from typing import Any, Callable, Mapping

from autorag.ui.admin_review_view import render_review
from autorag.ui import tick_list

PATH = "/admin/build-review"
_MONTH = "(?:January|February|March|April|May|June|July|August|September|October|November|December) \\d{4}"
_MONTH_LIST = re.compile("(?:%s, ){3,}%s" % (_MONTH, _MONTH))  # four months or more written one by one


def _e(value: Any) -> str:
    return escape(str(value), quote=True)


def _say(t: Callable[..., str], key: str, **values: Any) -> str:
    return _e(t(key, **values))


def _hidden(name: str, value: str) -> str:
    return '<input type="hidden" name="{}" value="{}">'.format(_e(name), _e(value))


def _shorter(text: Any, t: Callable[..., str]) -> tuple[str, str]:
    """(the escaped text with a long list of months cut short, the fold that shows all of them)."""
    full: list[str] = []

    def cut(found: Any) -> str:
        months = found[0].split(", ")
        full.append(found[0])
        return t("BUILD-REVIEW-MONTHS-SHORT", first=months[0], second=months[1], more=len(months) - 2)

    short = _MONTH_LIST.sub(cut, str(text))
    fold = "".join("<p>{}</p>".format(_e(months)) for months in full)
    return _e(short), "<details><summary>{}</summary>{}</details>".format(
        _say(t, "BUILD-REVIEW-SHOW-ALL"), fold) if fold else ""


def _why_private(reason: str) -> str:
    """The text key of a closed column's reason: the privacy check's own marks are not words for a person."""
    for mark, key in (("could not be judged", "UNJUDGED"), ("same column name", "SAME"), ("same meaning", "SAME"),
                      ("opaque_id", "ID"), ("name", "NAME")):
        if mark in reason:
            return "BUILD-REVIEW-REASON-" + key
    return "BUILD-REVIEW-REASON-CONTENT"


def _form(action: str, guard: str, inner: str) -> str:
    return '<form method="post" action="{}/{}">{}{}</form>'.format(PATH, action, guard, inner)


def _button(label: str, red: bool, name: str = "", value: str = "") -> str:
    named = ' name="{}" value="{}"'.format(_e(name), _e(value)) if name else ""
    return '<button type="submit"{}{}>{}</button>'.format(named, "" if red else ' class="secondary"', label)


def _link(href: str, label: str, red: bool = False) -> str:
    return '<a class="button-link{}" href="{}">{}</a>'.format("" if red else " secondary", _e(href), label)


def page(data: Mapping[str, Any], t: Callable[..., str], csrf: str) -> str:
    guard = _hidden("csrf_token", csrf)
    screen = data["screen"]
    body = '<h1>{}</h1>'.format(_say(t, "BUILD-REVIEW-HEADING"))
    if screen == "running":
        return body + '<p>{}</p>{}'.format(_say(t, "BUILD-REVIEW-RUNNING"),
                                           _link(PATH, _say(t, "BUILD-REVIEW-RELOAD"), True))
    if screen == "none":
        return body + '<p>{}</p>{}'.format(_say(t, "BUILD-REVIEW-NOT-READY"),
                                           _link("/admin/sources", _say(t, "BUILD-REVIEW-TO-SOURCES"), True))
    if screen == "key":
        return body + '<section class="notice" role="alert"><p>{}</p>{}</section>'.format(
            _say(t, "BUILD-REVIEW-KEY"), _form("retry", guard, _button(_say(t, "BUILD-REVIEW-KEY-BUILD"), True)))
    if screen == "copy":
        return body + '<section class="notice" role="alert"><h2>{}</h2><p>{}</p>{}{}</section>'.format(
            _say(t, "BUILD-REVIEW-COPY-UNSTABLE"), _say(t, "BUILD-REVIEW-COPY-NOTE"),
            _form("retry", guard, _button(_say(t, "BUILD-REVIEW-COPY-RETRY"), True)),
            _form("use-anyway", guard, _button(_say(t, "BUILD-REVIEW-COPY-USE"), False)))
    if data.get("unaligned"):
        body += '<p class="notice">{}</p>'.format(_say(t, "BUILD-REVIEW-COPY-KEPT-NOTE"))
    body += _left_out(data, t) + _totals(data.get("totals") or {}, t, guard)
    if screen == "question":
        body += _question(data, t, guard) + _kept(data, t, guard)
    elif screen == "finish":
        body += '<p>{}</p>{}'.format(_say(t, "BUILD-REVIEW-ALL-ANSWERED"),
                                     _form("finish", guard, _button(_say(t, "BUILD-REVIEW-FINISH"), True)))
        body += _answered(data, t) + _kept(data, t, guard)
    else:
        blocked = "".join("<li>{}</li>".format(_e(reason)) for reason in data.get("blocked", ()))
        if not data.get("published"):
            body += '<p class="{}">{}</p>'.format(*(("notice", _say(t, "BUILD-REVIEW-NOTHING")) if data.get("nothing")
                                                     else ("works", _say(t, "BUILD-REVIEW-READY-TEXT" if data.get(
                                                         "documents") and not data.get("tables") else "BUILD-REVIEW-READY"))))
        if data.get("documents"):
            body += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-DOCUMENTS", **data["documents"]))
        if blocked:
            body += '<section class="notice"><h2>{}</h2><ul>{}</ul></section>'.format(
                _say(t, "BUILD-REVIEW-BLOCKED"), blocked)
        body += _tables(data.get("tables"), t)
        if data.get("published") and data.get("text_only"):  # no figure to confirm
            body += '<p class="works">{}</p>'.format(_say(t, "BUILD-REVIEW-PUBLISHED-TEXT"))
        elif data.get("published"):
            body += '<p class="works">{}</p>{}'.format(_say(t, "BUILD-REVIEW-PUBLISHED"),
                                                      _link("/admin/data", _say(t, "BUILD-REVIEW-CONFIRM-FIGURES"), True))
        elif data.get("can_publish"):
            said = '<p><label><input type="checkbox" name="without" value="yes" required> {}</label></p>'.format(
                _say(t, "BUILD-REVIEW-PUBLISH-WITHOUT")) if (data.get("tables") or {}).get("left") else ""
            body += _form("publish", guard, said + _button(_say(t, "BUILD-REVIEW-PUBLISH"), True))
        body += _link("/admin", _say(t, "BUILD-REVIEW-HOME"), bool(data.get("published") and data.get("text_only")) or
                      not (data.get("published") or data.get("can_publish")))
        body += _not_in_layer(data.get("layer") or {}, t)
        body += _answered(data, t)
    body += '<p>{}</p>'.format(_link("/admin/metadata-list", _say(t, "METADATA-LIST-TITLE")))
    return body + '<p>{}</p>'.format(_link(PATH + "/private", _say(t, "BUILD-REVIEW-PRIVATE-HEADING")))


def _once(found: Any, t: Callable[..., str]) -> list[tuple[str, str]]:
    """(name, reason in plain words) of what is left out; what the copy and the layer both list stands once."""
    held: list[tuple[str, str]] = []
    for _kind, name, reason in found:
        if any(name == other or name.endswith("." + other) for other, _why in held):
            continue
        if reason.endswith("binary_value"):
            reason = t("BUILD-REVIEW-LEFT-BINARY")
        elif reason.startswith("private:"):
            reason = t("BUILD-REVIEW-LEFT-PRIVATE")
        held.append((name, reason))
    return held


def _not_in_layer(found: Mapping[str, Any], t: Callable[..., str]) -> str:
    """What the published layer lists as left out, with the reason, and its rule texts; both closed until opened."""
    body = ""
    left = _once(found.get("left_out") or (), t)
    if left:
        body += '<details><summary>{}</summary><ul>{}</ul></details>'.format(
            _say(t, "BUILD-REVIEW-LAYER-LEFT-OUT", count=len(left)),
            "".join("<li><strong>{}</strong>: {}</li>".format(_e(name), _e(reason)) for name, reason in left))
    if found.get("rules"):
        body += '<details><summary>{}</summary>{}</details>'.format(
            _say(t, "BUILD-REVIEW-LAYER-RULES", count=len(found["rules"])),
            "".join('<p><strong>{}</strong>, {}</p><pre class="excel-preview">{}</pre>'.format(_e("{} {}".format(kind, name)), _e(mark), _e(body_))
                    for kind, name, mark, body_ in found["rules"]))
    return body


def rows_page(data: Mapping[str, Any], t: Callable[..., str], csrf: str) -> str:
    """Several questions of one kind as rows, one Save."""
    body = '<h1>{}</h1><p>{}<br><strong>{}</strong></p>'.format(
        _say(t, "BUILD-REVIEW-HEADING"), _say(t, "BUILD-REVIEW-IN-STEP"),
        _say(t, "ADMIN-REVIEW-QUESTIONS", count=len(data["rows"]), total=data["left"]))
    if data.get("unaligned"):
        body += '<p class="notice">{}</p>'.format(_say(t, "BUILD-REVIEW-COPY-KEPT-NOTE"))
    body += "".join('<p class="notice" role="alert">{}</p>'.format(_e(note)) for note in data.get("notes", ()))
    body += render_review(data["rows"], data["shown_ids"], data.get("staged", {}), action=PATH + "/rows", csrf=csrf,
                          t=t, page=data.get("page", 1), pages=data.get("pages", 1), changed=data.get("changed", ()))
    body += _answered(data, t)
    body += '<p>{}</p>'.format(_link("/admin/metadata-list", _say(t, "METADATA-LIST-TITLE")))
    return body + '<p>{}</p>'.format(_link(PATH + "/private", _say(t, "BUILD-REVIEW-PRIVATE-HEADING")))


def _tables(found: Mapping[str, Any] | None, t: Callable[..., str]) -> str:
    """Every chosen table is used or named here with its reason: none disappears silently."""
    if not found:
        return ""
    body = '<p><strong>{}</strong></p>'.format(_say(t, "BUILD-REVIEW-TABLES", used=found["used"], of=found["of"]))
    if found["explains"]:
        body += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-TABLES-EXPLAIN", names=", ".join(found["explains"])))
    rows = "".join('<li><strong>{}</strong>: {}{}</li>'.format(
        _e(row["name"]), _e(row["reason"]), "" if row["at"] is None else
        " " + _link("{}?at={}".format(PATH, row["at"]), _say(t, "BUILD-REVIEW-TAKE-IN"))) for row in found["left"])
    body += ('<ul>{}</ul>'.format(rows) if rows else "")
    return body + "".join('<p><strong>{}</strong>: {}</p>'.format(_e(n["name"]), _e(n["note"])) for n in found.get("notes", ()))


def _answered(data: Mapping[str, Any], t: Callable[..., str]) -> str:
    rows = []
    for row in data.get("answered", ()):
        title, fold = _shorter(row["title"], t)
        rows.append('<li><p>{}<br><strong>{}</strong></p>{}{}</li>'.format(
            title, _e(row["answer"]), fold, _link("{}?at={}".format(PATH, row["at"]), _say(t, "BUILD-REVIEW-CHANGE"))))
    rows = "".join(rows)
    return '<details><summary>{}</summary><ul>{}</ul></details>'.format(
        _say(t, "BUILD-REVIEW-ANSWERS"), rows) if rows else ""


def _conversion(found: Mapping[str, Any], t: Callable[..., str]) -> str:
    result = found["result"]
    text = ""
    if found.get("before") is not None:
        text += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-EXAMPLE", before=found["before"], month=found["period"],
                                        after=found["after"]))
    if result == "missing":
        text += '<p><strong>{}</strong></p>'.format(_say(t, "BUILD-REVIEW-TYPICAL-MISSING"))
    else:
        text += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-TYPICAL-VALUES", other=found["typical_others"],
                                        converted=found["typical"], month=found["period"]))
        key = {"near": "BUILD-REVIEW-FIGURE-CLOSE", "far": "BUILD-REVIEW-FAR"}.get(result, "BUILD-REVIEW-NOT-COMPARABLE")
        text += '<p><strong>{}</strong></p>'.format(_say(t, key))
    return '<section class="notice"><h2>{}</h2>{}</section>'.format(_say(t, "BUILD-REVIEW-TYPICAL"), text)


def _examples(columns: list, t: Callable[..., str]) -> str:
    if not columns:
        return ""
    head = "".join('<th scope="col">{}</th>'.format(_e(c["month"])) for c in columns)
    cells = []
    for column in columns:
        if column["private"]:
            values = "<p>{}</p>".format(_say(t, "BUILD-REVIEW-PRIVATE-VALUE"))
        elif column.get("counts"):
            values = "<ul>{}</ul>".format("".join("<li>{}</li>".format(
                _say(t, "BUILD-REVIEW-EXAMPLE-TIMES", value=value, count=count)) for value, count in column["counts"]))
        elif column["values"]:
            values = "<ul>{}</ul>".format("".join("<li>{}</li>".format(_e(v)) for v in column["values"]))
        else:
            values = "<p>{}</p>".format(_say(t, "BUILD-REVIEW-NO-EXAMPLES"))
        cells.append("<td><strong>{}</strong>{}</td>".format(_e(column["name"]), values))
    return '<div class="table-scroll"><table><thead><tr>{}</tr></thead><tbody><tr>{}</tr></tbody></table></div>'.format(
        head, "".join(cells))


def _own_words(item: Mapping[str, Any], t: Callable[..., str], guard: str, identity: str) -> str:
    """The fields of "Something else"; open (and red) where a code has no known meaning."""
    other = item.get("other") or {}
    kind = other.get("type")
    if not kind:
        return ""

    def field(name: str, label: str, value: str = "", type_: str = "text", required: bool = True) -> str:
        return '<label for="f-{0}">{1}</label><input id="f-{0}" name="{0}" type="{2}" value="{3}"{4}>'.format(
            _e(name), label, type_, _e(value), " required" if required else "")

    asked = bool(other.get("unknown"))
    if kind == "factor":
        inner = field("factor", _say(t, "BUILD-REVIEW-OWN-FACTOR"))
    elif kind == "codes":
        inner = "".join(field("code:{}".format(n), _say(t, "BUILD-REVIEW-OWN-CODE", code=code), meaning,
                              required=not meaning) for n, (code, meaning) in enumerate(other["codes"]))
    elif kind == "day":
        inner = field("day", _say(t, "BUILD-REVIEW-OWN-DAY"), type_="date")
    elif kind == "names":
        inner = "".join(field("name:{}".format(n), _say(t, "BUILD-REVIEW-OWN-NAME", column=name), name)
                        for n, name in enumerate(other["names"]))
    else:
        inner = field("words", _say(t, "BUILD-REVIEW-OWN-WORDS"))
    after = '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-AFTER-" + kind.upper()))
    form = after + _form("answer", guard, identity + inner + _button(
        _say(t, "BUILD-REVIEW-OWN-SAVE"), asked, "choice", "other"))
    if asked:
        return '<section class="card">{}</section>'.format(form)
    return '<details><summary>{}</summary>{}</details>'.format(_say(t, "BUILD-REVIEW-OTHER-LABEL"), form)


_PICTURE = "data:image/png;base64,"


_WHY = ("ink_beside", "split_number", "number_form", "letters_among_digits", "total_does_not_fit", "low_confidence")


def _scan_row(cell: Mapping[str, Any], sent: Mapping[str, str] | None, t: Callable[..., str]) -> tuple[str, str]:
    """One value of a scanned page: its picture, what the readings saw, the field and its tick and X.
    Returns (the row, what is decided about it now)."""
    key = cell["key"]
    place = t("BUILD-REVIEW-SCAN-PLACE", page=cell.get("page", ""), column=cell["column"], row=cell["row"],
              name=cell.get("row_name", ""))
    shown = cell["shown"]
    if sent is None:  # as last saved; nothing is ticked before the admin does it
        value, skip = cell["value"], cell.get("skipped", False)
        mark, pick = ("ok" if cell.get("saved") and value == shown and value else ""), ""
    else:  # Save found open rows: the choices stay on the screen
        value, skip = sent.get(key, ""), "skip:" + key in sent
        mark, pick = sent.get("mark:" + key, ""), sent.get("pick:" + key, "")
    typed = value.strip()
    chosen = typed if typed and typed != shown else pick or typed
    state = "skip" if skip else "own" if chosen and chosen != shown else \
        "ok" if typed and mark == "ok" else "open"
    pictures = "".join('<img src="{}" alt="{}">'.format(_e(c), _say(t, "BUILD-REVIEW-SCAN-PICTURE"))
                       for c in cell.get("crops", ()) if str(c).startswith(_PICTURE))
    found = cell["readings"]
    said = []
    if not found:
        said.append(_say(t, "BUILD-REVIEW-SCAN-NOTHING"))
    elif cell.get("proposed"):
        said.append("<mark>{}</mark>".format(_say(t, "BUILD-REVIEW-SCAN-ONE-DIFFERS")))
    elif not cell["agree"] and len(found) == 1:
        said.append(_say(t, "BUILD-REVIEW-SCAN-ONE-READING"))
    elif not cell["agree"]:
        said.append(_say(t, "BUILD-REVIEW-SCAN-DIFFER"))
    else:
        said.append(_say(t, "BUILD-REVIEW-SCAN-AGREE", read=cell["read"]))
    if cell.get("why") in _WHY:
        said.append(_say(t, "BUILD-REVIEW-SCAN-WHY-" + cell["why"].upper().replace("_", "-")))
    if cell["look"]:
        said.append("<strong>{}</strong>".format(_say(t, "BUILD-REVIEW-SCAN-LOOK")))
    buttons = "" if cell["agree"] or not found else '<span class="picks">{}</span>'.format("".join(
        '<label class="pick"><input type="radio" name="pick:{}" value="{}"{}><span dir="auto">{}</span></label>'.format(
            _e(key), _e(text), " checked" if pick == text else "", _e(text)) for text in found))
    field = '<input id="f-{0}" name="{0}" type="text" value="{1}" aria-label="{2}" dir="auto">'.format(
        _e(key), _e(value), _e(place))
    out = '<label class="check"><input type="checkbox" name="skip:{}" value="yes"{}><span>{}</span></label>'.format(
        _e(key), " checked" if skip else "", _say(t, "BUILD-REVIEW-SCAN-SKIP"))
    marks = tick_list.icons(key, mark, place, t) if shown else '<span class="muted">{}</span>'.format(
        _say(t, "BUILD-REVIEW-SCAN-NO-PROPOSAL"))
    row = ('<tr data-row data-shown="{}"{}><th scope="row">{}</th><td><figure>{}</figure></td>'
           '<td data-label="{}"><p>{}</p>{}{}{}</td><td>{}</td></tr>').format(
        _e(shown), ' data-look="1"' if cell["look"] else "", _e(place),
        pictures or _say(t, "BUILD-REVIEW-SCAN-NOTHING"), _say(t, "BUILD-REVIEW-SCAN-CORRECT"), " ".join(said),
        buttons, field, out, marks)
    return row, state


def _scan(item: Mapping[str, Any], t: Callable[..., str], guard: str, identity: str) -> str:
    """The doubtful values of one document: one row each, nothing saved before Save."""
    sent = item.get("sent")
    rows, found = [], {"ok": 0, "no": 0, "own": 0, "skip": 0, "open": 0, "look": 0}
    for cell in item["other"]["cells"]:
        row, state = _scan_row(cell, sent, t)
        rows.append(row)
        found[state] += 1
        found["no"] += bool(sent and sent.get("mark:" + cell["key"]) == "no")
        found["look"] += state == "open" and cell["look"]
    table = '<div class="table-scroll scan-review"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        "".join('<th scope="col">{}</th>'.format(_say(t, key)) for key in
                ("BUILD-REVIEW-SCAN-HEADING", "BUILD-REVIEW-SCAN-PICTURE", "BUILD-REVIEW-SCAN-CORRECT",
                 "BUILD-REVIEW-SCAN-MARKS")), "".join(rows))
    proofs = "".join("<li>{}</li>".format(_say(t, "BUILD-REVIEW-SCAN-PROOF", column=proof["column"],
                                                    total=proof["total"], parts=", ".join(proof["parts"])))
                     for proof in item.get("proofs", ()))
    proof_list = ('<section class="notice"><h3>{}</h3><ul>{}</ul></section>'.format(
        _say(t, "BUILD-REVIEW-SCAN-PROOFS"), proofs) if proofs else "")
    if item.get("seen"):
        identity += _hidden("seen", item["seen"])
    left = ('<p class="notice" role="alert">{}</p>'.format(_say(t, "BUILD-REVIEW-SCAN-OPEN" + ("-ONE" if item["open"] == 1 else ""), count=item["open"]))
            if item.get("open") else "")
    # one form. The disabled button first: Enter in a field does nothing
    inner = (identity + '<button type="submit" class="secondary" disabled hidden></button>' + tick_list.head(t) + table +
             left + tick_list.counts(found, t) +
             '<button type="submit" name="choice" value="save" data-save>{}</button>'.format(
                 _say(t, "BUILD-REVIEW-SCAN-SAVE-BUTTON")))
    unknown = identity + _button(_say(t, "BUILD-REVIEW-SCAN-CANNOT"), False, "choice", "dont_know")
    body = '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-SCAN-HOW"))
    body += proof_list + '<form method="post" action="{}/answer" data-tick-list>{}{}</form>'.format(PATH, guard, inner)
    body += _form("answer", guard, unknown) + tick_list.SCRIPT
    if item["answer"]:
        label = t({"right": "BUILD-REVIEW-SCAN-RIGHT", "other": "BUILD-REVIEW-SCAN-SAVE"}.get(
            item["answer"], "BUILD-REVIEW-SCAN-CANNOT"))
        body += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-CURRENT", label=label))
    return body


def _total_table(columns: list, rows: list) -> str:
    return '<div class="table-scroll"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        "".join('<th scope="col">{}</th>'.format(_e(c)) for c in columns),
        "".join("<tr>{}</tr>".format("".join('<td dir="auto">{}</td>'.format(_e(v)) for v in row)) for row in rows))


def _totals(found: Mapping[str, Any], t: Callable[..., str], guard: str) -> str:
    """Lines that say total: the ones to decide with the line shown, and the ones left out, to be seen."""
    body = ""
    for row in found.get("doubt", ()):
        buttons = "".join(_button(_say(t, "BUILD-REVIEW-TOTAL-" + choice.upper()), False, "choice", choice)
                          for choice in ("total", "record"))
        body += '<section class="notice"><p>{}</p>{}{}</section>'.format(
            _say(t, "BUILD-REVIEW-TOTAL-ASK", table=row["table"], columns=", ".join(row["bad"])),
            _total_table(row["columns"], [row["row"]]), _form("totals", guard, _hidden("key", row["key"]) + buttons))
    left = found.get("left") or {}
    if left:
        body += '<details><summary>{}</summary>{}</details>'.format(
            _say(t, "BUILD-REVIEW-TOTALS-LEFT", count=sum(len(one["rows"]) for one in left.values())),
            "".join("<p><strong>{}</strong></p>{}".format(_e(name), _total_table(one["columns"], one["rows"]))
                    for name, one in left.items()))
    return body


def _left_out(data: Mapping[str, Any], t: Callable[..., str]) -> str:
    """A column of a scanned table with mixed kinds of values gets no figures: said here, with the reason."""
    rows = "".join("<li>{}</li>".format(_say(t, "BUILD-REVIEW-SCAN-MIXED", column=c["column"], table=c["table"]))
                   for c in data.get("mixed", ()))
    return '<section class="notice"><ul>{}</ul></section>'.format(rows) if rows else ""


def _kept(data: Mapping[str, Any], t: Callable[..., str], guard: str) -> str:
    """Values decided in an earlier Build and not asked again: each can be opened and changed."""
    rows = []
    for cell in data.get("kept", ()):
        place = t("BUILD-REVIEW-SCAN-PLACE", page=cell.get("page", ""), column=cell["column"], row=cell["row"],
                  name=cell.get("row_name", ""))
        pictures = "".join('<img src="{}" alt="{}">'.format(_e(c), _say(t, "BUILD-REVIEW-SCAN-PICTURE"))
                           for c in cell.get("crops", ()) if str(c).startswith(_PICTURE))
        inner = "".join(_hidden(name, str(cell[name])) for name in ("table_id", "column_id", "row")) + \
            _hidden("old", cell["held"])
        inner += '<input name="value" type="text" value="{}" aria-label="{}" dir="auto">'.format(
            _e(cell["held"]), _e(place))
        rows.append('<li><p>{}</p><figure>{}</figure>{}</li>'.format(
            _e(place), pictures, _form("kept", guard, inner + _button(_say(t, "BUILD-REVIEW-SCAN-KEPT-CHANGE"), False))))
    if not rows:
        return ""
    return '<details class="scan-review"><summary>{}</summary><p>{}</p><ul>{}</ul></details>'.format(
        _say(t, "BUILD-REVIEW-SCAN-KEPT-HEADING", count=len(rows)), _say(t, "BUILD-REVIEW-SCAN-KEPT-HOW"),
        "".join(rows))


def _question(data: Mapping[str, Any], t: Callable[..., str], guard: str) -> str:
    item = data["question"]
    body = '<p>{}<br><strong>{}</strong></p>'.format(
        _say(t, "BUILD-REVIEW-IN-STEP"),
        _say(t, "BUILD-REVIEW-CHANGING") if item["answer"] or not data["left"]
        else _say(t, "BUILD-REVIEW-PROGRESS", number=data["of"] - data["left"] + 1, total=data["of"]))
    title, fold = _shorter(item["title"] or t("BUILD-REVIEW-WORDING-FALLBACK"), t)
    body += '<article class="card"><h2>{}</h2>{}'.format(title, fold)
    if item["lines"] and not item.get("entries"):  # the list of a confirm-all question is its ticked entries
        shorter = [_shorter(line, t) for line in item["lines"]]
        body += "<ul>{}</ul>".format("".join("<li>{}{}</li>".format(line, fold) for line, fold in shorter))
    identity = _hidden("question_id", item["id"]) + _hidden("proposal_hash", item["proposal_hash"])
    back = ""
    if item.get("previous") is not None:
        back = "<p>{}</p>".format(_link("{}?at={}".format(PATH, item["previous"]), _say(t, "BUILD-REVIEW-BACK")))
    if item["stale"]:
        return body + '<p class="notice" role="alert">{}</p>{}</article>{}'.format(
            _say(t, "BUILD-REVIEW-STALE"), _link("/admin/sources", _say(t, "BUILD-REVIEW-TO-SOURCES"), True), back)
    if item.get("entries"):
        rows = "".join(
            '<div><label><input type="checkbox" name="include:{}" value="yes" checked> {}{}</label></div>'.format(
                _e(e["key"]), _say(t, "BUILD-REVIEW-ENTRY", name=e["name"], count=e["months"], table=e["table"]),
                " " + _say(t, "BUILD-M-PRIVATE-MARK") if e.get("private") else "")
            for e in item["entries"])
        inner = identity + '<p>{}</p>{}'.format(_say(t, "BUILD-REVIEW-BATCH"), rows)
        return body + _form("batch", guard, inner + _button(_say(t, "BUILD-REVIEW-BATCH-CONFIRM"), True)) + "</article>" + back
    if item["kind"] == "scan":
        return body + _scan(item, t, guard, identity) + "</article>" + back
    body += _examples(item.get("columns") or [], t)
    if item.get("conversion"):
        body += _conversion(item["conversion"], t)
    asked = bool((item.get("other") or {}).get("unknown"))
    choices = item["choices"]
    if choices and not asked:
        body += '<p><strong>{}</strong> {}</p>'.format(
            _say(t, "BUILD-REVIEW-SUGGESTED", label=choices[0]["label"]),
            _say(t, "BUILD-REVIEW-WHY-" + item["kind"].upper().replace("_", "-")))
    if asked:
        body += _own_words(item, t, guard, identity)
    buttons = "".join('<div class="choice-line">{}<p>{}</p></div>'.format(
        _button(_e(c["label"]), n == 0 and not asked, "choice", c["id"]), _e(c["consequence"]))
        for n, c in enumerate(choices))
    buttons += '<div class="choice-line">{}<p>{}</p></div>'.format(
        _button(_say(t, "BUILD-REVIEW-UNKNOWN"), not choices and not asked, "choice", "dont_know"),
        _e(item["unknown_consequence"]))
    body += _form("answer", guard, identity + buttons)
    if not asked:
        body += _own_words(item, t, guard, identity)
    if item["answer"]:
        label = next((c["label"] for c in choices if c["id"] == item["answer"]),
                     t("BUILD-REVIEW-UNKNOWN" if item["answer"] == "dont_know" else "BUILD-REVIEW-OTHER-LABEL"))
        body += '<p>{}</p>'.format(_say(t, "BUILD-REVIEW-CURRENT", label=label))
    return body + "</article>" + back


def _changes(changes: list, t: Callable[..., str]) -> str:
    """Every value that differs from the first reading: the old reading and the new value, marked with a word."""
    rows = []
    for c in changes:
        old = '<s dir="auto">{}</s>'.format(_e(c["read"])) if c["read"] else _say(t, "BUILD-REVIEW-SCAN-NOTHING")
        new = '<strong dir="auto">{}</strong>'.format(_e(c["value"])) if c["value"] else \
            "<strong>{}</strong>".format(_say(t, "BUILD-REVIEW-SCAN-SKIP"))
        rows.append('<tr class="changed"><th scope="row">{}</th><td><strong>&#9998; {}</strong></td>'
                    '<td data-label="{}">{}</td><td data-label="{}">&rarr; {}</td></tr>'.format(
                        _e(c["place"]), _say(t, "BUILD-REVIEW-SCAN-CHANGED"), _say(t, "BUILD-REVIEW-SCAN-OLD"), old,
                        _say(t, "BUILD-REVIEW-SCAN-NEW"), new))
    if not rows:
        return ""
    return '<div class="table-scroll scan-review"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        "".join('<th scope="col">{}</th>'.format(_say(t, key)) for key in
                ("BUILD-REVIEW-SCAN-HEADING", "BUILD-REVIEW-SCAN-MARKS", "BUILD-REVIEW-SCAN-OLD",
                 "BUILD-REVIEW-SCAN-NEW")), "".join(rows))


def confirm(found: Mapping[str, Any], sent: Mapping[str, str], t: Callable[..., str], csrf: str) -> str:
    """The second choice: what was typed, or a converted figure that is not near the others."""
    title, fold = _shorter(found["question"], t)
    changes = found.get("changes")
    body = '<h1>{}</h1><article class="card"><h2>{}</h2>{}<p><strong>{}</strong></p>'.format(
        _say(t, "BUILD-REVIEW-CONFIRM-HEADING"), title, fold,
        _say(t, "BUILD-REVIEW-SCAN-CHANGES" + ("-ONE" if len(changes) == 1 else ""), count=len(changes)) if changes is not None else _e(found["choice"]))
    keys = {"factor": "BUILD-REVIEW-OWN-FACTOR", "day": "BUILD-REVIEW-OWN-DAY", "words": "BUILD-REVIEW-OWN-WORDS"}
    if changes is None:
        body += "".join("<p>{}: {}</p>".format(_say(t, keys[k]) if k in keys else _e(k), _e(v))
                        for k, v in found["typed"])
    else:
        body += _changes(changes, t)
    if found.get("typed") and found["typed"][0][0] == "words":
        body += "<p>{}</p>".format(_say(t, "BUILD-REVIEW-WORDS-ONLY"))
    if found.get("conversion"):
        body += _conversion(found["conversion"], t) + "<p>{}</p>".format(_say(t, "BUILD-REVIEW-SECOND-CHOICE"))
    inner = "".join(_hidden(k, v) for k, v in sent.items() if k not in ("csrf_token", "confirmed", "confirmation_hash"))
    if found.get("confirmation_hash"):
        inner += _hidden("confirmation_hash", found["confirmation_hash"])
    inner += _hidden("confirmed", "yes") + _button(_say(t, "BUILD-REVIEW-CONFIRM"), True)
    return body + _form("answer", _hidden("csrf_token", csrf), inner) + "</article>" + \
        _link(PATH, _say(t, "BUILD-REVIEW-BACK"))


def private(columns: list | None, t: Callable[..., str], csrf: str) -> str:
    guard = _hidden("csrf_token", csrf)
    body = '<h1>{}</h1>'.format(_say(t, "BUILD-REVIEW-PRIVATE-HEADING"))
    back = _link(PATH, _say(t, "BUILD-REVIEW-BACK-TO-QUESTIONS"), True)
    if not columns:
        return body + '<p>{}</p>{}'.format(
            _say(t, "BUILD-REVIEW-PRIVATE-LATER" if columns is None else "BUILD-REVIEW-PRIVATE-NONE"), back)
    rows = []
    for column in columns:
        action = "close" if column["open"] else "open"
        inner = _hidden("column_id", column["id"]) + _hidden("action", action)
        if action == "open":
            inner += '<label><input type="checkbox" name="acknowledged" value="yes" required>{}</label>'.format(
                _say(t, "BUILD-REVIEW-ACKNOWLEDGE"))
        inner += _button(_say(t, "BUILD-REVIEW-CLOSE" if action == "close" else "BUILD-REVIEW-OPEN"), False)
        audit = ""
        if column.get("last_opened_by"):
            audit = "<p>{}</p>".format(_say(t, "BUILD-REVIEW-PRIVATE-AUDIT", who=column["last_opened_by"],
                                             when=column["last_opened_at"]))
        use = ""
        if "counted" in column:
            use = "<p>{}</p>".format(_say(t, "BUILD-REVIEW-PRIVATE-COUNTED" if column["counted"] else
                                          "BUILD-REVIEW-PRIVATE-UNUSED"))
            if not column["counted"]:
                inner = ""
        rows.append('<li class="card"><h2>{}</h2><p>{}</p>{}<p>{}</p>{}{}</li>'.format(
            _say(t, "BUILD-REVIEW-PRIVATE-NAME", column=column["name"], table=column["table"]),
            _say(t, _why_private(str(column["reason"]))) if "counted" in column else _e(column["reason"]), use,
            _say(t, "BUILD-REVIEW-PRIVATE-STRONG" if column["strong_warning"] else "BUILD-REVIEW-PRIVATE-WARNING"),
            audit, _form("private", guard, inner) if inner else ""))
    if any("counted" in column for column in columns):
        body += "<p>{}</p><p>{}</p>".format(_say(t, "BUILD-REVIEW-PRIVATE-AGAIN"),
                                            _form("retry", guard, _button(_say(t, "BUILD-REVIEW-KEY-BUILD"), False)))
    return body + '<ul class="setup-cards">{}</ul>{}'.format("".join(rows), back)
