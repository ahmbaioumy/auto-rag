"""The admin looks at what the app will read, before a Build: tables, workbook, PDF files, web pages.

Read only. The values come from source_preview (private ones already covered); here they are only escaped and laid out.
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import quote_plus

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine.source_preview import (configured_preview_limits, configured_privacy_policy, preview_file,
                                           preview_sql_tables, preview_web, read_sql_table)
from autorag.ui.admin_pages import AdminContext, done, guard
from autorag.ui.server import _text

PAGE = "/admin/sources/preview"
Say = Callable[..., str]  # message key -> escaped words


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _frame(t: Say, min_font_px: int, body: str, back: str = "") -> str:
    links = ('<p><a href="{}">{}</a></p>'.format(PAGE, t("UI-SOURCE-PREVIEW-ALL")) if back else "")
    links += '<p><a href="/admin/sources">{}</a></p>'.format(t("UI-SOURCE-PREVIEW-RETURN"))
    # the layout rules are in static/app.css: the app's security header lets no inline style work
    return ('<style>.source-preview,.source-preview *{{font-size:max({px}px,1em)}}</style>'
            '<div class="admin-forms source-workflow source-preview"><h1>{title}</h1><p>{readonly}</p>{body}{links}</div>'
            ).format(px=int(min_font_px), title=t("UI-SOURCE-PREVIEW-TITLE"), readonly=t("UI-SOURCE-PREVIEW-READONLY"),
                     body=body, links=links)


def why(t: Say, reason: Any) -> str:
    """A reader's reason code in plain words; a sentence that is already written stays as it is."""
    if isinstance(reason, (list, tuple)):
        return " ".join(why(t, item) for item in reason)
    text = str(reason or "")
    if " " in text:
        return esc(text)
    key = "UI-SOURCE-PREVIEW-WHY-" + text
    said = t(key)
    return t("UI-SOURCE-PREVIEW-WHY-other") if said.startswith("[") or said == esc(key) else said


def _kind_words(t: Say, kind: str) -> str:
    kind = str(kind).casefold()
    if any(part in kind for part in ("date", "time")):
        return t("UI-SOURCE-PREVIEW-KIND-DATE")
    if any(part in kind for part in ("int", "dec", "num", "real", "float", "double", "money")):
        return t("UI-SOURCE-PREVIEW-KIND-NUMBER")
    if "bool" in kind or kind == "bit":
        return t("UI-SOURCE-PREVIEW-KIND-YESNO")
    return t("UI-SOURCE-PREVIEW-KIND-TEXT")


def render_grid(table: Mapping[str, Any], t: Say) -> str:
    """One table: what is covered, then column names with their kind and the first rows."""
    columns = table.get("columns") or ()
    covered = [column["name"] for column in columns if column.get("covered")]
    out = []
    if covered:
        out.append('<p><strong>{}</strong></p>'.format(t("UI-SOURCE-PREVIEW-COVERED", names=", ".join(covered))))
    rows = []
    for row in table.get("rows") or ():
        cells = []
        for column, value in zip(columns, row):
            if column.get("covered"):
                cells.append("<td><em>{}</em></td>".format(t("UI-SOURCE-PREVIEW-HIDDEN")))
            elif isinstance(value, Mapping):  # a cell the reader could not use
                cells.append("<td><em>{}</em></td>".format(why(t, value.get("broken"))))
            else:
                cells.append("<td>{}</td>".format("" if value is None else esc(value)))
        rows.append("<tr>{}</tr>".format("".join(cells)))
    head = "".join('<th>{}<br><small>{}</small></th>'.format(esc(column["name"]), _kind_words(t, column["type"]))
                   for column in columns)
    if columns:
        out.append('<div class="scroll" tabindex="0"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'.format(
            head, "".join(rows)))
        out.append("<p>{}</p>".format(t("UI-SOURCE-PREVIEW-SHOWN", count=len(rows)) if rows
                                      else t("UI-SOURCE-PREVIEW-NO-ROWS")))
    return "".join(out)


def _unreadable(t: Say, result: Mapping[str, Any]) -> str:
    return '<p role="alert"><strong>{}</strong> {}</p>'.format(t("UI-SOURCE-PREVIEW-UNREADABLE"),
                                                              why(t, result.get("reason")))


