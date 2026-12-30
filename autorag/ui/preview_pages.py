"""Guarded admin source-preview route and escaped presentation."""
from __future__ import annotations

import html
import json
from urllib.parse import quote
from typing import Any, Mapping, Sequence
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import Response

from autorag.ui.admin_pages import AdminContext, guard
from autorag.engine.source_preview import (configured_preview_limits, configured_privacy_policy, configured_web_reader,
                                           preview_file, preview_sql_tables, read_sql_table)
from autorag.ui.server import _text


def render_preview(result: Mapping[str, Any], title: str, readonly_text: str, return_text: str,
                   min_font_px: int) -> str:
    body = html.escape(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return ('<style>.source-preview,.source-preview *{{font-size:{}px}}</style>'
            '<main class="source-preview"><h1>{}</h1><p>{}</p><pre>{}</pre>'
            '<p><a href="/admin/sources">{}</a></p></main>').format(
                min_font_px, html.escape(title), html.escape(readonly_text), body, html.escape(return_text))


def render_catalog(result: Mapping[str, Any], *, connection: str, search: str, title: str,
                   labels: Mapping[str, str], min_font_px: int, pdf_files: Sequence[str] = (),
                   excel_available: bool = False, web_urls: Sequence[str] = (), web_enabled: bool = False,
                   text_files: Sequence[str] = ()) -> str:
    rows = []
    for table in result["tables"]:
        name = str(table.get("name") or "")
        details = "/admin/sources/preview?connection={}&table={}".format(quote(connection), quote(name))
        rows.append("<tr><td>{}</td><td>{}</td><td>{}</td><td><a href=\"{}\">{}</a></td></tr>".format(
            html.escape(name), html.escape(str(table.get("columns", ""))),
            html.escape(labels["use"] if table["use_this"] else labels["leave"]),
            html.escape(details, quote=True), html.escape(labels["inspect"])))
    prev = result["page"] - 1
    nxt = result["page"] + 1
    navigation = []
    if result["page"] > 0:
        navigation.append('<a href="/admin/sources/preview?connection={}&amp;search={}&amp;page={}">{}</a>'.format(
            quote(connection), quote(search), prev, html.escape(labels["previous"])))
    if result["page"] + 1 < result["page_count"]:
        navigation.append('<a href="/admin/sources/preview?connection={}&amp;search={}&amp;page={}">{}</a>'.format(
            quote(connection), quote(search), nxt, html.escape(labels["next"])))
    return ('<main class="source-preview" style="font-size:{}px"><h1>{}</h1><p>{}</p>'
            '<form method="get" action="/admin/sources/preview"><input type="hidden" name="connection" value="{}">'
            '<label for="preview-search">{}</label><input id="preview-search" name="search" value="{}">'
            '<button class="secondary">{}</button></form><p>{}: {}</p>'
            '<table><thead><tr><th>{}</th><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>{}'
            '<h2>{}</h2><ul>{}</ul><p>{}</p><h2>{}</h2><ul>{}</ul>'
            '<h2>{}</h2><ul>{}</ul></main>').format(
                min_font_px, html.escape(title), html.escape(labels["readonly"]), html.escape(connection, quote=True),
                html.escape(labels["search"]), html.escape(search, quote=True), html.escape(labels["search_button"]),
                html.escape(labels["total"]), result["total"], html.escape(labels["table"]),
                html.escape(labels["columns"]), html.escape(labels["choice"]), html.escape(labels["action"]),
                "".join(rows), " ".join(navigation), html.escape(labels["pdfs"]),
                "".join('<li><a href="/admin/sources/preview?pdf={}">{}</a><span>{}</span></li>'.format(
                    quote(name), html.escape(name), html.escape(labels["use"])) for name in pdf_files),
                ('<a href="/admin/sources/preview?excel=1">{}</a>'.format(html.escape(labels["excel"]))
                 if excel_available else ""), html.escape(labels["web"]),
                "".join('<li><a href="/admin/sources/preview?web={}">{}</a><span>{}</span></li>'.format(
                    quote(url, safe=""), html.escape(url),
                    html.escape(labels["use"] if web_enabled else labels["leave"])) for url in web_urls),
                html.escape(labels["text_files"]),
                "".join('<li><a href="/admin/sources/preview?text={}">{}</a><span>{}</span></li>'.format(
                    quote(path, safe=""), html.escape(Path(path).name), html.escape(labels["use"]))
                    for path in text_files))


def render_table_preview(result: Mapping[str, Any], title: str, labels: Mapping[str, str],
                         min_font_px: int) -> str:
    columns = result.get("columns", ())
    header = "".join("<th>{}<span>{}</span></th>".format(
        html.escape(str(column["name"])), html.escape(str(column["type"]))) for column in columns)
    rows = []
    for row in result.get("rows", ()):
        cells = []
        for value in row:
            cells.append("<td>{}</td>".format(html.escape(str(value)) if value is not None else ""))
        rows.append("<tr>{}</tr>".format("".join(cells)))
    name = html.escape(str(result.get("name") or ""))
    count = result.get("row_count", {})
    count_text = str(count.get("value")) if "value" in count else labels["count_about"]
    reason_list = result.get("reason") or result.get("reasons") or ()
    reason_text = " ".join(html.escape(str(reason)) for reason in reason_list)
    failure = ('<p role="alert">{} {}</p>'.format(html.escape(labels["unreadable"]), reason_text)
               if result.get("unreadable") or reason_list else "")
    return ('<main class="source-preview" style="font-size:{}px"><h1>{}</h1><p>{}</p><h2>{}</h2>{}'
            '<p>{}: {}</p><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table>'
            '<p><a href="/admin/sources/preview">{}</a></p></main>').format(
                min_font_px, html.escape(title), html.escape(labels["readonly"]), name, failure,
                html.escape(labels["rows"]), html.escape(count_text), header, "".join(rows),
                html.escape(labels["return"]))


def register(app: FastAPI, ctx: AdminContext, controller: Any) -> None:
    @app.get("/admin/sources/preview")
    async def source_preview(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        connection = str(request.query_params.get("connection") or controller.active_id())
        search = str(request.query_params.get("search") or "")
        try:
            page = int(request.query_params.get("page") or "0")
        except ValueError:
            page = 0
        min_font_px = int(ctx.config.engine_setting("sources_admin", "preview_min_font_px"))
        labels = {"readonly": _text(ctx.config, "UI-SOURCE-PREVIEW-READONLY"),
                  "return": _text(ctx.config, "UI-SOURCE-PREVIEW-RETURN"),
                  "search": _text(ctx.config, "UI-SOURCE-PREVIEW-SEARCH"),
                  "search_button": _text(ctx.config, "UI-SOURCE-PREVIEW-SEARCH-BUTTON"),
                  "total": _text(ctx.config, "UI-SOURCE-PREVIEW-TOTAL"),
                  "table": _text(ctx.config, "UI-SOURCE-PREVIEW-TABLE"),
                  "columns": _text(ctx.config, "UI-SOURCE-PREVIEW-COLUMNS"),
                  "choice": _text(ctx.config, "UI-SOURCE-PREVIEW-CHOICE"),
                  "action": _text(ctx.config, "UI-SOURCE-PREVIEW-ACTION"),
                  "use": _text(ctx.config, "UI-SOURCE-PREVIEW-USE"),
                  "leave": _text(ctx.config, "UI-SOURCE-PREVIEW-LEAVE"),
                  "inspect": _text(ctx.config, "UI-SOURCE-PREVIEW-INSPECT"),
                  "previous": _text(ctx.config, "UI-SOURCE-PREVIEW-PREVIOUS"),
                  "next": _text(ctx.config, "UI-SOURCE-PREVIEW-NEXT"),
                  "rows": _text(ctx.config, "UI-SOURCE-PREVIEW-ROWS"),
                  "count_about": _text(ctx.config, "UI-SOURCE-PREVIEW-COUNT-ABOUT"),
                  "unreadable": _text(ctx.config, "UI-SOURCE-PREVIEW-UNREADABLE"),
                  "pdfs": _text(ctx.config, "UI-SOURCE-PREVIEW-PDFS"),
                  "excel": _text(ctx.config, "UI-SOURCE-PREVIEW-EXCEL"),
                  "web": _text(ctx.config, "UI-SOURCE-PREVIEW-WEB"),
                  "text_files": _text(ctx.config, "UI-SOURCE-PREVIEW-TEXT-FILES")}
        state = controller.state()
        folder = str(state.get("pdf_folder") or "")
        try:
            inventory = controller.preview_pdf_folder(folder) if folder else {"files": [], "selected": []}
        except Exception:
            inventory = {"files": [], "selected": []}
        excel_requested = request.query_params.get("excel") == "1"
        web_url = str(request.query_params.get("web") or "")
        text_path = str(request.query_params.get("text") or "")
        if excel_requested:
            proposal = state.get("excel_preview") or {}
            pending = controller._excel_pending.get(str(proposal.get("pending_id") or ""))
            if not pending or pending.get("admin") != admin:
                preview = {"unreadable": True, "reason": "excel_preview_expired"}
            else:
                try:
                    if pending.get("content") is not None:
                        source_value = pending["content"]
                    else:
                        from autorag.engine.app_sources import validate_excel_source_path
                        source_value = validate_excel_source_path(str(pending.get("original_path") or ""),
                                                                  controller.svc, controller.data_root)
                    pending_name = str(pending.get("filename") or "")
                    preview_kind = "csv" if Path(pending_name).suffix.casefold() == ".csv" else "excel"
                    preview = preview_file(source_value, kind=preview_kind, source_name=pending_name,
                                           privacy_policy=configured_privacy_policy(ctx.config),
                                           limits=configured_preview_limits(ctx.config))
                except Exception as exc:
                    preview = {"source": str(pending.get("filename") or ""), "unreadable": True,
                               "reason": type(exc).__name__}
            body = render_preview(preview, _text(ctx.config, "UI-SOURCE-PREVIEW-TITLE"),
                                  _text(ctx.config, "UI-SOURCE-PREVIEW-READONLY"),
                                  _text(ctx.config, "UI-SOURCE-PREVIEW-RETURN"), min_font_px)
        else:
            pdf_name = str(request.query_params.get("pdf") or "")
            if pdf_name:
                if pdf_name not in inventory["selected"]:
                    preview = {"source": pdf_name, "unreadable": True, "reason": "pdf_not_selected"}
                else:
                    from pathlib import Path
                    preview = preview_file(Path(inventory["folder"]) / pdf_name, kind="pdf",
                                           privacy_policy=configured_privacy_policy(ctx.config),
                                           limits=configured_preview_limits(ctx.config))
                body = render_preview(preview, _text(ctx.config, "UI-SOURCE-PREVIEW-TITLE"),
                                      _text(ctx.config, "UI-SOURCE-PREVIEW-READONLY"),
                                      _text(ctx.config, "UI-SOURCE-PREVIEW-RETURN"), min_font_px)
            elif text_path:
                approved_text = tuple(str(path) for path in ctx.config.engine_setting("sources_admin", "preview_text_files"))
                if text_path not in approved_text:
                    preview = {"unreadable": True, "reason": "text_path_not_approved"}
                else:
                    from autorag.engine.path_allow import validate_path
                    try:
                        safe_path = validate_path(text_path, base=controller.data_root, allow_lan=False,
                                                  svc=ctx.config)
                        preview = preview_file(safe_path, kind="text", privacy_policy=configured_privacy_policy(ctx.config),
                                               limits=configured_preview_limits(ctx.config))
                    except Exception as exc:
                        preview = {"unreadable": True, "reason": type(exc).__name__}
                body = render_preview(preview, _text(ctx.config, "UI-SOURCE-PREVIEW-TITLE"),
                                      _text(ctx.config, "UI-SOURCE-PREVIEW-READONLY"),
                                      _text(ctx.config, "UI-SOURCE-PREVIEW-RETURN"), min_font_px)
            elif web_url:
                reader = configured_web_reader(ctx.config, controller.egress)
                preview = preview_file(web_url, kind="web", source_name=web_url,
                                       privacy_policy=configured_privacy_policy(ctx.config),
                                       limits=configured_preview_limits(ctx.config), web_reader=reader)
                body = render_preview(preview, _text(ctx.config, "UI-SOURCE-PREVIEW-TITLE"),
                                      _text(ctx.config, "UI-SOURCE-PREVIEW-READONLY"),
                                      _text(ctx.config, "UI-SOURCE-PREVIEW-RETURN"), min_font_px)
            else:
                table_name = str(request.query_params.get("table") or "")
                if table_name:
                    preview = read_sql_table(controller, connection, table_name,
                                              int(ctx.config.engine_setting("sources_admin", "preview_rows")))
                    body = render_table_preview(preview, _text(ctx.config, "UI-SOURCE-PREVIEW-TITLE"), labels, min_font_px)
                else:
                    page_size = int(ctx.config.engine_setting("sources_admin", "preview_page_size"))
                    rows = controller.list_tables(connection)
                    cfg = controller.svc.load()
                    hidden_names = {str(name).casefold() for name in (cfg.auto_build.excluded_tables or [])}
                    hidden_names.add(str(cfg.auth.users_table or "").casefold())
                    rows = [row for row in rows if str(row.get("name") or "").casefold() not in hidden_names
                            and str(row.get("name") or "").rsplit(".", 1)[-1].casefold() not in hidden_names]
                    tables = preview_sql_tables(rows, page_size=page_size, page=page, search=search)
                    chosen = controller._ticked_tables(connection, rows)
                    result = {"tables": [{**table, "use_this": table["name"] in chosen}
                                         for table in tables["tables"]],
                              "total": tables["total"], "page": tables["page"],
                              "page_count": tables["page_count"]}
                    body = render_catalog(result, connection=connection, search=search,
                                          title=_text(ctx.config, "UI-SOURCE-PREVIEW-TITLE"), labels=labels,
                                          min_font_px=min_font_px,
                                          pdf_files=tuple(inventory["selected"]),
                                          excel_available=bool(state.get("excel_preview")),
                                          web_urls=tuple(ctx.config.engine_setting("sources_admin", "web_approved_urls")),
                                          web_enabled=bool(ctx.config.engine_setting("sources_admin", "web_enabled")),
                                          text_files=tuple(ctx.config.engine_setting("sources_admin", "preview_text_files")))
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response
