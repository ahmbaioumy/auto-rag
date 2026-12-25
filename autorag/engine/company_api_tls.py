"""WO-G1 Step 10: C3 company model API TLS wiring, locked disabled gate, pre-send ACL & audit."""

from __future__ import annotations

import hashlib
import os
import ssl
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
import keyring
import truststore

from autorag.engine import audit as _audit_mod
from autorag.engine.audit import AuditStore, EngineDigest
from autorag.engine.config import ConfigService, EngineConfig, get_message
from autorag.engine.egress_guard import (
    RELEASE_LOCK,
    EgressBlockedError,
    EgressGuard,
    build_guarded_httpx_client,
)
from autorag.engine.stop_errors import ModelDeadlineError

C3_CLOSURE_STATUS = "PENDING_OWNER_COMPANY_ENDPOINT"
EPHEMERAL_CA_EVIDENCE_LABEL = "injected trust, not user-store evidence"
_COMPANY_ROUTES = frozenset({"company_model_api", "local_first_with_company_fallback"})


class CompanyApiConfigError(ValueError):
    """Raised when company model API config or URL violates offline/TLS safety rules."""


class CompanyApiAccessDeniedError(PermissionError):
    """Raised when a principal is denied before any company API request is built or sent."""


class CompanyApiVaultError(RuntimeError):
    """Raised when the OS credential vault cannot supply the company API key."""


@dataclass(frozen=True)
class PrincipalContext:
    """Authenticated caller identity evaluated pre-send against allowed roles."""

    principal_id: str
    roles: tuple[str, ...]
    status: str = "active"


def get_c3_closure_status() -> str:
    """Return C3 closure status (stays PENDING until OWNER-C3-01 real company endpoint)."""
    return C3_CLOSURE_STATUS


def _msg_off_03(config_key: str, *, config_service: ConfigService | None = None) -> str:
    svc = config_service or ConfigService()
    return f"MSG-OFF-03: {svc.get_message('MSG-OFF-03', config_key=config_key)}"


def ensure_company_api_allowed(
    cfg: EngineConfig,
    *,
    requested_source: str | None = None,
    config_service: ConfigService | None = None,
) -> None:
    """Enforce locked model.company_api_enabled == false gate for both company routes."""
    source = requested_source if requested_source is not None else str(cfg.get("model.source"))
    if source in _COMPANY_ROUTES and not bool(cfg.get("model.company_api_enabled")):
        raise CompanyApiConfigError(
            _msg_off_03("model.company_api_enabled", config_service=config_service)
        )
    if not bool(cfg.get("model.company_api_enabled")):
        raise CompanyApiConfigError(
            _msg_off_03("model.company_api_enabled", config_service=config_service)
        )


def create_truststore_ssl_context() -> truststore.SSLContext:
    """Initialize read-only OS-store TLS client context via truststore (zero OS store writes)."""
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _snapshot_windows_cert_stores() -> tuple[frozenset[str], frozenset[str]]:
    root_hashes = frozenset(
        hashlib.sha256(cert_bytes).hexdigest()
        for cert_bytes, _enc, _trust in ssl.enum_certificates("ROOT")
    )
    ca_hashes = frozenset(
        hashlib.sha256(cert_bytes).hexdigest()
        for cert_bytes, _enc, _trust in ssl.enum_certificates("CA")
    )
    return root_hashes, ca_hashes


def measure_os_cert_store_writes(fn: Callable[[], Any]) -> tuple[int, str]:
    """Measure Windows CurrentUser ROOT/CA cert-store mutations across fn() execution."""
    before_root, before_ca = _snapshot_windows_cert_stores()
    fn()
    after_root, after_ca = _snapshot_windows_cert_stores()
    writes = len(after_root ^ before_root) + len(after_ca ^ before_ca)
    note = (
        "Before/after sha256 thumbprint snapshot via ssl.enum_certificates('ROOT') "
        "and ssl.enum_certificates('CA')"
    )
    return writes, note