def _lines(t: Say, lines: Sequence[str]) -> str:
    if not lines:
        return ""
    return "<h3>{}</h3>{}".format(t("UI-SOURCE-PREVIEW-FIRST-LINES"),
                                  "".join("<p>{}</p>".format(esc(line)) for line in lines))


def _notes(t: Say, notes: Sequence[str]) -> str:
    out = []
    for note in notes:
        key = "UI-SOURCE-PREVIEW-NOTE-" + str(note).split(":")[0]
        said = t(key)
        if not said.startswith("[") and said != esc(key):
            out.append("<p>{}</p>".format(said))
    return "".join(dict.fromkeys(out))


def render_table(result: Mapping[str, Any], t: Say, min_font_px: int, choice: str = "") -> str:
    body = "<h2>{}</h2>".format(esc(result.get("name") or ""))
    if result.get("unreadable"):
        return _frame(t, min_font_px, body + _unreadable(t, result), back=PAGE)
    count = result.get("row_count") or {}
    body += "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-ROWS", count="{:,}".format(count["value"])) if "value" in count
                               else t("UI-SOURCE-PREVIEW-ROWS-UNKNOWN"))
    body += choice + render_grid(result, t)
    return _frame(t, min_font_px, body, back=PAGE)


def render_file(result: Mapping[str, Any], t: Say, min_font_px: int, choice: str = "", after: str = "") -> str:
    """A workbook, delimited file, PDF file or web address."""
    body = "<h2>{}</h2>".format(esc(result.get("source") or ""))
    if result.get("unreadable"):
        # a chosen file nobody can read is never said to be used
        choice = choice.replace(t("UI-SOURCE-PREVIEW-USED"), t("UI-SOURCE-PREVIEW-USED-BROKEN"), 1)
        return _frame(t, min_font_px, body + _unreadable(t, result) + choice, back=PAGE)
    body += choice
    kind = result.get("kind")
    if kind == "csv":
        sep = {",": "UI-SOURCE-PREVIEW-SEP-COMMA", ";": "UI-SOURCE-PREVIEW-SEP-SEMICOLON",
               "\t": "UI-SOURCE-PREVIEW-SEP-TAB", "|": "UI-SOURCE-PREVIEW-SEP-BAR"}.get(result.get("delimiter"))
        if sep:
            body += "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-CSV", separator=_plain(t(sep)),
                                         encoding=result.get("encoding") or ""))
    if kind == "excel":
        items = "".join("<li>{}{}</li>".format(esc(sheet["name"]),
                                               " — <strong>{}</strong>".format(t("UI-SOURCE-PREVIEW-SHEET-HIDDEN"))
                                               if sheet["hidden"] else "") for sheet in result.get("sheets") or ())
        body += "<h3>{}</h3><ul>{}</ul>".format(t("UI-SOURCE-PREVIEW-SHEETS"), items)
    if kind == "pdf":
        body += "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-PAGES", count=result.get("page_count", 0)))
    body += _notes(t, result.get("notes") or ())
    hidden = {sheet["name"] for sheet in result.get("sheets") or () if sheet["hidden"]}
    for table in result.get("tables") or ():
        place = table.get("place") or {}
        if kind == "excel":
            title = t("UI-SOURCE-PREVIEW-AT-SHEET", sheet=place.get("sheet") or "", region=place.get("region") or "")
        elif kind == "pdf":
            title = t("UI-SOURCE-PREVIEW-AT-PAGE", page=place.get("page") or "")
        else:
            title = t("UI-SOURCE-PREVIEW-TABLE-FOUND")
        if kind == "excel" and place.get("sheet") in hidden:  # its table is never mistaken for one the app uses
            title = "{} — {}".format(title, t("UI-SOURCE-PREVIEW-SHEET-HIDDEN"))
        rows = t("UI-SOURCE-PREVIEW-ROWS", count="{:,}".format(table.get("row_count") or 0))
        body += "<h3>{}</h3><p>{}</p>{}".format(title, rows, render_grid(table, t))
    for page in result.get("pages") or ():
        if kind == "pdf":
            body += "<h3>{}</h3>".format(t("UI-SOURCE-PREVIEW-AT-PAGE", page=page["number"]))
            if page["state"] == "no_text":
                body += "<p><strong>{}</strong></p>".format(t("UI-SOURCE-PREVIEW-SCANNED"))
            elif page["state"] == "blank":
                body += "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-BLANK"))
            if page.get("lines_covered"):
                body += "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-LINES-COVERED"))
        else:
            body += "<h3>{}</h3><p dir=\"ltr\">{}</p><p>{}</p>".format(
                esc(page["title"] or page["address"]), esc(page["address"]),
                t("UI-SOURCE-PREVIEW-WEB-READ", time=page["read_at"], length="{:,}".format(page["length"])))
            if page["state"] != "read":
                body += '<p role="alert">{}</p>'.format(why(t, page.get("reason") or "other"))
            for table in page.get("tables") or ():
                body += render_grid(table, t)
        body += _lines(t, page.get("first_lines") or ())
    body += _lines(t, result.get("first_lines") or ())
    return _frame(t, min_font_px, body + after, back=PAGE)


