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
    found = table.preview(row_limit)
    covered = {index for index, name in enumerate(names) if policy.name_match(name)}
    for row in found:
        covered.update(index for index, cell in enumerate(row.cells)
                       if cell.state == "value" and policy.value_class(cell.value))
    rows = []
    for row in found:
        cells = []
        for index, cell in enumerate(row.cells):
            if index in covered:
                cells.append(None)
            elif cell.state == "error":
                cells.append({"broken": cell.reason})
            else:
                value = _plain(cell.value) if cell.state == "value" else None
                cells.append(policy.mask_text(value) if isinstance(value, str) else value)
        rows.append(cells)
    place = table.place
    return {"name": policy.mask_text(table.name),
            "columns": [{"name": policy.mask_text(col.name), "type": col.kind, "covered": i in covered}
                        for i, col in enumerate(table.columns)],
            "place": {"sheet": place.sheet, "page": place.page, "row": place.row, "region": table.region},
            "rows": rows, "row_count": table.row_count}


def _cover_page_lines(result: dict[str, Any]) -> None:
    """A private cell wider than its border spills into the page's words, where no mask knows it: such a page shows none."""
    private = {table["place"]["page"] for table in result["tables"]
               if any(column["covered"] for column in table["columns"])}
    for page in result["pages"]:
        if page["number"] in private and page["first_lines"]:
            page["first_lines"], page["lines_covered"] = [], True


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
            _cover_page_lines(result)
            return result
        if kind == "web":
            if web_reader is None:
                raise ReadError("approved_web_reader_required")
            read = web_reader.read(str(content_source))
            pages = read.pages
            from autorag.engine.web_package_adapter import shown_address
            result.update({"pages": [{
                "address": shown_address(page.url, privacy_policy), "title": privacy_policy.mask_text(page.title),
                "read_at": page.read_at.strftime("%Y-%m-%d %H:%M"), "state": page.state, "reason": page.reason,
                "first_lines": [privacy_policy.mask_text(block.text)
                                for block in page.texts[:setting("preview_text_lines")]],
                "length": sum(len(block.text) for block in page.texts),
                "tables": [_table_view(table, privacy_policy, setting("preview_rows")) for table in page.tables]}
                for page in read.pages], "complete": read.complete})
            return result
        raise ReadError("unsupported_source_type")
    except Exception as exc:
        result["unreadable"] = True
        result["reason"] = getattr(exc, "reason", type(exc).__name__)
        if _locked_with_password(content_source, kind):
            result["reason"] = "file_password"
        return result


def _locked_with_password(source: Any, kind: str) -> bool:
    """A password file, told apart from a damaged one by its own marks (no password is tried)."""
    if kind not in ("pdf", "excel"):
        return False
    try:
        content = source if isinstance(source, bytes) else Path(source).read_bytes()
    except OSError:
        return False
    if kind == "pdf":
        return content.startswith(b"%PDF") and b"/Encrypt" in content
    return content.startswith(bytes.fromhex("d0cf11e0"))  # an encrypted or old-format workbook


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
        open_names = [column["name"] for column in columns if not column["covered"] and not column["unreadable"]]
        samples = list(found.samples[:row_limit])
        if not samples and open_names and found.row_count != 0:
            # a table without a key has no sample in discovery: the same open columns, read without an order
            quote = (lambda n: "[" + n.replace("]", "]]") + "]") if catalog.dialect == "tsql" else (
                lambda n: '"' + n.replace('"', '""') + '"')
            ref = quote(found.name) if catalog.dialect == "sqlite" and found.schema_name == "main" else (
                quote(found.schema_name) + "." + quote(found.name))
            picked = ", ".join(quote(name) for name in open_names)
            sql = ("SELECT TOP {0} {1} FROM {2}" if catalog.dialect == "tsql" else "SELECT {1} FROM {2} LIMIT {0}").format(
                int(row_limit), picked, ref)
            reader = data_factory((table_name,))
            if not reader.test_connection().ok:  # the same read-only proof discovery asks before it reads values
                return {"name": table_name, "columns": [], "rows": [], "unreadable": True, "reason": ["table_not_read"]}
            samples = [dict(row) for row in reader.execute_query(sql)]
        policy = configured_privacy_policy(controller.svc)
        for column in columns:
            # discovery keeps no value of a column that may be about a person: said as covered, never shown as empty
            if samples and not column["unreadable"] and not any(column["name"] in sample for sample in samples):
                column["covered"] = True
            if not column["covered"] and any(policy.value_class(sample.get(column["name"])) for sample in samples):
                column["covered"] = True
        rows = []
        for sample in samples:
            cells = []
            for column in columns:
                value = None if column["covered"] else _plain(sample.get(column["name"]))
                cells.append(policy.mask_text(value) if isinstance(value, str) else value)
            rows.append(cells)
        count = found.row_count
        row_count = {"value": count} if count is not None else {"about": True}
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


def preview_web(controller: Any, key: str, privacy_policy: Any, limits: Mapping[str, Any]) -> dict[str, Any]:
    """One added address (its key), read with the reader a Build uses. Nothing is kept."""
    from autorag.engine import web_package_adapter as web

    address = next((a for a in controller.web_addresses() if web.address_key(a) == key), "")
    if not address:
        return {"source": "", "unreadable": True, "reason": "source_missing"}
    shown = web.shown_address(address, privacy_policy)
    if not controller.web_enabled():
        return {"source": shown, "unreadable": True, "reason": "web_reading_is_off"}
    reader = web.reader_for(controller.svc, controller.web_addresses(), controller.egress)
    return preview_file(address, kind="web", source_name="web", web_reader=reader,
                        privacy_policy=privacy_policy, limits=limits) | {"source": shown}
