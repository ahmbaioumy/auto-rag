"""Owner-only, recovery-only web listener. The normal application never mounts these routes."""
from __future__ import annotations

import contextlib
import hmac
import os
import secrets
import threading
from datetime import timedelta
from html import escape
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import uvicorn
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from autorag.engine.auth_recovery import OwnerRecoveryManager, RecoveryCodeStore, check_windows_owner
from autorag.engine.auth_session import AuthError
from autorag.engine.auth_session import check_new_password
from autorag.ui.render import render_app_shell


def _text(key: str, **values: Any) -> str:
    strings = Path(__file__).with_name("strings.proposal.yaml")
    catalog = yaml.safe_load(strings.read_text(encoding="utf-8")) or {}
    return str(catalog[key]).format(**values)


def _page(config_service: Any, title: str, body: str, status: int = HTTPStatus.OK) -> HTMLResponse:
    from autorag.ui.server import _REFERRER_POLICY, _shell  # the same policy as the app: a browser must send its Origin

    shell = _shell(config_service, nav=False)
    return HTMLResponse(render_app_shell(shell, '<section><h1>{}</h1>{}</section>'.format(escape(title), body)),
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                 "Referrer-Policy": _REFERRER_POLICY, "Content-Security-Policy": "default-src 'none'; style-src 'self'; "
                 "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"},
    )


def _notice(key: str, **values: Any) -> str:
    return '<p class="notice" role="alert">{}</p>'.format(escape(_text(key, **values)))