def _plain(escaped: str) -> str:
    return html.unescape(escaped)


def choice_form(t: Say, csrf: str, kind: str, name: str, used: bool, connection: str = "") -> str:
    """The present state and the one button that changes it; the choice is stored where the Sources page stores it."""
    hidden = "".join('<input type="hidden" name="{}" value="{}">'.format(key, esc(value)) for key, value in (
        ("kind", kind), ("name", name), ("connection", connection), ("use", "0" if used else "1")))
    return ('<strong>{}</strong><form method="post" action="{}/choose">{}{}<button class="secondary">{}</button></form>'
            ).format(t("UI-SOURCE-PREVIEW-USED" if used else "UI-SOURCE-PREVIEW-LEFT"), PAGE, csrf, hidden,
                     t("UI-SOURCE-PREVIEW-LEAVE" if used else "UI-SOURCE-PREVIEW-USE"))


def _pdf_choice(t: Say, csrf: str, name: str, used: bool, readable: bool | None) -> str:
    """A chosen PDF file is said to be used only after somebody opened it and it could be read."""
    said = choice_form(t, csrf, "pdf", name, used)
    if not used or readable:
        return said
    key = "UI-SOURCE-PREVIEW-NOT-OPENED" if readable is None else "UI-SOURCE-PREVIEW-USED-BROKEN"
    return said.replace(t("UI-SOURCE-PREVIEW-USED"), t(key), 1)


def _item(label: str, href: str, choice: str) -> str:
    return '<li><a href="{}">{}</a> — {}</li>'.format(esc(href), esc(label), choice)


def render_catalog(t: Say, csrf: str, min_font_px: int, *, tables: Mapping[str, Any] | None, chosen: set[str],
                   connection: str = "", search: str = "", workbook: str = "", folder_files: Sequence[str] = (),
                   chosen_files: Sequence[str] = (), web: Sequence[Mapping[str, str]] = (), problem: str = "",
                   connections: Sequence[Mapping[str, str]] = (), read: Mapping[str, bool] | None = None) -> str:
    body = '<p role="alert">{}</p>'.format(why(t, problem)) if problem else ""
    if workbook:
        body += '<h2>{}</h2><p><a href="{}?excel=1">{}</a></p><p>{}</p>'.format(
            t("UI-SOURCE-PREVIEW-WORKBOOK"), PAGE, esc(workbook), t("UI-SOURCE-PREVIEW-WORKBOOK-CHOOSE"))
    if tables is not None:
        items = "".join(_item(
            row["name"], "{}?connection={}&table={}".format(PAGE, quote_plus(connection), quote_plus(str(row["name"]))),
            "{} {}".format(t("UI-SOURCE-PREVIEW-COLUMN-COUNT", count=row.get("columns", 0)),
                           choice_form(t, csrf, "table", str(row["name"]), row["name"] in chosen, connection)))
            for row in tables["tables"])
        links = []
        for step, key in ((-1, "UI-SOURCE-PREVIEW-PREVIOUS"), (1, "UI-SOURCE-PREVIEW-NEXT")):
            target = tables["page"] + step
            if 0 <= target < tables["page_count"]:
                links.append('<a href="{}?connection={}&amp;search={}&amp;page={}">{}</a>'.format(
                    PAGE, quote_plus(connection), quote_plus(search), target, t(key)))
        if len(connections) > 1:
            body += "<p>{}</p>".format(" · ".join(
                "<strong>{}</strong>".format(esc(c["name"])) if c["id"] == connection else
                '<a href="{}?connection={}">{}</a>'.format(PAGE, quote_plus(c["id"]), esc(c["name"]))
                for c in connections))
        body += ('<h2>{}</h2><form method="get" action="{}"><input type="hidden" name="connection" value="{}">'
                 '<label for="preview-search">{}</label><input id="preview-search" name="search" value="{}">'
                 '<button class="secondary">{}</button></form><p>{}</p><ul>{}</ul><p>{}</p>').format(
            t("UI-SOURCE-PREVIEW-TABLES"), PAGE, esc(connection), t("UI-SOURCE-PREVIEW-SEARCH"), esc(search),
            t("UI-SOURCE-PREVIEW-SEARCH-BUTTON"),
            t("UI-SOURCE-PREVIEW-TOTAL", count=tables["total"], page=tables["page"] + 1, pages=tables["page_count"]),
            items, " ".join(links))
    if folder_files:
        body += "<h2>{}</h2><ul>{}</ul>".format(t("UI-SOURCE-PREVIEW-PDFS"), "".join(
            _item(name, "{}?pdf={}".format(PAGE, quote_plus(name)),
                  _pdf_choice(t, csrf, name, name in chosen_files, (read or {}).get(name))) for name in folder_files))
    if web:
        body += "<h2>{}</h2><ul>{}</ul>".format(t("UI-SOURCE-PREVIEW-WEB"), "".join(
            _item(row["address"], "{}?web={}".format(PAGE, row["key"]),
                  choice_form(t, csrf, "web", row["key"], True)) for row in web))
    if not (workbook or tables or folder_files or web or problem):
        body += "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-NOTHING"))
    return _frame(t, min_font_px, body)


