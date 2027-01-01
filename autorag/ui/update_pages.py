"""Admin daily-update page; all mutations use the app-owned update service."""

from __future__ import annotations

from datetime import datetime
from html import unescape
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui.admin_pages import AdminContext, done, guard
from autorag.engine.app_update import classify_update_action, classify_update_failure
from autorag.engine.refresh_scheduler import SCHEDULE_DAILY, SCHEDULE_EVERY_HOURS, WEEKDAYS, Schedule
from autorag.engine import core_options, refresh_wire
from autorag.ui import build_review_view
from autorag.ui.server import _error_response, _escape, _text, _ui_setting


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


def _plain_time(ctx: AdminContext, raw: str) -> str:
    """`_date_time` before escaping, to be put into a text."""
    return unescape(_date_time(ctx, raw))


def _date_time(ctx: AdminContext, raw: str) -> str:
    try:
        value = datetime.fromisoformat(raw).astimezone()
        return _t(ctx, "UI-ADMIN-UPDATE-DATETIME", day=value.day, month=value.strftime("%b"),
                  year=value.year, hour=value.strftime("%H"), minute=value.strftime("%M"))
    except (ValueError, TypeError):
        return _escape(raw)


def _duration(ctx: AdminContext, start: str, end: str) -> str:
    try:
        seconds = max(0, round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()))
        minutes = round(seconds / 60)
    except (ValueError, TypeError, ArithmeticError):
        minutes = 0
    return _t(ctx, "UI-ADMIN-UPDATE-DURATION", minutes=minutes)


def _names(ctx: AdminContext, names: tuple[str, ...], empty: str) -> str:
    return _escape(", ".join(names)) if names else _t(ctx, empty)


def _folded_names(ctx: AdminContext, names: tuple[str, ...], empty: str = "UI-ADMIN-UPDATE-NO-TABLES") -> str:
    if not names:
        return _t(ctx, empty)
    summary = _t(ctx, "UI-ADMIN-UPDATE-TABLES-SUMMARY", count=len(names))
    return '<details><summary>{}</summary>{}</details>'.format(summary, _escape(", ".join(names)))


def _source(ctx: AdminContext, value: str) -> str:
    """The connection under the name the admin gave it; never an internal id or a path."""
    for entry in ctx.config.load().get("sources.sql_connections") or ():
        if isinstance(entry, dict) and str(entry.get("id") or "") == value:
            shown = str(entry.get("name") or value)
            if "/" not in shown and "\\" not in shown and ":" not in shown:
                return _escape(shown)
    return _t(ctx, "UI-ADMIN-UPDATE-SOURCE-GENERIC")


def _result(ctx: AdminContext, run: Any, open_at: str = "") -> str:
    """Completed, waiting for an answer, or did not complete with the reason in words (no message number, no table or
    column name). `open_at`: where the question this run stopped with is still open."""
    if run.result == "ok":
        if run.failure_kind == "waiting_for_answer":
            if open_at:
                return '<a href="{}">{}</a>'.format(open_at, _t(ctx, "UI-ADMIN-UPDATE-WAITING-ANSWER"))
            return _t(ctx, "UI-ADMIN-UPDATE-ASKED")
        return _t(ctx, "UI-ADMIN-UPDATE-OK")
    reason = classify_update_failure(run.failure_kind, run.message_id)
    reason = {"UI-ADMIN-UPDATE-REASON-STRUCTURE": "UI-ADMIN-UPDATE-ROW-STRUCTURE",
              "UI-ADMIN-UPDATE-REASON-UNKNOWN": "UI-ADMIN-UPDATE-ROW-UNKNOWN"}.get(reason, reason)
    return "{}<p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-ERROR"), _t(ctx, reason))


def _line(ctx: AdminContext, label: str, value: str) -> str:
    return "<p><strong>{}</strong> {}</p>".format(_t(ctx, label), value)


