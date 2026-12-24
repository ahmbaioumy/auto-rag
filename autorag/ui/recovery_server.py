"""Owner-only, recovery-only web listener. The normal application never mounts these routes."""
from __future__ import annotations

import contextlib
import hmac
import secrets
import threading
from datetime import timedelta
from html import escape
from http import HTTPStatus
from pathlib import Path
from typing import Any

import uvicorn
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from autorag.engine.auth_recovery import OwnerRecoveryManager, RecoveryCodeStore
from autorag.engine.auth_session import AuthError
from autorag.engine.auth_session import check_new_password
from autorag.ui.render import render_app_shell


def _text(key: str, **values: Any) -> str:
    strings = Path(__file__).with_name("strings.proposal.yaml")
    catalog = yaml.safe_load(strings.read_text(encoding="utf-8")) or {}
    return str(catalog[key]).format(**values)


def _page(config_service: Any, title: str, body: str, status: int = HTTPStatus.OK) -> HTMLResponse:
    from autorag.ui.server import _shell

    shell = _shell(config_service, nav=False)
    return HTMLResponse(render_app_shell(shell, '<section><h1>{}</h1>{}</section>'.format(escape(title), body)),
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                 "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'; style-src 'self'; "
                 "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"},
    )


def create_recovery_app(
    config_service: Any,
    auth_store: Any,
    code_store: RecoveryCodeStore,
    launch_manager: Any,
    launch_token: str,
    owner_manager: OwnerRecoveryManager,
    *,
    stop_server: Any = None,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).with_name("static"))), name="static")
    lock = threading.Lock()
    nonce_bytes = int(config_service.engine_setting("g9_security", "bootstrap_token_bytes"))
    state: dict[str, Any] = {"opened": False, "ticket": "", "pending_code": ""}

    def same_local_request(request: Request, data: dict[str, str]) -> bool:
        host = request.headers.get("host", "").partition(":")[0].lower()
        expected = str(config_service.safety_floor("network.engine_host")).lower()
        origin = request.headers.get("origin", "")
        return (
            request.client is not None
            and request.client.host == expected
            and host == expected
            and origin == "http://" + expected + ":" + str(config_service.load().get("network.engine_port"))
            and not request.url.query
            and bool(data.get("csrf_token"))
            and hmac.compare_digest(data.get("csrf_token", ""), request.cookies.get("csrf_token", ""))
        )

    async def form_data(request: Request) -> dict[str, str]:
        from autorag.ui.server import _request_form

        values = await _request_form(request, config_service)
        return values or {}

    def form(action: str, csrf: str, fields: str, button: str) -> str:
        return '<form method="post" action="{}"><input type="hidden" name="csrf_token" value="{}">{}' \
            '<button type="submit">{}</button></form>'.format(escape(action), escape(csrf), fields, escape(button))

    @app.get("/")
    async def recovery_page(request: Request) -> Response:
        csrf = secrets.token_urlsafe(nonce_bytes)
        body = form(
            "/open", csrf,
            '<label>{}<input name="start_token" type="password" autocomplete="off"></label>'.format(
                escape(_text("UI-RECOVERY-INITIAL-CREDENTIAL"))),
            _text("UI-RECOVERY-OPEN"),
        )
        result = _page(config_service, _text("UI-RECOVERY-TITLE"), body)
        result.set_cookie("csrf_token", csrf, httponly=True, samesite="strict", path="/")
        return result

    @app.post("/open")
    async def open_recovery(request: Request) -> Response:
        data = await form_data(request)
        if not same_local_request(request, data):
            return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
        with lock:
            if state["opened"]:
                return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
            try:
                owner_manager.check_windows_owner()
            except AuthError:
                auth_store._audit("owner_recovery", "", action="recovery_start_refused_owner")
                return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
            if not hmac.compare_digest(data.get("start_token", "").encode(), launch_token.encode()):
                return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
            try:
                launch_manager.consume_recovery_start_token(data.get("start_token", ""))
            except AuthError:
                return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
            state["opened"] = True
            state["ticket"] = secrets.token_urlsafe(nonce_bytes)
            auth_store._audit("owner_recovery", "", action="recovery_start_opened")
        csrf = secrets.token_urlsafe(nonce_bytes)
        labels = (("administrator_name", "UI-RECOVERY-ADMIN", "text"),
                  ("recovery_code", "UI-RECOVERY-CODE", "password"),
                  ("password", "UI-RECOVERY-REPLACEMENT-CREDENTIAL", "password"),
                  ("confirm", "UI-RECOVERY-REPLACEMENT-CREDENTIAL-CONFIRMATION", "password"))
        fields = "".join('<label>{}<input name="{}" type="{}" autocomplete="off"></label>'.format(
            escape(_text(label)), name, kind) for name, label, kind in labels)
        result = _page(config_service, _text("UI-RECOVERY-TITLE"), form("/recover", csrf, fields, _text("UI-RECOVERY-SUBMIT")))
        result.set_cookie("csrf_token", csrf, httponly=True, samesite="strict", path="/")
        result.set_cookie("recovery_ticket", state["ticket"], httponly=True, samesite="strict", path="/")
        return result

    @app.post("/recover")
    async def recover(request: Request) -> Response:
        data = await form_data(request)
        ticket = request.cookies.get("recovery_ticket", "")
        if not same_local_request(request, data) or not hmac.compare_digest(ticket, state["ticket"]) or not state["opened"]:
            return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
        if not hmac.compare_digest(data.get("password", "").encode(), data.get("confirm", "").encode()):
            return _page(config_service, _text("UI-RECOVERY-CREDENTIAL-MISMATCH"), "", HTTPStatus.BAD_REQUEST)
        try:
            check_new_password(data.get("password", ""), auth_store.cfg, config_service=config_service)
        except AuthError:
            minimum = auth_store.cfg.get("auth.min_password_length")
            return _page(config_service, _text("UI-RECOVERY-CREDENTIAL-RULE", minimum=minimum), "", HTTPStatus.BAD_REQUEST)
        try:
            new_code = owner_manager.recover_account_password(
                data.get("recovery_code", ""), data.get("administrator_name", ""), data.get("password", "")
            )
        except AuthError as exc:
            if exc.message_id in {"MSG-SEC-12", "MSG-SEC-13"}:
                return _page(config_service, _text("UI-RECOVERY-LEDGER-REFUSED"), "", HTTPStatus.CONFLICT)
            return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.BAD_REQUEST)
        state["pending_code"] = new_code
        csrf = secrets.token_urlsafe(nonce_bytes)
        body = "<p>{}</p><pre>{}</pre>".format(
            escape(_text("UI-RECOVERY-CODE-ONCE", count=len(code_store.confirmation_suffix(new_code)))), escape(new_code))
        body += form("/confirm", csrf,
                     '<label>{}<input name="confirmation" type="password" autocomplete="off"></label>'.format(
                         escape(_text("UI-RECOVERY-CONFIRM"))), _text("UI-RECOVERY-CONFIRM"))
        result = _page(config_service, _text("UI-RECOVERY-TITLE"), body)
        result.set_cookie("csrf_token", csrf, httponly=True, samesite="strict", path="/")
        return result

    @app.post("/confirm")
    async def confirm_code(request: Request) -> Response:
        data = await form_data(request)
        if not same_local_request(request, data) or not hmac.compare_digest(
            request.cookies.get("recovery_ticket", ""), state["ticket"]
        ):
            return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.FORBIDDEN)
        if not state["pending_code"] or not hmac.compare_digest(
            data.get("confirmation", "").encode(), code_store.confirmation_suffix(state["pending_code"]).encode()
        ):
            return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.BAD_REQUEST)
        try:
            code_store.mark_confirmed(state["pending_code"])
        except AuthError:
            return _page(config_service, _text("UI-RECOVERY-FAILED"), "", HTTPStatus.BAD_REQUEST)
        state["pending_code"] = ""
        auth_store._audit("owner_recovery", "", action="recovery_code_confirmed")
        if callable(stop_server):
            stop_server()
        return _page(config_service, _text("UI-RECOVERY-TITLE"), "<p>{}</p>".format(escape(_text("UI-RECOVERY-DONE"))))

    return app