def _visible_tables(controller: Any, connection: str) -> list[dict[str, Any]]:
    """The connection's tables without the ones no page may show (left out by the settings, the sign-in table)."""
    cfg = controller.svc.load()
    closed = {str(name).casefold() for name in (cfg.get("auto_build.excluded_tables") or [])}
    closed.add(str(cfg.get("auth.users_table") or "").casefold())
    return [row for row in controller.list_tables(connection)
            if str(row.get("name") or "").casefold() not in closed
            and str(row.get("name") or "").rsplit(".", 1)[-1].casefold() not in closed]


def _pdf_folder(controller: Any) -> dict[str, Any]:
    folder = str(controller.state().get("pdf_folder") or "")
    if not folder:
        return {"folder": "", "files": [], "selected": []}
    try:
        found = controller.preview_pdf_folder(folder)
    except Exception:
        return {"folder": "", "files": [], "selected": []}
    return {"folder": found["folder"], "files": [str(item["name"]) for item in found["files"]],
            "selected": found["selected"]}


def _pending_workbook(controller: Any, admin: str) -> Mapping[str, Any] | None:
    proposal = controller.state().get("excel_preview") or {}
    pending = controller._excel_pending.get(str(proposal.get("pending_id") or ""))
    return pending if pending and pending.get("admin") == admin else None


def _stamp(folder: str, name: str) -> tuple[str, int, int]:
    """One file as it is now: a changed file counts as not opened."""
    try:
        found = (Path(folder) / name).stat()
    except OSError:
        return (name, 0, 0)
    return (str(Path(folder) / name), found.st_size, found.st_mtime_ns)


