"""run-rates36: the page on which the administrator puts a rate together by choosing (no formula is typed): what is counted or
added up above the line, what it is divided by, the conditions, a name and everyday names. "Try it" calculates it on the data
and says it as one sentence; only then "Yes, use it" is offered. Saved and removed as an admin decision (`Confirmation`, kind
"rate"); nothing is deleted."""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import rates
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _escape, _text
from autorag.ui.understood_pages import _save, collect

PATH = "/admin/rates"
_ROWS = "*rows"
_SIDES = ("top", "bottom")
_NONE = "UI-RATES-NONE"


def _limits(service: Any) -> tuple[int, int]:
    return int(service.engine_setting("rates", "max_parts")), int(service.engine_setting("rates", "max_conditions"))


def read_form(data: Mapping[str, str], service: Any) -> rates.Definition:
    """The definition the form says. An empty line is no part and no condition; a half-filled condition is kept, so that the
    check refuses it (never silently dropped)."""
    parts_most, conditions_most = _limits(service)
    sides: dict[str, list[rates.Part]] = {side: [] for side in _SIDES}
    for side in _SIDES:
        for i in range(parts_most):
            what = data.get(f"{side}{i}_what", "")
            where = []
            for j in range(conditions_most):
                column, value = data.get(f"{side}{i}_c{j}", ""), data.get(f"{side}{i}_v{j}", "").strip()
                if column or value:
                    where.append((column, data.get(f"{side}{i}_o{j}", "="), value))
            if what or where:
                sides[side].append(rates.Part(-1 if data.get(f"{side}{i}_sign") == "-" else 1,
                                              rates.ROWS if what == _ROWS else what or "?", tuple(where)))
    words = tuple(w.strip() for w in data.get("words", "").split(",") if w.strip())
    return rates.Definition(" ".join(data.get("name", "").split()), data.get("table", ""), tuple(sides["top"]),
                            tuple(sides["bottom"]), words, data.get("percent") == "1")


def name_taken(definition: rates.Definition, entries: Mapping[str, Any]) -> bool:
    """A name or everyday name another figure, column or table already answers to."""
    mine = {w.casefold() for w in (definition.name, *definition.words)}
    for entry in entries.values():
        if entry.id == definition.subject or entry.kind == gm.LINK:
            continue
        if mine & {str(n).casefold() for n in (entry.name, *(n[0] for n in entry.names))}:
            return True
    return False


def _options(choices: list[tuple[str, str]], chosen: str) -> str:
    return "".join('<option value="{}"{}>{}</option>'.format(_escape(v), " selected" if v == chosen else "", _escape(t))
                   for v, t in choices)


def _select(name: str, label: str, choices: list[tuple[str, str]], chosen: str) -> str:
    return '<select name="{}" aria-label="{}">{}</select>'.format(name, label, _options(choices, chosen))


