"""Authenticated routes for metadata export, upload and admin review."""
from __future__ import annotations

import logging
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import admin_review as ar
from autorag.engine.metadata_compare import TAKABLE
from autorag.engine.metadata_exchange import (MetadataExchangeError, csv_delimiter_from_settings, limits_from_settings,
                                              read_file, reason_text, write_csv, write_xlsx)
from autorag.ui import metadata_list_view as view
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _post_is_same_origin, _text

PATH = view.BASE
FORM_ROOM = 65536  # the form around the file
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _parts(content_type: str, body: bytes) -> tuple[dict[str, str], tuple[str, bytes] | None]:
    """The fields and the one file of an upload form, read with the standard library."""
    head = b"Content-Type: " + content_type.encode("latin-1", "replace") + b"\r\n\r\n"
    message = BytesParser(policy=HTTP).parsebytes(head + body)
    fields: dict[str, str] = {}
    file = None
    for part in message.iter_parts() if message.is_multipart() else ():
        name = part.get_param("name", header="content-disposition")
        data = part.get_payload(decode=True) or b""
        if name == "file":
            file = (part.get_filename() or "", data)
        elif name:
            fields[str(name)] = data.decode("utf-8", "replace")
    return fields, file


def _number(text: str, otherwise: int | None) -> int | None:
    return int(text) if text.isascii() and text.isdecimal() and len(text) < 10 else otherwise