def _input(name: str, label: str, kind: str = "text", autocomplete: str = "off") -> str:
    return '<label for="{0}">{1}</label><input id="{0}" name="{0}" type="{2}" autocomplete="{3}" spellcheck="false" required>' \
        .format(name, escape(_text(label)), kind, autocomplete)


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
        origin = urlsplit(request.headers.get("origin", ""))
        return (
            request.client is not None
            and request.client.host == expected
            and host == expected
            and origin.scheme == "http"
            and origin.netloc == "{}:{}".format(expected, config_service.load().get("network.engine_port"))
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

    def with_csrf(title: str, body: Any, request: Request | None, status: int = HTTPStatus.OK) -> HTMLResponse:
        # A page shown again keeps the value the browser already has, so two refusals read exactly the same.
        csrf = (request.cookies.get("csrf_token", "") if request is not None else "") or secrets.token_urlsafe(nonce_bytes)
        result = _page(config_service, title, body(csrf), status)
        result.set_cookie("csrf_token", csrf, httponly=True, samesite="strict", path="/")
        return result

    def start_form(request: Request | None, message: str = "", status: int = HTTPStatus.OK) -> HTMLResponse:
        return with_csrf(_text("UI-RECOVERY-TITLE"), lambda csrf: message + form(
            "/open", csrf, _input("start_token", "UI-RECOVERY-INITIAL-CREDENTIAL", "password"), _text("UI-RECOVERY-OPEN")),
            request, status)

    def reset_form(request: Request | None, message: str = "", status: int = HTTPStatus.OK) -> HTMLResponse:
        minimum = auth_store.cfg.get("auth.min_password_length")
        fields = (_input("administrator_name", "UI-RECOVERY-ADMIN", autocomplete="username")
                  + _input("recovery_code", "UI-RECOVERY-CODE")
                  + _input("password", "UI-RECOVERY-REPLACEMENT-CREDENTIAL", "password", "new-password")
                  + '<p class="hint">{}</p>'.format(escape(_text("UI-RECOVERY-CREDENTIAL-RULE", minimum=minimum)))
                  + _input("confirm", "UI-RECOVERY-REPLACEMENT-CREDENTIAL-CONFIRMATION", "password", "new-password"))
        return with_csrf(_text("UI-RECOVERY-TITLE"),
                         lambda csrf: message + form("/recover", csrf, fields, _text("UI-RECOVERY-SUBMIT")), request, status)

    def confirm_form(csrf: str) -> str:
        return form("/confirm", csrf, _input("confirmation", "UI-RECOVERY-CONFIRM-FIELD"), _text("UI-RECOVERY-CONFIRM"))

    def refused(status: int = HTTPStatus.FORBIDDEN) -> HTMLResponse:
        return _page(config_service, _text("UI-RECOVERY-CLOSED"), "<p>{}</p>".format(escape(_text("UI-RECOVERY-RESTART"))),
                     status)

    @app.get("/")
    async def recovery_page(request: Request) -> Response:
        return start_form(None)

    @app.post("/open")
    async def open_recovery(request: Request) -> Response:
        data = await form_data(request)
        if not same_local_request(request, data):
            return refused()
        with lock:
            if state["opened"]:
                return refused()
            try:
                owner_manager.check_windows_owner()
            except AuthError:
                auth_store._audit("owner_recovery", "", action="recovery_start_refused_owner")
                return refused()
            wrong_key = start_form(request, _notice("UI-RECOVERY-KEY-WRONG"), HTTPStatus.FORBIDDEN)
            if not hmac.compare_digest(data.get("start_token", "").strip().encode(), launch_token.encode()):
                return wrong_key
            try:
                launch_manager.consume_recovery_start_token(data.get("start_token", "").strip())
            except AuthError:
                return wrong_key
            state["opened"] = True
            state["ticket"] = secrets.token_urlsafe(nonce_bytes)
            auth_store._audit("owner_recovery", "", action="recovery_start_opened")
        result = reset_form(request)
        result.set_cookie("recovery_ticket", state["ticket"], httponly=True, samesite="strict", path="/")
        return result

    @app.post("/recover")
    async def recover(request: Request) -> Response:
        data = await form_data(request)
        ticket = request.cookies.get("recovery_ticket", "")
        if not same_local_request(request, data) or not hmac.compare_digest(ticket, state["ticket"]) or not state["opened"]:
            return refused()
        if not hmac.compare_digest(data.get("password", "").encode(), data.get("confirm", "").encode()):
            return reset_form(request, _notice("UI-RECOVERY-CREDENTIAL-MISMATCH"), HTTPStatus.BAD_REQUEST)
        try:
            check_new_password(data.get("password", ""), auth_store.cfg, config_service=config_service)
        except AuthError:
            minimum = auth_store.cfg.get("auth.min_password_length")
            return reset_form(request, _notice("UI-RECOVERY-CREDENTIAL-RULE", minimum=minimum), HTTPStatus.BAD_REQUEST)
        try:
            new_code = owner_manager.recover_account_password(
                data.get("recovery_code", "").strip(), data.get("administrator_name", "").strip(), data.get("password", "")
            )
        except AuthError as exc:
            if exc.message_id in {"MSG-SEC-12", "MSG-SEC-13"}:
                return _page(config_service, _text("UI-RECOVERY-CLOSED"),
                             "<p>{}</p>".format(escape(_text("UI-RECOVERY-LEDGER-REFUSED"))), HTTPStatus.CONFLICT)
            return reset_form(request, _notice("UI-RECOVERY-FAILED"), HTTPStatus.BAD_REQUEST)
        state["pending_code"] = new_code
        count = len(code_store.confirmation_suffix(new_code))
        return with_csrf(_text("UI-RECOVERY-TITLE"), lambda csrf: "<p>{}</p><pre>{}</pre>".format(
            escape(_text("UI-RECOVERY-CODE-ONCE", count=count)), escape(new_code)) + confirm_form(csrf), request)

    @app.post("/confirm")
    async def confirm_code(request: Request) -> Response:
        data = await form_data(request)
        if not same_local_request(request, data) or not hmac.compare_digest(
            request.cookies.get("recovery_ticket", ""), state["ticket"]
        ) or not state["pending_code"]:
            return refused()

        def again() -> HTMLResponse:
            count = len(code_store.confirmation_suffix(state["pending_code"]))
            return with_csrf(_text("UI-RECOVERY-TITLE"), lambda csrf: _notice("UI-RECOVERY-CONFIRM-WRONG", count=count)
                             + confirm_form(csrf), request, HTTPStatus.BAD_REQUEST)

        if not hmac.compare_digest(data.get("confirmation", "").strip().encode(),
                                   code_store.confirmation_suffix(state["pending_code"]).encode()):
            return again()
        try:
            code_store.mark_confirmed(state["pending_code"])
        except AuthError:
            return refused(HTTPStatus.BAD_REQUEST)
        state["pending_code"] = ""
        auth_store._audit("owner_recovery", "", action="recovery_code_confirmed")
        if callable(stop_server):
            stop_server()
        return _page(config_service, _text("UI-RECOVERY-TITLE"), "<p>{}</p>".format(escape(_text("UI-RECOVERY-DONE"))))

    return app


def _audit_owner_refusal(base: Any, root: Path, settings_file: Path | str | None) -> None:
    """One audit row in the installation's own file, only when both files are already there; never creates, never raises."""
    from autorag.app_main import audit_log_folder, settings_path
    from autorag.engine.audit import AuditStore
    from autorag.engine.auth_store import _RULE_ID
    from autorag.engine.config import ConfigService

    try:
        path = settings_path(settings_file, base)
        if not path.is_file():
            return
        svc = ConfigService(user_config_path=path)
        audit_file = audit_log_folder(svc.load(), root) / str(svc.engine_setting("app_main", "audit_file"))
        if not audit_file.is_file():
            return
        AuditStore(audit_file).record_event(
            kind="owner_recovery", rule_id=_RULE_ID, pid=os.getpid(), protocol="SQLITE",
            remote_ip=str(svc.safety_floor("network.engine_host")),
            remote_port=int(svc.engine_setting("audit", "sentinel_no_port")),
            details={"action": "recovery_start_refused_owner"})
    except Exception:  # noqa: BLE001 - somebody else's Windows account: a file he may not touch must not end in a traceback
        return


def run_recovery_server(*, settings_file: Path | str | None = None) -> int:
    from autorag.app_main import SettingsFileError, _codec, app_root, audit_log_folder, settings_path, settings_service
    from autorag.engine.audit import AuditStore
    from autorag.engine.auth_store import AuthStore, BootstrapManager, KeyringVault
    from autorag.engine.config import ConfigService
    from autorag.engine.egress_guard import EgressGuard

    base = ConfigService()
    root = app_root(base)
    auth_file = root / str(base.engine_setting("app_main", "auth_file"))
    # The owner check comes first: nothing is created, and no file or password store is read, for another Windows user.
    try:
        if not root.is_dir():
            print(_text("UI-RECOVERY-NOT-INSTALLED"), flush=True)
            return 1
        check_windows_owner(root, base)
        installed = auth_file.is_file()
    except (AuthError, OSError):
        _audit_owner_refusal(base, root, settings_file)
        print(_text("UI-RECOVERY-OWNER-REFUSED"), flush=True)
        return 1
    if not installed:
        print(_text("UI-RECOVERY-NOT-INSTALLED"), flush=True)
        return 1
    try:
        svc = settings_service(settings_path(settings_file, base))
    except SettingsFileError as exc:
        print(exc.text, flush=True)
        return 1
    cfg = svc.load()
    host = str(svc.safety_floor("network.engine_host"))
    port = int(cfg.get("network.engine_port"))
    logs = audit_log_folder(cfg, root)
    logs.mkdir(parents=True, exist_ok=True)
    audit_file = logs / str(svc.engine_setting("app_main", "audit_file"))
    egress = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=audit_file,
                                     last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
    with contextlib.ExitStack() as stack:
        stack.enter_context(egress.socket_guard.intercept_sockets())
        egress.start_watchdog()
        stack.callback(egress.stop_watchdog)
        try:
            listener = egress.open_web_listener(port)
        except OSError:
            print(_text("UI-RECOVERY-ALREADY-RUNNING"), flush=True)
            return 1
        stack.callback(listener.close)
        code_store = RecoveryCodeStore(root, config_service=svc)
        if not code_store.file_path.is_file():
            print(_text("UI-RECOVERY-NO-CODE"), flush=True)
            return 1
        try:
            vault = KeyringVault(str(svc.engine_setting("g9_security", "keyring_service")))
            auth = AuthStore(auth_file, cfg, config_service=svc, codec=_codec(vault, cfg, svc),
                             audit_store=AuditStore(audit_file), ledger_vault=vault)
            users = auth.user_count()
        except AuthError:
            print(_text("UI-RECOVERY-LEDGER-REFUSED"), flush=True)
            return 1
        if users == 0:
            print(_text("UI-RECOVERY-NOT-INSTALLED"), flush=True)
            return 1
        token_manager = BootstrapManager(auth, root / str(svc.engine_setting("app_main", "first_admin_token_file")),
                                         cfg, config_service=svc)
        owner = OwnerRecoveryManager(auth, vault, code_store, config_service=svc)
        token = token_manager.issue_recovery_start_token()
        stack.callback(token_manager.token_path.unlink, missing_ok=True)
        ttl = int(cfg.get("auth.bootstrap_token_ttl_min"))
        address = urlunsplit(("http", "{}:{}".format(host, port), "/", "", ""))
        print(_text("UI-RECOVERY-START-INSTRUCTIONS", address=address, start_key=token_manager.reveal_to_launcher(),
                    minutes=ttl), flush=True)
        server: uvicorn.Server
        app = create_recovery_app(svc, auth, code_store, token_manager, token, owner,
                                  stop_server=lambda: setattr(server, "should_exit", True))
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False))
        timer = threading.Timer(timedelta(minutes=ttl).total_seconds(), lambda: setattr(server, "should_exit", True))
        timer.daemon = True
        timer.start()
        stack.callback(timer.cancel)
        server.run(sockets=[listener])
    return 0
