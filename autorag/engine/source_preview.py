"""Read-only source previews assembled from the application's existing readers."""

from __future__ import annotations

import datetime as dt
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from autorag.engine.source_rows import ReadError


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return str(value)


def _table_view(table: Any, policy: Any, row_limit: int) -> dict[str, Any]:
    names = [column.name for column in table.columns]
    covered = {index for index, name in enumerate(names) if policy.name_match(name)}
    rows = []
    for row in table.preview(row_limit):
        cells = []
        for index, cell in enumerate(row.cells):
            secret = cell.state == "value" and policy.value_class(cell.value)
            if secret:
                covered.add(index)
            cells.append("covered" if index in covered else _plain(cell.value if cell.state == "value" else None))
        rows.append(cells)
    place = table.place
    return {"name": table.name, "columns": [{"name": col.name, "type": col.kind} for col in table.columns],
            "place": {"sheet": place.sheet, "page": place.page, "row": place.row, "region": table.region},
            "rows": rows, "row_count": table.row_count, "covered_columns": sorted(names[i] for i in covered)}


def preview_sql_tables(tables: Sequence[Mapping[str, Any]], *, page_size: int, page: int = 0,
                       search: str = "") -> dict[str, Any]:
    matching = [dict(row) for row in tables if search.casefold() in str(row.get("name", "")).casefold()]
    total = len(matching)
    page_count = max(1, (total + page_size - 1) // page_size)
    current = min(max(page, 0), page_count - 1)
    return {"tables": matching[current * page_size:(current + 1) * page_size], "total": total,
            "page": current, "page_count": page_count}


def preview_file(path: str | Path | bytes, *, kind: str, privacy_policy: Any,
                 limits: Mapping[str, Any] | None = None, web_reader: Any = None,
                 source_name: str = "") -> dict[str, Any]:
    content_source = path if isinstance(path, bytes) or kind == "web" else Path(path)
    source = Path(source_name) if source_name else (Path("uploaded_source") if isinstance(path, bytes) else
                                                     Path("approved_web_source") if kind == "web" else Path(path))
    if limits is None:
        raise ValueError("source_preview_settings_required")
    opts = dict(limits)
    def setting(name: str) -> int:
        if name not in opts:
            raise ValueError("source_preview_setting_missing")
        return int(opts[name])

    result: dict[str, Any] = {"source": source.name, "kind": kind, "read_at": dt.datetime.now().astimezone().isoformat(),
                             "unreadable": False, "tables": [], "notes": []}
    try:
        if kind == "csv":
            from autorag.engine.text_source import read_delimited
            read = read_delimited(content_source, name=source.stem, max_bytes=setting("preview_max_bytes"),
                                  max_rows=setting("preview_max_rows"), max_columns=setting("preview_max_columns"),
                                  preview_rows=setting("preview_rows"), total_words=())
            result.update({"encoding": read.encoding.encoding, "delimiter": read.separator,
                           "first_lines": [privacy_policy.mask_text(block.text) for block in read.text_above],
                           "tables": [_table_view(read.table, privacy_policy, setting("preview_rows"))]
                           if read.table is not None else [], "notes": [read.separator_reason]})
            return result
        if kind == "text":
            from autorag.engine.text_source import read_text_file
            proposal, text, _fingerprint = read_text_file(content_source, max_bytes=setting("preview_max_bytes"),
                                                           preview_lines=setting("preview_text_lines"))
            result.update({"encoding": proposal.encoding, "first_lines": [privacy_policy.mask_text(line) for line in
                                           (text or "").splitlines()[:setting("preview_text_lines")]],
                           "length": len(text or ""), "unreadable": text is None})
            return result
        if kind == "excel":
            from autorag.engine.sheet_source import read_workbook
            from openpyxl import load_workbook
            workbook_source = BytesIO(content_source) if isinstance(content_source, bytes) else content_source
            workbook = load_workbook(workbook_source, read_only=True, data_only=False, keep_links=False)
            hidden_names = [sheet.title for sheet in workbook.worksheets if sheet.sheet_state != "visible"]
            workbook.close()
            read = read_workbook(content_source, max_bytes=setting("preview_max_bytes"),
                                 max_unpacked_bytes=setting("preview_max_unpacked_bytes"),
                                 max_rows=setting("preview_max_rows"),
                                 max_columns=setting("preview_max_columns"), total_words=(),
                                 choices={"hidden_sheets": hidden_names})
            result.update({"sheets": [{"name": sheet.name, "hidden": sheet.hidden, "read": sheet.read}
                                      for sheet in read.sheets],
                           "tables": [_table_view(table, privacy_policy, setting("preview_rows")) for table in read.tables],
                           "notes": list(read.notes)})
            return result
        if kind == "pdf":
            from autorag.engine.pdf_source import read_pdf
            read = read_pdf(content_source, max_bytes=setting("preview_max_bytes"),
                            max_pages=setting("preview_max_pages"), margin_share=float(opts["preview_pdf_margin_share"]), total_words=())
            result.update({"page_count": len(read.pages), "pages": [{"number": page.number, "state": page.state,
                           "first_lines": [privacy_policy.mask_text(block.text)
                                           for block in page.texts[:setting("preview_text_lines")]], "tables": list(page.table_names)}
                           for page in read.pages], "unread_pages": list(read.unread_pages),
                           "tables": [_table_view(table, privacy_policy, setting("preview_rows")) for table in read.tables], "notes": list(read.notes)})
            return result
        if kind == "web":
            if web_reader is None:
                raise ReadError("approved_web_reader_required")
            read = web_reader.read(str(content_source))
            pages = read.pages
            result.update({"pages": [{"address": page.url, "title": privacy_policy.mask_text(page.title), "read_at": page.read_at.isoformat(),
                           "first_lines": [privacy_policy.mask_text(block.text)
                                           for block in page.texts[:setting("preview_text_lines")]],
                           "length": sum(len(block.text) for block in page.texts), "state": page.state}
                           for page in pages], "complete": read.complete})
            return result
        raise ReadError("unsupported_source_type")
    except Exception as exc:
        result["unreadable"] = True
        result["reason"] = getattr(exc, "reason", type(exc).__name__)
        return result


def configured_privacy_policy(config_service: Any) -> Any:
    """Build the same floor plus administrator additions used by discovery."""
    from autorag.engine.sensitive import build_policy

    return build_policy(config_service.load(), config_service)


def read_sql_table(controller: Any, connection_id: str, table_name: str, row_limit: int) -> dict[str, Any]:
    """Profile and sample one selected table through discovery's read-only, policy-aware path."""
    from autorag.engine import discovery

    entry = next((item for item in controller._connections() if str(item.get("id") or "") == connection_id), None)
    if entry is None:
        return {"unreadable": True, "reason": "connection_not_found", "columns": [], "rows": []}
    catalog = controller._connector(entry)
    data_connections: list[Any] = []

    def data_factory(allowed: Sequence[str]) -> Any:
        connector = controller._connector(entry, allowed_tables=allowed)
        data_connections.append(connector)
        return connector

    try:
        config = controller.svc.load()
        preview_auto = config.auto_build.model_copy(update={"sample_rows_shown": row_limit})
        config = config.model_copy(update={"auto_build": preview_auto})
        snapshot = discovery.scan(catalog, data_connector_factory=data_factory, config_service=controller.svc,
                                 config=config, audit_store=None,
                                 selected_tables=(table_name,), write_output=False)
        found = next((table for table in snapshot.tables
                      if table.name == table_name or
                      "{}.{}".format(table.schema_name, table.name) == table_name), None)
        if found is None:
            reasons = [spot.message for spot in snapshot.blind_spots if spot.table == table_name.rsplit(".", 1)[-1]]
            return {"unreadable": True, "reason": reasons or ["table_not_read"], "columns": [], "rows": []}
        columns = [{"name": column.name, "type": column.type_name, "covered": bool(column.sensitive or column.coded),
                    "unreadable": column.unreadable} for column in found.columns]
        rows = []
        for sample in found.samples[:row_limit]:
            rows.append(["covered" if column["covered"] else sample.get(column["name"]) for column in columns])
        count = found.row_count
        row_count = {"value": count} if count is not None else {"about": True, "reason": "connector_count_unavailable"}
        reasons = [spot.message for spot in snapshot.blind_spots if spot.table == found.name]
        return {"name": table_name, "columns": columns, "rows": rows, "row_count": row_count,
                "unreadable": False, "reasons": reasons}
    except Exception as exc:
        return {"name": table_name, "columns": [], "rows": [], "unreadable": True,
                "reason": [type(exc).__name__]}
    finally:
        for connector in data_connections:
            connector.close()
        catalog.close()


def configured_preview_limits(config_service: Any) -> dict[str, Any]:
    """Read preview bounds from the active source-admin settings."""
    return {"preview_rows": config_service.engine_setting("sources_admin", "preview_rows"),
            "preview_text_lines": config_service.engine_setting("sources_admin", "preview_text_lines"),
            "preview_max_bytes": config_service.engine_setting("sources_admin", "preview_max_bytes"),
            "preview_max_unpacked_bytes": config_service.engine_setting("sources_admin", "preview_max_unpacked_bytes"),
            "preview_max_rows": config_service.engine_setting("sources_admin", "preview_max_rows"),
            "preview_max_columns": config_service.engine_setting("sources_admin", "preview_max_columns"),
            "preview_max_pages": config_service.engine_setting("sources_admin", "preview_max_pages"),
            "preview_pdf_margin_share": config_service.engine_setting("sources_admin", "preview_pdf_margin_share")}


def configured_web_reader(config_service: Any, guard: Any) -> Any:
    """Use only configured approved URL borders and the app's guarded web adapter."""
    from urllib.parse import urlsplit
    from autorag.engine.web_source import WebReader, WebRules

    approved = tuple(str(url) for url in config_service.engine_setting("sources_admin", "web_approved_urls"))
    private_hosts = tuple(dict.fromkeys(host for host in (urlsplit(url).hostname for url in approved) if host))
    rules = WebRules(approved=approved, private_hosts=private_hosts,
                     enabled=bool(config_service.engine_setting("sources_admin", "web_enabled")),
                     max_bytes=int(config_service.engine_setting("sources_admin", "web_max_bytes")),
                     timeout_sec=float(config_service.engine_setting("sources_admin", "web_timeout_sec")),
                     max_pages=int(config_service.engine_setting("sources_admin", "web_max_pages")),
                     max_redirects=int(config_service.engine_setting("sources_admin", "web_max_redirects")))
    return WebReader(rules, guard=guard)