def register(app: FastAPI, ctx: AdminContext) -> None:
    def say(key: str, **values: Any) -> str:
        return _text(ctx.config, key, **values)

    def service():
        return getattr(app.state, "metadata_review", None)

    def setting(key: str) -> Any:
        return ctx.config.engine_setting("metadata_exchange", key)

    def entries():
        provider = getattr(app.state, "metadata_inventory", None)
        return tuple(provider()) if provider else ()

    def body(request: Request, token: str, content: str, status: int = 200) -> Response:
        response = ctx.page(content, status)
        ctx.keep_session(response, token)
        return response

    def review_rows() -> tuple[Any, Any, list[ar.ReviewRow], dict[int, str]]:
        """(entries as they are now, the comparison, one review row per file row, what was chosen for each)."""
        current, comparison, chosen = service().review(entries())
        uploaded = service().pending_upload_rows()
        by_id = {entry.item_id: entry for entry in current}
        order = {"changed": 1, "unchanged": 2, "empty": 3}
        rows = []
        for row in sorted(comparison.rows, key=lambda r: (order.get(r.group, 0), r.row_number)):
            if row.group == "empty":
                continue
            entry = by_id.get(row.item_id)
            values = uploaded[row.row_number - 1].values
            private = entry is not None and entry.private
            takable = row.group in TAKABLE and bool(row.changes) and row.item_id is not None
            own = entry is not None and row.group != "double" and entry.description.approved
            reason = reason_text(row.reason) if row.reason else (
                say("METADATA-EXCHANGE-EXCEL-COERCION") if row.group == "changed_by_excel" else "")
            new, old, effect = [], [], []
            for change in row.changes:
                label = "" if change.field == "description" else say("METADATA-LIST-FIELD-" + change.field.upper()) + ": "
                new.append(label + str(change.new or say("METADATA-LIST-NOTHING")))
                if change.old:
                    old.append(label + str(change.old))
                if change.field in ("unit", "code_meanings", "other_names"):
                    effect.append(say("METADATA-LIST-EFFECT-" + change.field.upper()))
            if any(change.replaces_own_text for change in row.changes):
                effect.insert(0, say("METADATA-LIST-REPLACES-OWN"))
            new_example = next((c.new for c in row.changes if c.field == "example"), None)
            example = "" if private else new_example or (entry.example.value if entry else values.get("example", ""))
            item = entry.item.value if entry else values.get("item", "")
            place = entry.place if entry else values.get("place", "")
            details = [reason] if reason else []
            if private:
                details.append(say("METADATA-EXCHANGE-PRIVATE-EXAMPLE-OMITTED"))
            done = chosen.get(row.row_number, "")
            rows.append(ar.ReviewRow(
                item_id=str(row.row_number), name=f"{item} {say('METADATA-LIST-WHERE', place=place)}" if place else item,
                value="; ".join(new) or (entry.description.value if entry else values.get("description", "")) or "",
                old_value="; ".join(old), effect=" ".join(effect) or ("" if row.changes else say("METADATA-LIST-NO-CHANGE")),
                evidence=str(example or ""), proposal="take" if takable else None,
                tick_reason=(reason or say("METADATA-LIST-CHECK-THIS")) if takable and not row.tick_all_eligible
                else (reason if row.group not in TAKABLE and row.group != "unchanged" else ""),
                source_revision=row.comparison_hash[:16], former_answer_revision=done, details=tuple(details),
                text_label=say("ADMIN-REVIEW-OWN-TEXT") if takable else "", unused=takable or own, later=takable,
                done=say("METADATA-LIST-CHOSEN-" + done.upper()) if done else ""))
        return current, comparison, rows, chosen

    def show(request: Request, token: str, *, wanted: int = 1, notes: Any = (), replace: bool = False,
             status: int = 200, staged: Any = None, changed: Any = ()) -> Response:
        review, current = service(), entries()
        csrf = request.cookies.get("csrf", "")
        names = sorted({entry.source for entry in current})
        data: dict[str, Any] = {"replace": replace, "sources": (None, *names) if len(names) > 1 else (None,)}
        if review is None or not current:
            notes = (*notes, ("status", say("METADATA-LIST-NOT-READY")))
            return body(request, token, view.upload_page(data, csrf, say, notes=notes), status)
        if replace or not review.has_pending_upload():
            return body(request, token, view.upload_page(data, csrf, say, notes=notes), status)
        _current, comparison, rows, _chosen = review_rows()
        size = int(setting("items_per_metadata_list_page"))
        pages = max(1, (len(rows) + size - 1) // size)
        number = min(max(wanted, 1), pages)
        counts = dict.fromkeys(("changed", "unchanged", "to_check", "not_found", "empty"), 0)
        for row in comparison.rows:
            counts[{"changed": "changed", "unchanged": "unchanged", "empty": "empty",
                    "unknown": "not_found"}.get(row.group, "to_check")] += 1
        data.update(rows=rows, shown_ids=[r.item_id for r in rows[(number - 1) * size:number * size]], counts=counts,
                    page=number, pages=pages, staged=staged or {}, changed=changed)
        return body(request, token, view.review_page(data, csrf, say, notes=notes), status)

    @app.get(PATH)
    async def list_page(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _ = checked
        notes = []
        saved = _number(request.query_params.get("saved", ""), None)
        if saved is not None:
            notes.append(("status", say("METADATA-LIST-SAVED", count=saved)))
            left = _number(request.query_params.get("asked", ""), None)
            notes.append(("status", say("METADATA-LIST-NOT-ASKED-AGAIN") if left is None
                          else say("METADATA-LIST-ASKED-AGAIN", count=left)))
        return await run_in_threadpool(show, request, token, wanted=_number(request.query_params.get("page", ""), 1),
                                       notes=tuple(notes))

    async def export(request: Request, kind: str) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _ = checked
        review = service()
        if review is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        source = request.query_params.get("source")

        def make() -> bytes:
            found = [e for e in review.confirmed_entries(entries()) if source is None or e.source == source]
            if kind == "xlsx":
                return write_xlsx(found)
            return write_csv(found, delimiter=csv_delimiter_from_settings(ctx.config))

        result = Response(await run_in_threadpool(make),
                          media_type=XLSX if kind == "xlsx" else "text/csv; charset=utf-8",
                          headers={"Content-Disposition": f'attachment; filename="descriptions.{kind}"'})
        ctx.keep_session(result, token)
        return result

    @app.get(PATH + "/export.csv")
    async def export_csv(request: Request) -> Response:
        return await export(request, "csv")

    @app.get(PATH + "/export.xlsx")
    async def export_xlsx(request: Request) -> Response:
        return await export(request, "xlsx")

    @app.post(PATH + "/upload")
    async def upload(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _ = checked
        review = service()
        if review is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        limits = limits_from_settings(ctx.config)
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > limits.packed_bytes + FORM_ROOM:
                return refused(ctx, request, token, "UI-REQUEST-TOO-LARGE", 413)
        fields, file = _parts(request.headers.get("content-type", ""), bytes(content))
        if not _post_is_same_origin(request, fields, ctx.sessions):
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 403)

        def stage() -> str:
            if file is None or not file[0]:
                raise MetadataExchangeError(say("METADATA-EXCHANGE-UNSUPPORTED-FILE"))
            rows = read_file(file[1], Path(file[0]).suffix, limits)
            return review.stage_upload(rows, entries(), actor_id=admin, replace=fields.get("replace") == "yes")

        try:
            status = await run_in_threadpool(stage)
        except MetadataExchangeError as exc:
            return show(request, token, notes=(("alert", str(exc)),), status=400)
        if status == "replace_required":
            return show(request, token, notes=(("alert", say("METADATA-LIST-REPLACE")),), replace=True)
        ctx.auth.audit_admin_action(admin, "metadata_list_upload", "metadata")
        return done(ctx, token, PATH)

    @app.post(PATH + "/decide")
    async def decide(request: Request) -> Response:
        checked = await guard(ctx, request, post=True, limit_key="max_review_body_bytes")
        if isinstance(checked, Response):
            return checked
        admin, token, form = checked
        review = service()
        if review is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        if not review.has_pending_upload():
            return show(request, token, notes=(("alert", say("METADATA-LIST-STALE")),), status=409)
        current, comparison, rows, chosen = await run_in_threadpool(review_rows)
        page_number = _number(form.get("page", ""), 1)
        wanted = _number(form.get("go", ""), page_number)
        try:
            state = ar.read_form(form, rows)
        except (ValueError, TypeError):
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        staged = state.staged
        head = form.get("head", "")
        if head in ("accept", "cross"):
            staged = ar.apply_head(rows, state.shown_ids, head, staged)
        elif head == "undo":
            staged = ar.undo_head(staged, state.shown_ids)
        if state.changed:  # nothing is saved; the other choices stay on the screen
            return show(request, token, wanted=page_number, staged=staged, changed=state.changed, status=409)
        if "save" not in form:
            return show(request, token, wanted=wanted, staged=staged)
        comparison_of = {str(row.row_number): row.comparison_hash for row in comparison.rows}
        item_of = {str(row.row_number): row.item_id for row in comparison.rows}
        choices: dict[int, tuple[str, ...]] = {}
        for item_id, decision in staged.items():
            seen = comparison_of[item_id]
            if decision.kind == "accepted":
                choices[int(item_id)] = ("take", seen)
            elif decision.kind == "corrected":
                choices[int(item_id)] = ("own", seen, decision.value[len(ar.OWN):])
            elif decision.kind == "left_out":
                entry = next((e for e in current if e.item_id == item_of[item_id]), None)
                choices[int(item_id)] = ("clear" if entry is not None and entry.description.approved else "keep", seen)
            elif decision.kind == "refused" and decision.origin == "hand":
                choices[int(item_id)] = ("keep", seen)  # X keeps the old value; the head's X leaves the row open
        if not choices:
            return show(request, token, wanted=page_number, staged=staged,
                        notes=(("alert", say("ADMIN-REVIEW-NOTHING")),))
        limit = int(setting("largest_description_text_characters"))
        if any(len(choice[2]) > limit for choice in choices.values() if len(choice) > 2):
            return refused(ctx, request, token, "UI-REQUEST-TOO-LARGE", 413)
        try:
            saved = await run_in_threadpool(lambda: review.submit(
                choices, current, actor_id=admin, former={n: chosen.get(n, "") for n in choices}))
        except ValueError:
            return show(request, token, wanted=page_number, staged=staged,
                        notes=(("alert", say("METADATA-LIST-STALE")),), status=409)
        ctx.auth.audit_admin_action(admin, "metadata_list_decide", str(saved))
        asked = ""
        apply = getattr(app.state, "metadata_apply", None)
        if apply is not None:
            try:
                left = await run_in_threadpool(apply, review.confirmed_entries(entries()), admin)
                asked = "" if left is None else f"&asked={left}"
            except Exception as exc:  # the choices are saved; the next Build uses them. Only the kind is logged
                logging.getLogger(__name__).error("metadata_apply_failed err=%s", type(exc).__name__)
        return done(ctx, token, f"{PATH}?saved={saved}{asked}")