def _row_counts(ctx: AdminContext, run: Any, admin: str) -> str:
    """Rows of each table now and before, only of tables this person may see. The counts say nothing about changed values:
    values are read at each question."""
    lines = []
    for table, before, now in getattr(run, "table_rows", ()):
        if ctx.knowledge is None or not ctx.knowledge.may_see_any(admin, ["", "/".join((run.source_id, *table.split(".", 1)))]):
            continue
        if now is None:
            key = "UI-ADMIN-UPDATE-ROWS-NOT-COUNTED"
        elif before is None:
            key = "UI-ADMIN-UPDATE-ROWS-NEW"
        else:
            key = "UI-ADMIN-UPDATE-ROWS-SAME" if before == now else "UI-ADMIN-UPDATE-ROWS-CHANGED"
        lines.append("<li>{}</li>".format(_t(ctx, key, table=table, now=now, before=before)))
    if not lines:
        return ""
    return "<p><strong>{}</strong></p><ul>{}</ul>".format(
        _t(ctx, "UI-ADMIN-UPDATE-ROWS", at=_plain_time(ctx, run.ended_at)), "".join(lines))


def changes_notice(ctx: AdminContext, request: Request, changes: tuple[Any, ...]) -> str:
    """What changed in the data under confirmed choices, and the one button that leads to what can be done."""
    if not changes:
        return ""
    lines = "".join("<li>{}</li>".format(_t(ctx, "UI-ADMIN-UPDATE-LOST-" + item.why.upper(), place=item.place))
                    for item in changes)
    return ('<div class="error-card"><p>{}</p><ul>{}</ul><form method="post" action="/admin/update/changes">'
            '<input type="hidden" name="csrf_token" value="{}"><button class="secondary">{}</button></form></div>').format(
        _t(ctx, "UI-ADMIN-UPDATE-LOST"), lines, _escape(request.cookies.get("csrf", "")),
        _t(ctx, "UI-ADMIN-UPDATE-LOST-BUTTON"))


def structure_button(ctx: AdminContext, failed: Any) -> str:
    """The one button after a changed structure stopped an update: to where the tables are chosen."""
    if failed.failure_kind != "structure_changed":
        return ""
    return '<p><a class="button" href="/admin/sources">{}</a></p>'.format(_t(ctx, "UI-ADMIN-UPDATE-STRUCTURE-BUTTON"))


def _details(ctx: AdminContext, run: Any, admin: str = "") -> str:
    changed = "UI-ADMIN-UPDATE-NOTHING-CHANGED" if run.result == "ok" else "UI-ADMIN-UPDATE-NOT-READ"
    lines = (_line(ctx, "UI-ADMIN-UPDATE-LENGTH", _duration(ctx, run.started_at, run.ended_at))
             + _line(ctx, "UI-ADMIN-UPDATE-SOURCE", _source(ctx, run.source_id))
             + _line(ctx, "UI-ADMIN-UPDATE-TABLES-READ", _names(ctx, run.tables_read, "UI-ADMIN-UPDATE-NOT-READ"))
             + _row_counts(ctx, run, admin)
             + ("" if run.failure_kind == "waiting_for_answer" and not run.tables_changed else
                _line(ctx, "UI-ADMIN-UPDATE-TABLES-CHANGED", _names(ctx, run.tables_changed, changed))))
    return "<details><summary>{}</summary>{}</details>".format(_t(ctx, "UI-ADMIN-UPDATE-DETAILS"), lines)


def _rows(ctx: AdminContext, runs: tuple[Any, ...], admin: str = "", open_at: str = "") -> str:
    if not runs:
        return "<p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-NO-RUNS"))
    rows = []
    trigger_keys = {"start": "UI-ADMIN-UPDATE-TRIGGER-START", "daily": "UI-ADMIN-UPDATE-TRIGGER-DAILY",
                    "by_hand": "UI-ADMIN-UPDATE-TRIGGER-MANUAL", "retry": "UI-ADMIN-UPDATE-TRIGGER-RETRY"}
    for number, run in enumerate(runs):
        trigger_key = trigger_keys.get(run.trigger, "UI-ADMIN-UPDATE-TRIGGER-OTHER")
        rows.append("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            _result(ctx, run, open_at if number == 0 else ""), _date_time(ctx, run.started_at), _t(ctx, trigger_key), _details(ctx, run, admin)))
    headers = ("UI-ADMIN-UPDATE-RESULT", "UI-ADMIN-UPDATE-START", "UI-ADMIN-UPDATE-TRIGGER", "UI-ADMIN-UPDATE-DETAILS")
    head = "".join("<th>{}</th>".format(_t(ctx, key)) for key in headers)
    return '<div class="table-scroll" tabindex="0"><table class="run-table"><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
        head, "".join(rows))