def run_recovery_server(*, settings_file: Path | str | None = None) -> int:
    from autorag.app_main import _codec, app_root, settings_path, settings_service
    from autorag.engine.audit import AuditStore
    from autorag.engine.auth_recovery import OwnerRecoveryManager
    from autorag.engine.auth_store import AuthStore, BootstrapManager, KeyringVault
    from autorag.engine.config import ConfigService
    from autorag.engine.egress_guard import EgressGuard

    base = ConfigService()
    svc = settings_service(settings_path(settings_file, base))
    cfg = svc.load()
    root = app_root(svc)
    host = str(svc.safety_floor("network.engine_host"))
    port = int(cfg.get("network.engine_port"))
    logs = root / str(svc.engine_setting("app_main", "log_folder"))
    egress = EgressGuard.from_config(cfg, config_service=svc,
                                     audit_db_path=logs / str(svc.engine_setting("app_main", "audit_file")),
                                     last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
    stack = contextlib.ExitStack()
    stack.enter_context(egress.socket_guard.intercept_sockets())
    egress.start_watchdog()
    stack.callback(egress.stop_watchdog)
    try:
        listener = egress.open_web_listener(port)
    except OSError:
        print(_text("UI-RECOVERY-ALREADY-RUNNING"))
        stack.close()
        return 1
    vault = KeyringVault(str(svc.engine_setting("app_main", "keyring_service")))
    audit = AuditStore(root / str(svc.engine_setting("app_main", "audit_file")))
    auth = AuthStore(root / str(svc.engine_setting("app_main", "auth_file")), cfg, config_service=svc,
                     codec=_codec(vault, cfg, svc), audit_store=audit, ledger_vault=vault)
    code_store = RecoveryCodeStore(root, config_service=svc)
    token_manager = BootstrapManager(auth, root / str(svc.engine_setting("app_main", "first_admin_token_file")),
                                     cfg, config_service=svc)
    owner = OwnerRecoveryManager(auth, vault, code_store, config_service=svc)
    try:
        owner.check_windows_owner()
    except AuthError:
        auth._audit("owner_recovery", "", action="recovery_start_refused_owner")
        print(_text("UI-RECOVERY-OWNER-REFUSED"))
        listener.close()
        stack.close()
        return 1
    if auth.user_count() == 0:
        print(_text("UI-RECOVERY-FAILED"))
        listener.close()
        stack.close()
        return 1
    token = token_manager.issue_recovery_start_token()
    print(token_manager.reveal_to_launcher())
    server: uvicorn.Server
    app = create_recovery_app(svc, auth, code_store, token_manager, token, owner,
                              stop_server=lambda: setattr(server, "should_exit", True))
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False))
    ttl = cfg.get("auth.bootstrap_token_ttl_min")
    timer = threading.Timer(timedelta(minutes=int(ttl)).total_seconds(),
                            lambda: setattr(server, "should_exit", True))
    timer.daemon = True
    timer.start()
    try:
        server.run(sockets=[listener])
    finally:
        timer.cancel()
        token_manager.token_path.unlink(missing_ok=True)
        listener.close()
        stack.close()
    return 0