def register(app: FastAPI, ctx: AdminContext) -> None:
    def t(key: str, **values: Any) -> str:
        return _escape(_text(ctx.config, key, **values))

    def columns_of(data: Mapping[str, Any], table: str) -> list[Any]:
        return [e for e in data["entries"].values() if e.kind == gm.COLUMN and e.table == table and e.role != gm.R_PERSONAL
                and e.id not in data["protected"]]

    def form_body(data: Mapping[str, Any], fields: Mapping[str, str], csrf: str) -> str:
        table = fields.get("table", "")
        columns = columns_of(data, table)
        parts_most, conditions_most = _limits(ctx.config)
        everything = [("", _text(ctx.config, "UI-RATES-CHOOSE"))] + [(c.column, c.name) for c in columns]
        counted = [("", _text(ctx.config, "UI-RATES-CHOOSE")), (_ROWS, _text(ctx.config, "UI-RATES-ROWS"))] + [
            (c.column, _text(ctx.config, "UI-RATES-SUM-OF", column=c.name)) for c in columns if _is_number(c)]
        signs = [("+", _text(ctx.config, "UI-RATES-ADD")), ("-", _text(ctx.config, "UI-RATES-TAKE-AWAY"))]
        comparisons = [(o, _text(ctx.config, "UI-RATES-OP-" + str(i))) for i, o in enumerate(rates.COMPARISONS)]
        blocks = []
        for side in _SIDES:
            lines = []
            for i in range(parts_most):
                prefix = f"{side}{i}_"
                line = [_select(prefix + "sign", t("UI-RATES-SIGN"), signs, fields.get(prefix + "sign", "+")) if i else "",
                        _select(prefix + "what", t("UI-RATES-WHAT"), counted, fields.get(prefix + "what", ""))]
                for j in range(conditions_most):
                    line.append('<span class="rate-condition"><span class="muted">{}</span>{}{}<input name="{}v{}" value="{}" '
                                'aria-label="{}" autocomplete="off"></span>'.format(
                                    t("UI-RATES-WHERE" if j == 0 else "UI-RATES-AND"),
                                    _select(f"{prefix}c{j}", t("UI-RATES-COLUMN"), everything, fields.get(f"{prefix}c{j}", "")),
                                    _select(f"{prefix}o{j}", t("UI-RATES-COMPARE"), comparisons, fields.get(f"{prefix}o{j}", "=")),
                                    prefix, j, _escape(fields.get(f"{prefix}v{j}", "")), t("UI-RATES-VALUE")))
                lines.append("<p>{}</p>".format(" ".join(line)))
            blocks.append("<fieldset><legend>{}</legend>{}</fieldset>".format(t("UI-RATES-" + side.upper()), "".join(lines)))
        checked = " checked" if fields.get("percent", "1") == "1" else ""
        head = ('<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="generation" value="{}">'
                '<input type="hidden" name="table" value="{}"><p><label>{} <input name="name" value="{}" required></label></p>'
                '<p><label>{} <input name="words" value="{}"></label></p>').format(
                    _escape(csrf), data["generation"], _escape(table), t("UI-RATES-NAME"), _escape(fields.get("name", "")),
                    t("UI-RATES-WORDS"), _escape(fields.get("words", "")))
        percent = '<p><label><input type="checkbox" name="percent" value="1"{}> {}</label></p>'.format(checked, t("UI-RATES-PERCENT"))
        return head + "".join(blocks) + percent

    def _is_number(column: Any) -> bool:
        return rates.check(rates.Definition("x", column.table, (rates.Part(1, column.column),), (rates.Part(),)),
                           {column.column: column.column_type}) == ""

    def body(principal: str, csrf: str, fields: Mapping[str, str], result: str = "") -> str:
        data = collect(ctx.knowledge, principal) if ctx.knowledge is not None else None
        out = "<h1>{}</h1><p>{}</p>".format(t("UI-RATES-TITLE"), t("UI-RATES-HELP"))
        if data is None:
            return out + "<p>{}</p>".format(t("UI-ADMIN-NO-DATA"))
        cards = []
        for (kind, subject), record in sorted(data["decisions"].items()):
            if kind != rates.Q_RATE or record.choice != rates.SET:
                continue
            entry = data["entries"].get(subject)
            said = _escape(entry.meaning) if entry is not None else t("UI-RATES-BROKEN")
            cards.append('<li class="card"><p><strong>{}</strong></p><p>{}</p><form method="post" action="{}/remove">'
                         '<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="generation" value="{}">'
                         '<input type="hidden" name="subject" value="{}"><button type="submit" class="secondary">{}</button>'
                         '</form></li>'.format(_escape(record.name), said, PATH, _escape(csrf), data["generation"],
                                               _escape(subject), t("UI-RATES-REMOVE")))
        out += "<ul>{}</ul>".format("".join(cards)) if cards else "<p>{}</p>".format(t(_NONE))
        tables = [("", _text(ctx.config, "UI-RATES-CHOOSE"))] + [(e.table, e.name) for e in data["tables"] if e.parts]
        out += ('<h2>{}</h2><form method="get" action="{}"><p><label>{} <select name="table">{}</select></label> '
                '<button type="submit">{}</button></p></form>').format(
                    t("UI-RATES-NEW"), PATH, t("UI-RATES-TABLE"), _options(tables, fields.get("table", "")), t("UI-RATES-OPEN"))
        if fields.get("table", "") in {v for v, _ in tables if v}:
            out += '<form method="post" action="{}/try">{}<button type="submit">{}</button></form>'.format(
                PATH, form_body(data, fields, csrf), t("UI-RATES-TRY"))
        return out + result

    def tried(admin: str, fields: Mapping[str, str]) -> tuple[rates.Definition | None, str, str]:
        """(definition, "", what the data says) or (None, the reason as a sentence, "")."""
        data = collect(ctx.knowledge, admin)
        if data is None or fields.get("generation", "") != str(data["generation"]):
            return None, _text(ctx.config, "UI-ADMIN-DATA-CHANGED"), ""
        definition = read_form(fields, ctx.config)
        if name_taken(definition, data["entries"]):
            return None, _text(ctx.config, "RATE-BAD-NAME"), ""
        entry, reason, _ = rates.entry(definition, tuple(data["entries"].values()))
        if entry is None:
            return None, _text(ctx.config, reason), ""
        call = getattr(app.state, "meanings_call", None)
        found = call("try_rate", entry.rule, admin) if call is not None else None
        if found is None:
            return None, _text(ctx.config, "UI-ADMIN-NO-DATA"), ""
        answer = found.answer
        if answer.message_id == "CAT-REFUSE-UNKNOWN":  # this administrator may not see these columns: nothing is read for them
            return None, _text(ctx.config, "RATE-NO-RIGHT"), ""
        if answer.message_id and answer.message_id != "MSG-SEM-15":  # no data is a true answer; any other refusal is not
            return None, answer.message, ""
        said = "".join("<p>{}</p>".format(_escape(line)) for line in (entry.meaning, answer.text or answer.message,
                                                                      *answer.note_texts) if line)
        return definition, "", said

    @app.get(PATH)
    async def rates_page(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        principal, token, _ = checked
        fields = {"table": request.query_params.get("table", "")}
        result = ctx.page(await run_in_threadpool(body, principal, request.cookies.get("csrf", ""), fields), 200)
        ctx.keep_session(result, token)
        return result

    @app.post(PATH + "/try")
    async def rates_try(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, fields = checked
        if ctx.knowledge is None:
            return refused(ctx, request, token, "UI-ADMIN-NO-DATA", 409)
        definition, reason, said = await run_in_threadpool(tried, admin, fields)
        csrf = request.cookies.get("csrf", "")
        if definition is None:
            shown = '<p class="card" role="alert">{}</p>'.format(_escape(reason))
        else:
            keep = "".join('<input type="hidden" name="{}" value="{}">'.format(_escape(k), _escape(v))
                           for k, v in fields.items() if k != "csrf_token")
            shown = ('<section class="card"><h2>{}</h2>{}<form method="post" action="{}/save"><input type="hidden" '
                     'name="csrf_token" value="{}">{}<button type="submit">{}</button></form></section>').format(
                         t("UI-RATES-SEEN"), said, PATH, _escape(csrf), keep, t("UI-RATES-YES"))
        result = ctx.page(await run_in_threadpool(body, admin, csrf, fields, shown), 200)
        ctx.keep_session(result, token)
        return result

    def save(admin: str, fields: Mapping[str, str]) -> str:
        definition, _reason, _said = tried(admin, fields)  # tried again: nothing untried is ever saved
        if definition is None:
            return "UI-ADMIN-DATA-CHANGED"
        return _save(ctx.knowledge, [am.Confirmation(rates.Q_RATE, definition.subject, rates.SET, table=definition.table,
                                                     name=definition.name, words=definition.words,
                                                     rule=rates.dumps(definition), by=admin)])

    def remove(admin: str, fields: Mapping[str, str]) -> str:
        data = collect(ctx.knowledge, admin)
        subject = fields.get("subject", "")
        held = data["decisions"].get((rates.Q_RATE, subject)) if data else None
        if held is None or fields.get("generation", "") != str(data["generation"]):
            return "UI-ADMIN-DATA-CHANGED"
        return _save(ctx.knowledge, [am.Confirmation(rates.Q_RATE, subject, rates.WITHDRAWN, name=held.name, rule=held.rule,
                                                     by=admin)])

    async def change(request: Request, action: str, run: Any) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, fields = checked
        if ctx.knowledge is None:
            return refused(ctx, request, token, "UI-ADMIN-NO-DATA", 409)
        outcome = await run_in_threadpool(run, admin, fields)
        if outcome != "saved":
            return refused(ctx, request, token, "UI-ADMIN-DATA-CHANGED" if outcome.startswith("MSG-") else outcome, 409)
        ctx.auth.audit_admin_action(admin, action, fields.get("name") or fields.get("subject") or "")
        return done(ctx, token, PATH + "?table=" + quote(fields.get("table", ""), safe=""))

    @app.post(PATH + "/save")
    async def rates_save(request: Request) -> Response:
        return await change(request, "rate_saved", save)

    @app.post(PATH + "/remove")
    async def rates_remove(request: Request) -> Response:
        return await change(request, "rate_removed", remove)