def _about(ctx: AdminContext, key: str) -> str:
    """Default, recommended value and allowed range of one `refresh.*` setting, in one line."""
    metadata = _ui_setting(ctx.config, "refresh", key)
    return "<p>{} {} {}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-SETTING-DEFAULT", value=metadata["default"]),
                                    _t(ctx, "UI-ADMIN-UPDATE-SETTING-RECOMMENDED", value=metadata["recommended"]),
                                    _t(ctx, "UI-ADMIN-UPDATE-SETTING-RANGE", value=metadata["range"]))


def _input(ctx: AdminContext, key: str, label: str, value: Any, attributes: str) -> str:
    field = key.replace("_", "-")
    return '<label for="{0}">{1}</label><input id="{0}" name="{2}" value="{3}" {4} required>{5}'.format(
        field, _t(ctx, label), key, _escape(value), attributes, _about(ctx, key))


def _schedule_form(ctx: AdminContext, request: Request, schedule: Schedule) -> str:
    time_attributes = _text(ctx.config, "UI-ADMIN-UPDATE-TIME-ATTRIBUTE")
    kinds = "".join('<option value="{}"{}>{}</option>'.format(value, " selected" if schedule.kind == value else "", _t(ctx, label))
                    for value, label in ((SCHEDULE_DAILY, "UI-ADMIN-UPDATE-KIND-DAILY"),
                                         (SCHEDULE_EVERY_HOURS, "UI-ADMIN-UPDATE-KIND-HOURS")))
    days = "".join('<p><label class="check" for="day-{0}"><input id="day-{0}" type="checkbox" name="day_{0}"{1}>{2}</label></p>'.format(
        day, " checked" if day in (schedule.weekdays or WEEKDAYS) else "", _t(ctx, "UI-ADMIN-UPDATE-DAY-" + day.upper()))
        for day in WEEKDAYS)
    return ('<form method="post" action="/admin/update/schedule">'
            '<input type="hidden" name="csrf_token" value="{}"><p>{}</p>'
            '<label for="schedule-kind">{}</label><select id="schedule-kind" name="schedule_kind">{}</select>{}'
            '{}{}{}{}'
            '<fieldset><legend>{}</legend><input type="hidden" name="days_listed" value="1">{}{}</fieldset>'
            '<div class="button-row"><button class="secondary">{}</button><button class="secondary" name="reset" value="true">{}</button></div></form>').format(
        _escape(request.cookies.get("csrf", "")), _t(ctx, "UI-ADMIN-UPDATE-TIME-HELP"),
        _t(ctx, "UI-ADMIN-UPDATE-KIND"), kinds, _about(ctx, "schedule_kind"),
        _input(ctx, "daily_time", "UI-ADMIN-UPDATE-TIME", schedule.daily_time, time_attributes),
        _input(ctx, "every_hours", "UI-ADMIN-UPDATE-EVERY", schedule.every_hours, 'type="number" min="1" max="24"'),
        _input(ctx, "window_from", "UI-ADMIN-UPDATE-FROM", schedule.window_from, time_attributes),
        _input(ctx, "window_to", "UI-ADMIN-UPDATE-TO", schedule.window_to, time_attributes),
        _t(ctx, "UI-ADMIN-UPDATE-DAYS"), days, _about(ctx, "weekdays"), _t(ctx, "UI-SAVE"), _t(ctx, "UI-RESET-DEFAULT"))