def register(app: FastAPI, ctx: AdminContext, controller: Any) -> None:
    opened: dict[tuple[str, int, int], bool] = {}  # PDF files looked at since the start: could it be read

    def say(key: str, **values: Any) -> str:
        return esc(_text(ctx.config, key, **values))

    def build(query: Mapping[str, str], admin: str, csrf: str) -> str:
        t = say
        px = int(ctx.config.engine_setting("sources_admin", "preview_min_font_px"))
        limits = configured_preview_limits(ctx.config)
        policy = configured_privacy_policy(ctx.config)
        connection = str(query.get("connection") or controller.active_id())
        if query.get("excel") == "1":
            pending = _pending_workbook(controller, admin)
            if pending is None:
                return render_file({"unreadable": True, "reason": "excel_preview_expired"}, t, px)
            name = str(pending.get("filename") or "")
            try:
                source = pending.get("content")
                if source is None:
                    from autorag.engine.app_sources import validate_excel_source_path
                    source = validate_excel_source_path(str(pending.get("original_path") or ""),
                                                        controller.svc, controller.data_root)
                result = preview_file(source, kind="csv" if Path(name).suffix.casefold() == ".csv" else "excel",
                                      source_name=name, privacy_policy=policy, limits=limits)
            except Exception as exc:
                result = {"source": name, "unreadable": True, "reason": type(exc).__name__}
            after = "<p>{}</p>".format(t("UI-SOURCE-PREVIEW-WORKBOOK-CHOOSE"))
            return render_file(result, t, px, after=after)
        if query.get("pdf"):
            name = str(query.get("pdf"))
            found = _pdf_folder(controller)
            if name not in found["files"]:
                return render_file({"source": name, "unreadable": True, "reason": "source_missing"}, t, px)
            result = preview_file(Path(found["folder"]) / name, kind="pdf", privacy_policy=policy, limits=limits)
            opened[_stamp(found["folder"], name)] = not result.get("unreadable")
            return render_file(result, t, px, choice="<p>{}</p>".format(
                choice_form(t, csrf, "pdf", name, name in found["selected"])))
        if query.get("web"):
            return render_file(preview_web(controller, str(query.get("web")), policy, limits), t, px,
                               choice="<p>{}</p>".format(choice_form(t, csrf, "web", str(query.get("web")), True)))
        tables = None
        chosen: set[str] = set()
        problem = ""
        rows: list[dict[str, Any]] = []
        if connection:
            try:
                rows = _visible_tables(controller, connection)
            except Exception:
                problem = "connection_test_failed"
        if query.get("table"):
            name = str(query.get("table"))
            if name not in {str(row["name"]) for row in rows}:
                return render_table({"name": name, "unreadable": True, "reason": "table_not_read"}, t, px)
            result = read_sql_table(controller, connection, name, int(limits["preview_rows"]))
            used = name in controller._ticked_tables(connection, rows)
            return render_table(result, t, px, choice="<p>{}</p>".format(
                choice_form(t, csrf, "table", name, used, connection)))
        search = str(query.get("search") or "")
        if rows:
            try:
                number = int(query.get("page") or "0")
            except ValueError:
                number = 0
            tables = preview_sql_tables(rows, page_size=int(ctx.config.engine_setting("sources_admin", "preview_page_size")),
                                        page=number, search=search)
            chosen = controller._ticked_tables(connection, rows)
        pdfs = _pdf_folder(controller)
        pending = _pending_workbook(controller, admin)
        from autorag.engine.web_package_adapter import address_key
        web = [{"address": address, "key": address_key(address)} for address in controller.web_addresses()]
        return render_catalog(t, csrf, px, tables=tables, chosen=chosen, connection=connection, search=search,
                              workbook=str(pending.get("filename") or "") if pending else "",
                              folder_files=pdfs["files"], chosen_files=pdfs["selected"], web=web, problem=problem,
                              read={name: opened[stamp] for name in pdfs["files"]
                                    if (stamp := _stamp(pdfs["folder"], name)) in opened},
                              connections=[{"id": str(c.get("id") or ""), "name": str(c.get("name") or c.get("id") or "")}
                                           for c in controller._connections()])

    @app.get(PAGE)
    async def source_preview(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        csrf = '<input type="hidden" name="csrf_token" value="{}">'.format(esc(request.cookies.get("csrf", "")))
        body = await run_in_threadpool(build, request.query_params, admin, csrf)
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    @app.post(PAGE + "/choose")
    async def source_preview_choose(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        kind, name, use = str(data.get("kind") or ""), str(data.get("name") or ""), data.get("use") == "1"

        def store() -> None:
            if kind == "table":
                connection = str(data.get("connection") or "")
                if name in {str(row["name"]) for row in _visible_tables(controller, connection)}:
                    controller.save_visible_choice(connection, [name], [name] if use else [])
            elif kind == "pdf":
                found = _pdf_folder(controller)
                if name in found["files"]:
                    chosen = [item for item in found["selected"] if item != name] + ([name] if use else [])
                    controller.save_pdf_selection(found["folder"], chosen)
            elif kind == "web" and not use:
                controller.remove_web_address(name)

        await run_in_threadpool(store)
        ctx.auth.audit_admin_action(admin, "source_preview_choice", kind)  # never the name
        return done(ctx, token, PAGE)
