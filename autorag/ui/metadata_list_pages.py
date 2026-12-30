"""Authenticated routes for metadata export, upload and admin review."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine.metadata_contract import MetadataDecision, MetadataRowDecision
from autorag.engine.metadata_compare import compare_rows
from autorag.engine.metadata_exchange import (MetadataExchangeError, csv_delimiter_from_settings, limits_from_settings,
                                               read_file, write_csv, write_xlsx, reason_text)
from autorag.ui import metadata_list_view
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _post_is_same_origin, _text

PATH = "/admin/metadata-list"


def register(app: FastAPI, ctx: AdminContext) -> None:
    def say(key: str, **values: Any) -> str:
        return _text(ctx.config, key, **values)

    def service():
        return getattr(app.state, "metadata_review", None)

    def entries():
        provider = getattr(app.state, "metadata_inventory", None)
        return tuple(provider()) if provider else ()

    def body(request: Request, token: str, content: str, status: int = 200) -> Response:
        response = ctx.page(content, status)
        ctx.keep_session(response, token)
        return response

    def comparison_page(current: tuple, review: Any, csrf: str, requested_page: int = 1,
                        saved: int | None = None) -> str:
        rows = review.pending_rows(current)
        uploaded = review.pending_upload_rows()
        inventory_hash = compare_rows(uploaded, current).comparison_hash
        ordered = sorted(rows, key=lambda row: (row.tick_all_eligible, row.row_number))
        size = int(ctx.config.engine_setting("metadata_exchange", "items_per_metadata_list_page"))
        pages = max(1, (len(ordered) + size - 1) // size)
        page_number = min(max(requested_page, 1), pages)
        shown = ordered[(page_number - 1) * size:page_number * size]
        by_id = {entry.item_id: entry for entry in current}
        groups = {name: 0 for name in ("changed", "unchanged", "to_check", "not_found", "empty")}
        for row in rows:
            if row.group in {"changed", "changed_by_excel"}:
                groups["changed"] += 1
            elif row.group == "unchanged":
                groups["unchanged"] += 1
            elif row.group == "empty":
                groups["empty"] += 1
            elif row.group == "unknown":
                groups["not_found"] += 1
            else:
                groups["to_check"] += 1
        rendered = []
        for row in shown:
            entry = by_id.get(row.item_id)
            changes = {change.field: change for change in row.changes}
            desc = changes.get("description")
            example = changes.get("example")
            imported = uploaded[row.row_number - 1] if row.row_number <= len(uploaded) else None
            safe_example = None if entry is None or entry.private else (
                example.new if example else (imported.values.get("example") if imported else entry.example.value))
            rendered.append({"row_number": row.row_number, "item_id": row.item_id or "",
                "comparison_hash": row.comparison_hash, "item": entry.item.value if entry else (imported.values.get("item", "") if imported else ""),
                "old": desc.old if desc else (entry.description.value if entry else ""),
                "new": desc.new if desc else (entry.description.value if entry else ""),
                "example": safe_example,
                "group": row.group, "reason": reason_text(row.reason) if row.reason else None,
                "eligible": row.tick_all_eligible, "changes": [{"field": change.field, "old": change.old, "new": change.new,
                                                               "replaces_own_text": change.replaces_own_text}
                                                                  for change in row.changes]})
        scope = ctx.config.engine_setting("metadata_exchange", "metadata_bulk_review_scope")
        bulk_rows = ordered if scope == "all_pages" else shown
        eligible_count = sum(1 for row in bulk_rows if row.tick_all_eligible and row.changes)
        return metadata_list_view.review_page({"rows": rendered, "counts": groups, "page": page_number, "pages": pages,
                                                "selected_count": 0, "eligible_count": eligible_count,
                                                "comparison_hash": inventory_hash,
                                                "bulk_scope": "all_pages" if scope == "all_pages" else "current_page"},
                                               csrf, say, saved=saved)

    @app.get(PATH)
    async def list_page(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _ = checked
        review = service()
        if review is None or not entries():
            return body(request, token, metadata_list_view.upload_page(PATH, request.cookies.get("csrf", ""), say)
                        + '<p>{}</p>'.format(say("METADATA-LIST-NOT-READY")), 200)
        saved = request.query_params.get("saved", "")
        try:
            saved_count = int(saved) if saved.isdecimal() else None
        except ValueError:
            saved_count = None
        if not review.has_pending_upload():
            return body(request, token, metadata_list_view.upload_page(PATH, request.cookies.get("csrf", ""), say,
                                                                        saved=saved_count))
        current = entries()
        wanted = request.query_params.get("page", "1")
        try:
            page_number = int(wanted) if wanted.isdecimal() else 1
        except ValueError:
            page_number = 1
        page_html = comparison_page(current, review, request.cookies.get("csrf", ""), page_number, saved=saved_count)
        return body(request, token, page_html)

    @app.get(PATH + "/export.csv")
    async def export_csv(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _ = checked
        payload = write_csv(entries(), delimiter=csv_delimiter_from_settings(ctx.config))
        result = Response(payload, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="descriptions.csv"'})
        ctx.keep_session(result, token)
        return result

    @app.get(PATH + "/export.xlsx")
    async def export_xlsx(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _ = checked
        result = Response(write_xlsx(entries()), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                          headers={"Content-Disposition": 'attachment; filename="descriptions.xlsx"'})
        ctx.keep_session(result, token)
        return result

    @app.post(PATH + "/upload")
    async def upload(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _ = checked
        review = service()
        if review is None:
            return refused(ctx, request, token, "METADATA-LIST-NOT-READY", 503)
        try:
            limits = limits_from_settings(ctx.config)
            length = request.headers.get("content-length", "")
            body_limit = int(ctx.config.engine_setting("web", "max_admin_body_bytes"))
            if not length.isdecimal() or int(length) > body_limit:
                return refused(ctx, request, token, "UI-REQUEST-TOO-LARGE", 413)
            form = await request.form()
            form_fields = {key: str(value) for key, value in form.multi_items() if not hasattr(value, "read")}
            if not _post_is_same_origin(request, form_fields, ctx.sessions):
                return refused(ctx, request, token, "UI-REQUEST-REFUSED", 403)
            file = form.get("file")
            if file is None or not hasattr(file, "read"):
                raise MetadataExchangeError("unsupported_file")
            content = await file.read(limits.packed_bytes + 1)
            if len(content) > limits.packed_bytes:
                raise MetadataExchangeError("packed_size_limit")
            suffix = Path(file.filename or "").suffix.casefold()
            rows = read_file(content, suffix, limits,
                             delimiter=csv_delimiter_from_settings(ctx.config) if suffix == ".csv" else None,
                             encoding="utf-8-sig" if suffix == ".csv" else None)
            status = await run_in_threadpool(review.stage_upload, rows, entries(), actor_id=admin, replace=form_fields.get("replace") == "yes")
            ctx.auth.audit_admin_action(admin, "metadata_list_upload", "metadata")
            if status == "replace_required":
                return body(request, token, metadata_list_view.upload_page(PATH, request.cookies.get("csrf", ""), say, replace_waiting=True))
            return done(ctx, token, PATH)
        except (MetadataExchangeError, ValueError, OSError):
            return body(request, token, metadata_list_view.upload_page(PATH, request.cookies.get("csrf", ""), say)
                        + '<p role="alert">{}</p>'.format(say("METADATA-LIST-UPLOAD-FAILED")), 400)

    @app.post(PATH + "/decide")
    async def decide(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, form = checked
        review = service()
        if review is None:
            return refused(ctx, request, token, "METADATA-LIST-NOT-READY", 503)
        current = entries()
        upload = review.pending_upload_rows()
        current_comparison_hash = compare_rows(upload, current).comparison_hash
        rows = review.pending_rows(current)
        by_id = {row.item_id: row for row in rows if row.item_id}
        bulk = form.get("bulk")
        if bulk and form.get("comparison_hash") != current_comparison_hash:
            return refused(ctx, request, token, "METADATA-EXCHANGE-STALE-DECISION", 409)
        decisions = []
        ordered = sorted(rows, key=lambda row: (row.tick_all_eligible, row.row_number))
        size = int(ctx.config.engine_setting("metadata_exchange", "items_per_metadata_list_page"))
        try:
            raw_page = form.get("page", "1")
            page_number = int(raw_page) if raw_page.isdecimal() else 1
        except ValueError:
            page_number = 1
        scope = ctx.config.engine_setting("metadata_exchange", "metadata_bulk_review_scope")
        start = (page_number - 1) * size
        current_page_ids = {row.item_id for row in ordered[start:start + size]}
        if scope == "all_pages" and bulk:
            current_page_ids = {row.item_id for row in ordered}
        for item_id, row in by_id.items():
            if bulk:
                if row.item_id not in current_page_ids or not row.tick_all_eligible:
                    continue
                chosen = {change.field: ("taken" if bulk == "take" else "kept_old") for change in row.changes}
            else:
                chosen = {key[len("decision:" + item_id + ":"):]: value for key, value in form.items()
                          if key.startswith("decision:" + item_id + ":")}
            if not chosen:
                continue
            posted_hash = form.get("hash:" + item_id)
            if posted_hash is not None and posted_hash != row.comparison_hash:
                return refused(ctx, request, token, "METADATA-EXCHANGE-STALE-DECISION", 409)
            if not bulk and posted_hash != row.comparison_hash:
                return refused(ctx, request, token, "METADATA-EXCHANGE-STALE-DECISION", 409)
            fields = tuple(MetadataDecision(field_name=name, state=choice, value=next(
                (change.new for change in row.changes if change.field == name), None) if choice == "taken" else None)
                for name, choice in chosen.items())
            decisions.append(MetadataRowDecision(item_id=item_id, comparison_hash=row.comparison_hash, fields=fields))
        try:
            saved = await run_in_threadpool(review.submit_decisions, tuple(decisions), current, actor_id=admin)
        except ValueError:
            return refused(ctx, request, token, "METADATA-EXCHANGE-STALE-DECISION", 409)
        ctx.auth.audit_admin_action(admin, "metadata_list_decide", str(saved))
        taken_rows = sum(any(field.state == "taken" for field in decision.fields) for decision in decisions)
        return done(ctx, token, PATH + "?saved=" + str(taken_rows))