def _missing_rows_form(ctx: AdminContext, request: Request, tables: tuple[str, ...]) -> str:
    """The tables the administrator chose on the data page, which lists every one of them to any administrator."""
    configured = ctx.config.engine_setting("update", "missing_rows_by_table") or {}
    default = str(ctx.config.engine_setting("update", "missing_rows"))
    options = []
    for table in tables:
        override = next((value for name, value in configured.items() if str(name).casefold() == table.casefold()), {})
        selected = str(override.get("mode") or default) if isinstance(override, dict) else default
        days = int((override.get("keeps_days") if isinstance(override, dict) else 0)
                   or ctx.config.engine_setting("update", "missing_rows_keeps_days"))
        choices = "".join('<option value="{}"{}>{}</option>'.format(
            mode, " selected" if selected == mode else "", _t(ctx, key))
            for mode, key in ((refresh_wire.MIRROR, "UI-ADMIN-UPDATE-MISSING-MIRROR"),
                              (refresh_wire.RETAIN, "UI-ADMIN-UPDATE-MISSING-RETAIN")))
        name, bounds = _escape(table), core_options.rules()["update.missing_rows_keeps_days"]
        options.append('<fieldset><legend>{0}</legend><label for="rule-{0}">{1}</label>'
                       '<select id="rule-{0}" name="mode:{0}">{2}</select><label for="days-{0}">{3}</label>'
                       '<input id="days-{0}" name="days:{0}" type="number" min="{4}" max="{5}" value="{6}"></fieldset>'.format(
                           name, _t(ctx, "UI-ADMIN-UPDATE-MISSING-RULE"), choices,
                           _t(ctx, "UI-ADMIN-UPDATE-MISSING-DAYS"), bounds.low, bounds.high, days))
    if not options:
        return ""
    return ('<section><h2>{}</h2><p>{}</p><p>{}</p><form method="post" action="/admin/update/missing-rows">'
            '<input type="hidden" name="csrf_token" value="{}">{}<button class="secondary">{}</button></form></section>').format(
        _t(ctx, "UI-ADMIN-UPDATE-MISSING-HEADING"), _t(ctx, "UI-ADMIN-UPDATE-MISSING-MIRROR-HELP"),
        _t(ctx, "UI-ADMIN-UPDATE-MISSING-RETAIN-HELP"), _escape(request.cookies.get("csrf", "")),
        "".join(options), _t(ctx, "UI-ADMIN-UPDATE-MISSING-SAVE"))


def _schedule_values(data: dict[str, str]) -> dict[str, Any] | None:
    """The `refresh.*` values the form sent; None: they can not be read, or no day is chosen. The settings check the rest."""
    values: dict[str, Any] = {key: data[key] for key in ("schedule_kind", "daily_time", "window_from", "window_to") if key in data}
    if "every_hours" in data:
        if not data["every_hours"].isdecimal():
            return None
        values["every_hours"] = int(data["every_hours"])
    if "days_listed" in data:
        values["weekdays"] = [day for day in WEEKDAYS if data.get("day_" + day)]
        if not values["weekdays"]:
            return None
    return values


def _pdf_notice(ctx: AdminContext) -> str:
    """The PDF files are updated beside the data source: a failed reading is said here too."""
    state = getattr(ctx.sources, "state", None)
    if not callable(state):
        return ""
    from autorag.engine.pdf_library import update_notice

    notice = update_notice(state(), lambda key, **values: _text(ctx.config, key, **values))
    return '<p class="error-card">{}</p>'.format(_escape(notice)) if notice else ""


def _open_at(layer: dict) -> str:
    if layer.get("question"):
        return "#update-question"
    return build_review_view.PATH if layer.get("status") == "waiting" else ""