def validate_company_api_url(
    url: str,
    *,
    guard: EgressGuard,
    config_service: ConfigService | None = None,
) -> tuple[str, int]:
    """Validate https:// scheme and EgressGuard allowlist for company model API URL."""
    parsed = urlsplit(str(url).strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise CompanyApiConfigError(
            _msg_off_03("model.company_api_url", config_service=config_service)
        )
    port = int(parsed.port or 443)
    host = parsed.hostname
    try:
        guard.check_http_target(host, port)
    except EgressBlockedError as exc:
        raise CompanyApiConfigError(
            _msg_off_03("network.allowed_hosts", config_service=config_service)
        ) from exc
    return host, port


class EgressPinnedHttpxTransport(httpx.BaseTransport):
    """httpx transport using EgressGuard IPv4 pinning + explicit sni_hostname TLS verification."""

    def __init__(
        self,
        *,
        guard: EgressGuard,
        ssl_context: ssl.SSLContext,
        sni_hostname: str | None = None,
        evidence_label: str = EPHEMERAL_CA_EVIDENCE_LABEL,
        config_service: ConfigService | None = None,
    ) -> None:
        self.guard = guard
        self.ssl_context = ssl_context
        self.sni_hostname = sni_hostname
        self.evidence_label = evidence_label
        self.config_service = config_service
        self._inner = httpx.HTTPTransport(
            verify=ssl_context,
            trust_env=False,
            http1=True,
            http2=False,
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.guard.ensure_healthy()
        if request.url.scheme.lower() != "https" or not request.url.host:
            raise CompanyApiConfigError(
                _msg_off_03("model.company_api_url", config_service=self.config_service)
            )
        original_host = request.url.host
        port = int(request.url.port or 443)
        try:
            pinned_ip = self.guard.check_http_target(original_host, port)
        except EgressBlockedError as exc:
            raise CompanyApiConfigError(
                _msg_off_03("network.allowed_hosts", config_service=self.config_service)
            ) from exc

        pinned_url = request.url.copy_with(host=pinned_ip, port=port)
        headers = httpx.Headers(request.headers)
        if "host" not in headers:
            headers["Host"] = original_host
        extensions = dict(request.extensions)
        extensions["sni_hostname"] = self.sni_hostname or original_host

        pinned_request = httpx.Request(
            method=request.method,
            url=pinned_url,
            headers=headers,
            content=request.content,
            extensions=extensions,
        )
        response = self._inner.handle_request(pinned_request)
        if not self.guard.is_healthy():
            response.close()
            self.guard.ensure_healthy()
        return response

    def close(self) -> None:
        self._inner.close()


def is_principal_authorized(
    principal: PrincipalContext | None,
    allowed_roles: set[str] | frozenset[str],
) -> bool:
    """Default-deny pre-send ACL check (Q13)."""
    if principal is None or principal.status != "active":
        return False
    return bool(set(principal.roles) & set(allowed_roles))


def _default_vault_reader(secret_name: str) -> str:
    val = keyring.get_password("autorag", secret_name)
    if not val:
        raise CompanyApiVaultError(get_message("MSG-ACC-04-DETAIL"))
    return val


def send_company_api_request(
    *,
    cfg: EngineConfig,
    guard: EgressGuard,
    audit_store: AuditStore,
    principal: PrincipalContext | None,
    allowed_roles: set[str] | frozenset[str],
    url: str,
    model_id: str,
    context_text: str,
    vault_get_secret: Callable[[str], str] | None = None,
    ssl_context: ssl.SSLContext | None = None,
    config_service: ConfigService | None = None,
    logger: Any | None = None,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Execute company model API call with locked gate, pre-send ACL, pinned TLS, and audit row."""
    guard.ensure_healthy()
    svc = config_service or ConfigService()
    if deadline is not None and time.monotonic() >= deadline:
        audit_store.record_event(
            kind="result_discarded_on_stop",
            rule_id="OWN-14",
            pid=os.getpid(),
            protocol="HTTPS",
            remote_ip=str(svc.safety_floor("network.engine_host")),
            remote_port=int(svc.engine_setting("audit", "sentinel_no_port")),
            details={"reason": "deadline_exceeded"},
        )
        raise ModelDeadlineError(svc.get_message("MSG-OFF-05"))
    ensure_company_api_allowed(cfg, requested_source="company_model_api", config_service=svc)

    # Pre-send ACL check BEFORE any HTTP request is constructed or sent.
    if not is_principal_authorized(principal, allowed_roles):
        raise CompanyApiAccessDeniedError(svc.get_message("MSG-ACC-01"))
    assert principal is not None

    if ssl_context is not None:
        if ssl_context.verify_mode != ssl.CERT_REQUIRED or not bool(ssl_context.check_hostname):
            raise CompanyApiConfigError(svc.get_message("MSG-OFF-03-SSL"))

    host, port = validate_company_api_url(url, guard=guard, config_service=svc)
    pinned_ip = guard.check_http_target(host, port)

    reader = vault_get_secret or _default_vault_reader
    api_key = reader("company_model_api_key")
    if not api_key:
        raise CompanyApiVaultError(svc.get_message("MSG-ACC-04"))

    encoded_context = context_text.encode("utf-8")
    context_sha256 = EngineDigest(hashlib.sha256(encoded_context).hexdigest())
    context_bytes = len(encoded_context)

    correlation_id = uuid.uuid4().hex
    audit_details = {
        "destination_host": host,
        "model_id": model_id,
        "principal": principal.principal_id,
        "context_sha256": context_sha256,
        "context_bytes": context_bytes,
        "correlation_id": correlation_id,
    }
    audit_store.record_event(
        kind="company_api_call",
        rule_id="OWN-14",
        pid=os.getpid(),
        protocol="HTTPS",
        remote_ip=pinned_ip,
        remote_port=port,
        details=audit_details,
    )
    try:
        guard.ensure_healthy()
    except EgressBlockedError:
        audit_store.record_event(
            kind="result_discarded_on_halt",
            rule_id="OWN-14",
            pid=os.getpid(),
            protocol="HTTPS",
            remote_ip=pinned_ip,
            remote_port=port,
            details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
        )
        raise
    if logger is not None:
        logger.info("company_api_call", **audit_details)

    tls_ctx = ssl_context if ssl_context is not None else create_truststore_ssl_context()
    transport = EgressPinnedHttpxTransport(
        guard=guard,
        ssl_context=tls_ctx,
        sni_hostname=host,
        config_service=svc,
    )
    with build_guarded_httpx_client(guard, transport=transport, timeout=float(cfg.get("model.request_timeout_sec"))) as client:
        response = client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model_id, "context": context_text},
        )
        payload = {
            "status_code": response.status_code,
            "destination_host": host,
            "model_id": model_id,
            "context_sha256": context_sha256,
            "context_bytes": context_bytes,
            "c3_closure_status": C3_CLOSURE_STATUS,
        }
        masked = _audit_mod.mask_released(
            payload,
            audit_store._known_sensitive,  # noqa: SLF001
            config=cfg,
            config_service=svc,
        )
        halted: EgressBlockedError | None = None
        deadline_hit = False
        with RELEASE_LOCK:  # ONE lock: checks -> audit (pre-commit deadline check) -> post-audit check -> return
            if deadline is not None and time.monotonic() >= deadline:
                deadline_hit = True
            else:
                try:
                    guard.ensure_healthy()
                except EgressBlockedError as exc:
                    halted = exc
            if halted is None and not deadline_hit:
                def _check_deadline_before_commit() -> None:
                    if deadline is not None and time.monotonic() >= deadline:
                        raise ModelDeadlineError(svc.get_message("MSG-OFF-05"))

                try:
                    audit_store.record_event(
                        kind="company_api_call_released",
                        rule_id="OWN-14",
                        pid=os.getpid(),
                        protocol="HTTPS",
                        remote_ip=pinned_ip,
                        remote_port=port,
                        details={**audit_details, "status": "ok"},
                        before_commit=_check_deadline_before_commit,
                    )
                except ModelDeadlineError:
                    deadline_hit = True
                else:
                    if deadline is not None and time.monotonic() >= deadline:
                        deadline_hit = True
                    else:
                        try:  # post-audit check: a halt that landed during the audit write discards the answer
                            guard.ensure_healthy()
                        except EgressBlockedError as exc:
                            halted = exc
                        else:
                            return masked
        response.close()
        if halted is not None:
            audit_store.record_event(
                kind="result_discarded_on_halt",
                rule_id="OWN-14",
                pid=os.getpid(),
                protocol="HTTPS",
                remote_ip=pinned_ip,
                remote_port=port,
                details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
            )
            raise halted
        audit_store.record_event(
            kind="result_discarded_on_stop",
            rule_id="OWN-14",
            pid=os.getpid(),
            protocol="HTTPS",
            remote_ip=pinned_ip,
            remote_port=port,
            details={"correlation_id": correlation_id, "reason": "deadline_exceeded"},
        )
        raise ModelDeadlineError(svc.get_message("MSG-OFF-05"))
