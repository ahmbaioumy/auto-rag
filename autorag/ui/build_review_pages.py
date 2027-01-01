"""Admin routes for reviewing the questions of a Build and related safeguards.

The service is `app.state.build_review`. Its records are the persisted journal, never facts sent with a request.
A GET changes nothing."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import admin_review as ar
from autorag.engine import build_review_all
from autorag.ui import build_review_view
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _text

PATH = build_review_view.PATH
_FIELDS = ("factor", "day", "words")
_NUMBERED = ("code:", "name:", "cell:", "pick:", "mark:", "skip:")


def register(app: FastAPI, ctx: AdminContext) -> None:
    def say(key: str, **values: Any) -> str:
        return _text(ctx.config, key, **values)

    def shown(request: Request, token: str, body: str) -> Response:
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    async def read(request: Request):
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _ = checked
        service = getattr(app.state, "build_review", None)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        return admin, token, service

    @app.get(PATH)
    async def review(request: Request) -> Response:
        checked = await read(request)
        if isinstance(checked, Response):
            return checked
        _admin, token, service = checked
        wanted = request.query_params.get("at", "")
        if not wanted:
            found = await run_in_threadpool(page_rows, service)
            if found is not None:  # every suggestion is marked; nothing counts before Save
                return show_rows(request, token, found, staged=build_review_all.suggested(found))
        data = await run_in_threadpool(service.page, int(wanted) if wanted.isdecimal() else None)
        return shown(request, token, build_review_view.page(data, say, request.cookies.get("csrf", "")))

    def page_rows(service: Any) -> dict[str, Any] | None:
        return build_review_all.rows(service, say) or service.rows(say)

    def show_rows(request: Request, token: str, found: dict[str, Any], *, wanted: int = 1, staged: Any = None,
                  changed: Any = (), notes: Any = (), status: int = 200) -> Response:
        rows = found["rows"]
        size = len(rows) if found.get("kind") == "all" else int(
            ctx.config.engine_setting("metadata_exchange", "items_per_metadata_list_page"))
        pages = max(1, (len(rows) + size - 1) // size)
        number = min(max(wanted, 1), pages)
        data = {**found, "shown_ids": [r.item_id for r in rows[(number - 1) * size:number * size]], "page": number,
                "pages": pages, "staged": staged or {}, "changed": changed, "notes": notes}
        response = ctx.page(build_review_view.rows_page(data, say, request.cookies.get("csrf", "")), status)
        ctx.keep_session(response, token)
        return response

    @app.post(PATH + "/rows")
    async def rows_answer(request: Request) -> Response:
        checked = await guard(ctx, request, post=True, limit_key="max_review_body_bytes")
        if isinstance(checked, Response):
            return checked
        admin, token, form = checked
        service = getattr(app.state, "build_review", None)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        found = await run_in_threadpool(page_rows, service)
        if found is None:  # another admin or an update got there first: nothing of this page is saved
            return refused(ctx, request, token, "BUILD-REVIEW-STALE", 409)
        rows = found["rows"]
        page_number = int(form["page"]) if form.get("page", "").isdecimal() else 1
        wanted = int(form["go"]) if form.get("go", "").isdecimal() else page_number
        try:
            state = ar.read_form(form, rows)
        except (ValueError, TypeError):
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        staged, head = state.staged, form.get("head", "")
        if head in ("accept", "cross"):
            staged = ar.apply_head(rows, state.shown_ids, head, staged)
        elif head == "undo":
            staged = ar.undo_head(staged, state.shown_ids)
        if state.changed:
            return show_rows(request, token, found, wanted=page_number, staged=staged, changed=state.changed,
                             status=409)
        if "save" not in form:
            return show_rows(request, token, found, wanted=wanted, staged=staged)
        proposals = {row.item_id: row.proposal for row in rows}
        choices = {}
        for item_id, decision in staged.items():
            if decision.kind == "accepted":
                choices[item_id] = proposals[item_id]
            elif decision.kind == "corrected":
                choices[item_id] = decision.value
            elif decision.kind == "later":
                choices[item_id] = "dont_know"
        if not choices:  # "not correct" alone saves nothing: the question stays open
            return show_rows(request, token, found, wanted=page_number, staged=staged,
                             notes=(say("ADMIN-REVIEW-NOTHING"),))
        result = await run_in_threadpool(build_review_all.save, service, admin, choices)
        if result == "stale":
            return refused(ctx, request, token, "BUILD-REVIEW-STALE", 409)
        if result != "saved":
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        ctx.auth.audit_admin_action(admin, "build_review_rows", str(len(choices)))
        await finish_when_answered(service, admin)
        return done(ctx, token, PATH)

    async def finish_when_answered(service: Any, admin: str) -> None:
        """Nothing left to ask: the figures are prepared at once; the admin's Publish stays its own button."""
        try:
            if (await run_in_threadpool(service.overview))["screen"] == "finish":
                if await run_in_threadpool(service.finish, admin) == "saved":
                    ctx.auth.audit_admin_action(admin, "build_review_finish", "build")
        except Exception as exc:  # the answer is kept and the page still offers Finish; only the kind of failure is logged
            logging.getLogger(__name__).error("figures_not_prepared err=%s", type(exc).__name__)

    @app.get(PATH + "/private")
    async def private_page(request: Request) -> Response:
        checked = await read(request)
        if isinstance(checked, Response):
            return checked
        admin, token, service = checked
        columns = await run_in_threadpool(service.private_columns, admin)
        return shown(request, token, build_review_view.private(columns, say, request.cookies.get("csrf", "")))

    async def act(request: Request, name: str, operation: Any) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, form = checked
        service = getattr(app.state, "build_review", None)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        result = await run_in_threadpool(operation, service, admin, form)
        found = None
        if isinstance(result, tuple):
            result, found = result
        if result == "confirm":
            return shown(request, token, build_review_view.confirm(found, form, say, request.cookies.get("csrf", "")))
        if result == "open":  # values are still undecided: the same page again, with the choices made
            data = await run_in_threadpool(service.page, found["at"])
            if data.get("question"):
                data["question"].update(sent=form, open=found["open"])
            return shown(request, token, build_review_view.page(data, say, request.cookies.get("csrf", "")))
        if result == "stale":
            return refused(ctx, request, token, "BUILD-REVIEW-STALE", 409)
        if result == "elsewhere":
            return refused(ctx, request, token, "BUILD-REVIEW-ELSEWHERE", 409)
        if result == "failed":
            return refused(ctx, request, token, "BUILD-REVIEW-FAILED", 409)
        if result != "saved":
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        ctx.auth.audit_admin_action(admin, name, form.get("question_id") or form.get("column_id") or "build")
        if name == "build_review_publish":  # on to the next step by itself
            return done(ctx, token, "/admin/data?published=1#figures")
        if name in ("build_review_answer", "build_review_batch"):  # the last answer needs no second press
            await finish_when_answered(service, admin)
        return done(ctx, token, PATH + ("/private" if name == "build_review_private" else ""))

    def answer(service: Any, admin: str, form: dict[str, str]):
        fields = {k: v for k, v in form.items() if k in _FIELDS or k.startswith(_NUMBERED)}
        if set(form) - set(fields) - {"csrf_token", "question_id", "proposal_hash", "choice", "confirmed",
                                     "confirmation_hash", "seen"}:
            return "invalid"
        if form.get("confirmed", "yes") != "yes":
            return "invalid"
        if not (form.get("question_id") and form.get("proposal_hash") and form.get("choice")):
            return "invalid"
        return service.answer(admin, form["question_id"], form["proposal_hash"], form["choice"], fields,
                              "confirmed" in form, form.get("confirmation_hash"), form.get("seen"))

    def kept(service: Any, admin: str, form: dict[str, str]) -> str:
        names = ("table_id", "column_id", "row", "old", "value")
        if set(form) != {"csrf_token", *names}:
            return "invalid"
        return service.change_kept(*(form[name] for name in names))

    def batch(service: Any, admin: str, form: dict[str, str]) -> str:
        kept = [k[len("include:"):] for k in form if k.startswith("include:")]
        if set(form) - {"csrf_token", "question_id", "proposal_hash"} - {"include:" + k for k in kept}:
            return "invalid"
        if not (form.get("question_id") and form.get("proposal_hash")):
            return "invalid"
        if any(form["include:" + k] != "yes" for k in kept):
            return "invalid"
        return service.confirm_list(admin, form["question_id"], form["proposal_hash"], kept)

    def private(service: Any, admin: str, form: dict[str, str]) -> str:
        if set(form) - {"csrf_token", "column_id", "action", "acknowledged"}:
            return "invalid"
        column_id, action = form.get("column_id", ""), form.get("action", "")
        if not column_id or action not in {"open", "close"} or action == "open" and form.get("acknowledged") != "yes":
            return "invalid"
        return service.set_private_open(admin, column_id, action == "open")

    def publish(service: Any, admin: str, form: dict[str, str]) -> str:
        if set(form) - {"csrf_token", "without"} or form.get("without", "yes") != "yes":
            return "invalid"
        return service.publish(admin, without="without" in form)

    def plain(operation: Any):
        def run(service: Any, admin: str, form: dict[str, str]) -> str:
            return operation(service, admin) if set(form) == {"csrf_token"} else "invalid"
        return run

    for route, action_name, operation in (
            ("answer", "build_review_answer", answer), ("batch", "build_review_batch", batch),
            ("private", "build_review_private", private), ("kept", "build_review_kept", kept),
            ("finish", "build_review_finish", plain(lambda service, admin: service.finish(admin))),
            ("publish", "build_review_publish", publish),
            ("retry", "build_review_retry", plain(lambda service, admin: service.build_again(admin, False))),
            ("use-anyway", "build_review_inconsistent", plain(lambda service, admin: service.build_again(admin, True)))):
        def endpoint_for(name: str, run: Any):
            async def endpoint(request: Request) -> Response:
                return await act(request, name, run)
            return endpoint
        app.add_api_route(PATH + "/" + route, endpoint_for(action_name, operation), methods=["POST"],
                          name="build_review_" + route)