def _source_reads(ctx: AdminContext, reads: Any) -> str:
    """Every source of the published layer: when it was last read and what came of it."""
    lines = []
    for one in reads:
        if one["kind"] == "database":  # a workbook is named by its file, a database by the admin's name for it
            name = _escape(one["name"]) if one["name"] else _source(ctx, one["id"])
        else:
            name = _escape(one["name"])
        at = _date_time(ctx, one["read_at"]) if one["read_at"] else _escape(_text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME"))
        lines.append("<li><strong>{}</strong> {}</li>".format(
            name, _t(ctx, "UI-UPDATE-READ-" + one["result"].upper().replace("_", "-"), at=unescape(at))))
    return "<h3>{}</h3><ul>{}</ul>".format(_t(ctx, "UI-UPDATE-SOURCES"), "".join(lines)) if lines else ""


def _layer_part(ctx: AdminContext, request: Request, layer: dict, csrf: str) -> str:
    """What the daily update of the published layer did last, its one sentence, and the question about rows that are gone."""
    def at(key: str) -> str:
        return _date_time(ctx, layer[key]) if layer.get(key) else _text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME")

    out = "<p>{}</p>".format(_t(ctx, "UI-UPDATE-LAYER-DATA", read=at("data_read_at"), published=at("published_at"),
                                tried=at("last_run_at")))
    status, error = layer.get("status"), layer.get("error")
    if status in ("published", "unchanged"):
        out += '<p class="notice">{}</p>'.format(_t(ctx, "UI-UPDATE-DONE-" + status.upper()))
    if status == "answered":
        out += '<p class="notice">{}</p>'.format(_t(ctx, "UI-UPDATE-ANSWERED"))
    if status in ("published", "unchanged") and layer.get("open_questions"):
        out += '<p class="notice">{}</p>'.format(_t(ctx, "UI-UPDATE-NEW-WAITING", count=layer["open_questions"]))
    if layer.get("total_rows_open"):
        out += '<p class="notice"><a href="{}">{}</a></p>'.format(
            build_review_view.PATH, _t(ctx, "UI-UPDATE-TOTAL-ROWS", count=layer["total_rows_open"]))
    if error:
        out += '<p class="error-card">{}</p>'.format(_t(ctx, error["key"], **error.get("values", {})))
    if status in ("waiting", "ready") or layer.get("open_questions"):  # published, and the new still waits
        out += '<p><a href="{}">{}</a></p>'.format(build_review_view.PATH, _t(ctx, "UI-UPDATE-WAITING-LINK"))
    out += _source_reads(ctx, layer.get("source_reads") or ())
    if layer.get("question"):
        choices = '<option value="" selected>{}</option>'.format(_t(ctx, "UI-UPDATE-ANSWER-PROMPT")) + "".join('<option value="{}">{}</option>'.format(
            choice, _t(ctx, "UI-UPDATE-ANSWER-" + choice.upper())) for choice in ("deleted", "kept"))
        out += ('<div id="update-question"><h2>{}</h2><form method="post" action="/admin/update/missing">'
                '<input type="hidden" name="csrf_token" value="{}"><label for="missing-choice">{}</label>'
                '<select id="missing-choice" name="choice" required>{}</select>'
                '<button type="submit">{}</button></form></div>').format(
            _t(ctx, "UI-ADMIN-UPDATE-WAITING-ANSWER"), csrf, _t(ctx, "UI-UPDATE-ANSWER-PROMPT"), choices,
            _t(ctx, "UI-UPDATE-ANSWER-SAVE"))
    return out


async def update_body(ctx: AdminContext, request: Request, admin: str = "") -> str:
    layer = bool(getattr(ctx.update, "layer_id", str)()) and (bool(ctx.config.load().get("sources.sql_connections"))
                                                              or ctx.update.layer.has_inputs())
    if ctx.update is None or (ctx.update.source is None and not layer):
        return "<h1>{}</h1>{}<p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _pdf_notice(ctx), _t(ctx, "UI-ADMIN-UPDATE-NO-SOURCE"))
    snapshot = await run_in_threadpool(ctx.update.snapshot)
    time_form = _schedule_form(ctx, request, snapshot["schedule"])
    action = '<form method="post" action="/admin/update/run"><input type="hidden" name="csrf_token" value="{}">' \
             '<button{}>{}</button></form>'.format(
                 _escape(request.cookies.get("csrf", "")),
                 ' class="secondary"' if (snapshot.get("layer") or {}).get("question") else "",
                 _t(ctx, "UI-ADMIN-UPDATE-RUN"))
    active = snapshot["active_data"]
    active_text = _t(ctx, "UI-ADMIN-UPDATE-ACTIVE-UNKNOWN")
    if active.get("generation") is not None:
        read_at = _date_time(ctx, active["read_at"]) if active.get("read_at") else _text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME")
        active_text = _t(ctx, "UI-ADMIN-UPDATE-ACTIVE", at=read_at) + _folded_names(ctx, tuple(active.get("tables") or ()))
    failure = ""
    failed = snapshot.get("failed")
    if failed is not None:
        reason_id = classify_update_failure(failed.failure_kind, failed.message_id)
        if failed.failure_kind == "unknown":
            reason = _text(ctx.config, reason_id, error_id=failed.message_id or "MSG-REF-04")
        elif failed.failure_kind == "structure_changed":
            reason = _text(ctx.config, reason_id, items=", ".join(failed.changed_items))
        else:
            reason = _text(ctx.config, reason_id)
        action_id = classify_update_action(failed.failure_kind, failed.message_id)
        next_step = _text(ctx.config, action_id, error_id=failed.message_id or "MSG-REF-04")
        valid_at = snapshot["active_data"].get("read_at")
        failure = "<p class=\"error-card\">{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-FAILED",
                             source=_source(ctx, failed.source_id),
                             valid_at=_date_time(ctx, valid_at) if valid_at else _text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME"),
                             next_run=_date_time(ctx, snapshot["next_run"]),
                             reason=reason,
                             next_step=next_step)) + structure_button(ctx, failed)
    running = ""
    if snapshot.get("running_since"):
        running = "<p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE-RUNNING", at=_date_time(ctx, snapshot["running_since"])))
    poll = ctx.config.engine_setting("update", "poll_wait_seconds")
    attrs = _text(ctx.config, "UI-ADMIN-UPDATE-POLL-ATTRIBUTE", seconds=poll)
    published_at = snapshot.get("published_at")
    published_text = "<p>{}</p>".format(_t(
        ctx, "UI-ADMIN-UPDATE-PUBLISHED",
        at=_date_time(ctx, published_at) if published_at else _text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME")))
    panel = '<section id="update-panel" {}>{}{}<h2>{}</h2>{}{}</section>'.format(
        attrs, running, changes_notice(ctx, request, snapshot.get("changes") or ()) + failure, _t(ctx, "UI-ADMIN-UPDATE-RUNS"),
        _rows(ctx, snapshot["runs"], admin, _open_at(snapshot.get("layer") or {})), active_text + published_text)
    layer = snapshot.get("layer")
    if layer is not None:  # one data date and one publish time: the layer's own
        said = _layer_part(ctx, request, layer, _escape(request.cookies.get("csrf", "")))
        panel = panel.replace(active_text + published_text, said)
    found = snapshot.get("summary") or {}
    if found:  # run-layer L6: one sentence after each update, with the way to what waits
        said = _t(ctx, "UI-ADMIN-UPDATE-SUMMARY", tables=found["tables"], new=found["new"], waiting=found["waiting"]) \
            if any(found.values()) else _t(ctx, "UI-ADMIN-UPDATE-SUMMARY-NONE")
        panel = panel.replace('</section>', '<p class="notice"><a href="/admin/data">{}</a></p></section>'.format(said))
    waiting = snapshot.get("new_columns") or 0
    new_columns = '<p class="notice"><a href="/admin/data">{}</a></p>'.format(
        _t(ctx, "UI-ADMIN-UPDATE-NEW-COLUMNS", count=waiting)) if waiting else ""
    held = (layer or {}).get("held_columns") or ()
    if held:
        new_columns += '<p class="notice"><a href="{}">{}</a></p>'.format(
            build_review_view.PATH, _t(ctx, "UI-UPDATE-HELD-COLUMNS", names=", ".join(held)))
    panel = panel.replace('</section>', new_columns + '</section>') if new_columns else panel
    panel = _pdf_notice(ctx) + panel
    tables = tuple(str(name) for name in (ctx.config.load().get("sources.selected_tables") or ()))
    missing_rows = _missing_rows_form(ctx, request, tables) if layer is not None else ""
    return ('<script src="/static/refresh.js" defer></script><p><a href="/admin">{}</a></p><h1>{}</h1><p>{}</p><p>{}</p>{}'
            '<h2>{}</h2>{}{}{}').format(_t(ctx, "UI-ADMIN-BACK"),
        _t(ctx, "UI-ADMIN-UPDATE" if layer is None else "UI-UPDATE-PLAN"), _t(ctx, "UI-ADMIN-UPDATE-HELP"),
        _t(ctx, "UI-ADMIN-UPDATE-NEXT", at=_date_time(ctx, snapshot["next_run"])), time_form,
        _t(ctx, "UI-ADMIN-UPDATE-RUN"), action, panel, missing_rows)


def register(app: FastAPI, ctx: AdminContext) -> None:
    @app.get("/admin/update")
    async def admin_update(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        principal, token, _data = checked
        result = ctx.page(await update_body(ctx, request, principal), 200)
        ctx.keep_session(result, token)
        return result

    @app.get("/admin/update/status")
    async def update_status(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        principal, token, _data = checked
        result = Response(await update_body(ctx, request, principal), media_type="text/html")
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/update/schedule")
    async def update_schedule(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.update is None:
            saved = False
        elif data.get("reset") == "true":
            saved = await run_in_threadpool(ctx.update.reset_schedule)
        else:
            values = _schedule_values(data)
            saved = bool(values) and await run_in_threadpool(ctx.update.set_schedule, values)
        if not saved:
            body = "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-INPUT"))
            result = ctx.page(body, 400)
            ctx.keep_session(result, token)
            return result
        ctx.auth.audit_admin_action(admin, "refresh_schedule", "refresh.schedule")
        return done(ctx, token, "/admin/update")

    @app.post("/admin/update/missing")
    async def update_missing(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        choice = str(data.get("choice") or "")
        layer = getattr(ctx.update, "layer", None) if ctx.update is not None else None
        if layer is not None and await run_in_threadpool(layer.answer, choice):
            ctx.auth.audit_admin_action(admin, "refresh_missing_rows", choice)
            await run_in_threadpool(ctx.update.request_update)
        return done(ctx, token, "/admin/update")

    @app.post("/admin/update/missing-rows")
    async def update_missing_rows(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        tables = {str(name) for name in (ctx.config.load().get("sources.selected_tables") or ())}
        current = ctx.config.engine_setting("update", "missing_rows_by_table") or {}
        updated = dict(current) if isinstance(current, dict) else {}
        valid = True
        for field, mode in data.items():
            if not field.startswith("mode:"):
                continue
            table = field.removeprefix("mode:")
            if table not in tables or mode not in (refresh_wire.MIRROR, refresh_wire.RETAIN):
                valid = False
                break
            previous, days = updated.get(table), data.get("days:" + table, "")
            chosen = {**(previous if isinstance(previous, dict) else {}), "mode": mode}
            if days.isdecimal():
                chosen["keeps_days"] = int(days)
            # "keep history" without the number of days the source keeps would keep nothing
            if mode == refresh_wire.RETAIN and not (chosen.get("keeps_days")
                                                    or ctx.config.engine_setting("update", "missing_rows_keeps_days")):
                valid = False
                break
            updated[table] = chosen
        settings_path = getattr(ctx.config, "settings_file", lambda: None)()
        valid = valid and core_options.value_allowed("update", "missing_rows_by_table", updated)
        if valid and settings_path is not None:
            core_options.write(core_options.options_file(settings_path), {"update.missing_rows_by_table": updated})
            ctx.auth.audit_admin_action(admin, "refresh_missing_rows_rule", "selected_tables")
            return done(ctx, token, "/admin/update")
        body = "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-MISSING-INPUT"))
        result = ctx.page(body, 400)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/update/changes")
    async def update_changes(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        if ctx.update is not None:
            await run_in_threadpool(ctx.update.changes_seen)
            ctx.auth.audit_admin_action(admin, "refresh_changes_seen", "configured_source")
        return done(ctx, token, "/admin/data")

    @app.post("/admin/update/run")
    async def update_now(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        accepted = ctx.update is not None and await run_in_threadpool(ctx.update.request_update)
        if not accepted:
            body = "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-UPDATE"), _t(ctx, "UI-ADMIN-UPDATE-ALREADY-RUNNING"))
            result = ctx.page(body, 409)
            ctx.keep_session(result, token)
            return result
        ctx.auth.audit_admin_action(admin, "refresh_now", "configured_source")
        return done(ctx, token, "/admin/update")
