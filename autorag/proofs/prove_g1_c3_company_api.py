"""WO-G1 Step 10 Proof: C3 component proof (truststore, locked gate, ephemeral-CA, pre-send ACL & audit)."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import http.server
import json
import sqlite3
import ssl
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import patch

import httpx
import truststore

from autorag.engine import company_api_tls
from autorag.engine.audit import AuditStore, configure_audit_logger
from autorag.engine.company_api_tls import (
    EPHEMERAL_CA_EVIDENCE_LABEL,
    CompanyApiAccessDeniedError,
    CompanyApiConfigError,
    EgressPinnedHttpxTransport,
    PrincipalContext,
    create_truststore_ssl_context,
    ensure_company_api_allowed,
    get_c3_closure_status,
    measure_os_cert_store_writes,
    send_company_api_request,
    validate_company_api_url,
)
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.testsupport.tds_fixtures import _generate_ephemeral_ca_and_server_cert

DEFAULT_OUT_PATH = Path("PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_c3_company_api.json")
_EXPECTED_HOST = "llm-internal.corp.local"
_WRONG_HOST = "wrong-llm.corp.local"
_PROOF_FAKE_KEY = "sk-proof-fake-c3-key-never-logged-0001"
_PROOF_RAW_TEXT = "Customer John Smith account 123456 phone 555-0142"


@contextmanager
def _loopback_https_server(
    srv_pem: Path,
    key_pem: Path,
    *,
    request_counter: list[int] | None = None,
) -> Iterator[int]:
    counter = request_counter if request_counter is not None else [0]

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            counter[0] += 1
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length) if length > 0 else b""
            body = json.dumps({"status": "ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(srv_pem), keyfile=str(key_pem))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _unwrap_ssl_cert_error(exc: BaseException) -> ssl.SSLCertVerificationError | None:
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLCertVerificationError):
            return cur
        cur = cur.__cause__ or cur.__context__
    return None


def _build_guard(tmp_dir: Path, svc: ConfigService) -> EgressGuard:
    return EgressGuard(
        allowed_hosts=["127.0.0.1", _EXPECTED_HOST],
        allowed_cidrs=[],
        resolve_and_check_ip=True,
        engine_host="127.0.0.1",
        poll_ms=250,
        config_service=svc,
        audit_db_path=tmp_dir / "audit.sqlite",
        last_block_path=tmp_dir / "last_egress_block.json",
    )


def run_proof(out_path: Path = DEFAULT_OUT_PATH) -> dict[str, Any]:
    """Execute C3 component proof and write exact Step 10 evidence JSON."""
    svc = ConfigService()
    cfg = svc.load()

    # 1. Locked disabled gate for both company routes
    routes_blocked = (
        not bool(cfg.get("model.company_api_enabled"))
        and bool(svc._locked_keys.get("model.company_api_enabled") is False)
    )
    for route in ("company_model_api", "local_first_with_company_fallback"):
        try:
            ensure_company_api_allowed(cfg, requested_source=route, config_service=svc)
            routes_blocked = False
        except CompanyApiConfigError as exc:
            if "MSG-OFF-03" not in str(exc):
                routes_blocked = False

    is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    truststore_ok = False
    ephemeral_ok = False
    acl_denied_requests_sent = -1
    audit_zero_secrets = False

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        valid_dir = tmp_path / "valid"
        wrong_dir = tmp_path / "wrong"
        valid_dir.mkdir()
        wrong_dir.mkdir()

        ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(valid_dir, _EXPECTED_HOST)
        _, wrong_srv_pem, wrong_key_pem = _generate_ephemeral_ca_and_server_cert(wrong_dir, _WRONG_HOST)
        guard = _build_guard(tmp_path, svc)

        # 2. truststore wiring + zero OS cert-store writes + untrusted loopback rejection
        def _probe_truststore() -> None:
            nonlocal truststore_ok
            ctx = create_truststore_ssl_context()
            if not isinstance(ctx, truststore.SSLContext):
                return
            with _loopback_https_server(srv_pem, key_pem) as port:
                guard.allow_loopback_port(port)
                guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
                guard.socket_guard.allowlist.add(("127.0.0.1", port))
                transport = EgressPinnedHttpxTransport(
                    guard=guard,
                    ssl_context=ctx,
                    sni_hostname=_EXPECTED_HOST,
                )
                with httpx.Client(transport=transport, follow_redirects=False, trust_env=False) as client:
                    try:
                        client.post(f"https://{_EXPECTED_HOST}:{port}/v1/chat", json={"ping": 1})
                    except httpx.ConnectError as exc:
                        truststore_ok = (not is_admin) and (_unwrap_ssl_cert_error(exc) is not None)

        os_cert_store_writes, _measurement_note = measure_os_cert_store_writes(_probe_truststore)

        # 3. Ephemeral-CA positive & negative controls (injected trust, not user-store evidence)
        ephemeral_ctx = ssl.create_default_context(cafile=str(ca_pem))
        san_match_ok = False
        san_mismatch_rejected = False
        http_rejected = False
        unallowlisted_rejected = False

        with _loopback_https_server(srv_pem, key_pem) as port:
            guard.allow_loopback_port(port)
            guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
            guard.socket_guard.allowlist.add(("127.0.0.1", port))
            transport = EgressPinnedHttpxTransport(
                guard=guard,
                ssl_context=ephemeral_ctx,
                sni_hostname=_EXPECTED_HOST,
            )
            with httpx.Client(transport=transport, follow_redirects=False, trust_env=False) as client:
                resp = client.post(f"https://{_EXPECTED_HOST}:{port}/v1/chat", json={"ok": True})
                san_match_ok = (
                    resp.status_code == 200
                    and transport.evidence_label == EPHEMERAL_CA_EVIDENCE_LABEL
                )

        with _loopback_https_server(wrong_srv_pem, wrong_key_pem) as port:
            guard.allow_loopback_port(port)
            guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
            guard.socket_guard.allowlist.add(("127.0.0.1", port))
            transport = EgressPinnedHttpxTransport(
                guard=guard,
                ssl_context=ephemeral_ctx,
                sni_hostname=_EXPECTED_HOST,
            )
            with httpx.Client(transport=transport, follow_redirects=False, trust_env=False) as client:
                try:
                    client.post(f"https://{_EXPECTED_HOST}:{port}/v1/chat", json={"ok": False})
                except httpx.ConnectError as exc:
                    san_mismatch_rejected = _unwrap_ssl_cert_error(exc) is not None

        try:
            validate_company_api_url(f"http://{_EXPECTED_HOST}:8443/v1/chat", guard=guard, config_service=svc)
        except CompanyApiConfigError as exc:
            http_rejected = "MSG-OFF-03" in str(exc)

        try:
            validate_company_api_url("https://unapproved.example.com:443/v1/chat", guard=guard, config_service=svc)
        except CompanyApiConfigError as exc:
            unallowlisted_rejected = "MSG-OFF-03" in str(exc)

        ephemeral_ok = san_match_ok and san_mismatch_rejected and http_rejected and unallowlisted_rejected

        # 4. Pre-send ACL denial + authorized test-mode audit row
        audit_db = tmp_path / "audit.sqlite"
        audit_store = AuditStore(audit_db)
        log_lines: list[str] = []
        logger = configure_audit_logger(sink=log_lines.append, log_sensitive_text=False)

        deny_counter = [0]
        with _loopback_https_server(srv_pem, key_pem, request_counter=deny_counter) as port:
            guard.allow_loopback_port(port)
            guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
            guard.socket_guard.allowlist.add(("127.0.0.1", port))
            with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                try:
                    send_company_api_request(
                        cfg=cfg,
                        guard=guard,
                        audit_store=audit_store,
                        principal=PrincipalContext(principal_id="unauth-01", roles=("viewer",), status="active"),
                        allowed_roles={"company_api_user", "admin"},
                        url=f"https://{_EXPECTED_HOST}:{port}/v1/chat",
                        model_id="corp-llm-70b",
                        context_text=_PROOF_RAW_TEXT,
                        vault_get_secret=lambda _k: _PROOF_FAKE_KEY,
                        ssl_context=ephemeral_ctx,
                        config_service=svc,
                    )
                except CompanyApiAccessDeniedError:
                    acl_denied_requests_sent = deny_counter[0]

        allow_counter = [0]
        with _loopback_https_server(srv_pem, key_pem, request_counter=allow_counter) as port:
            guard.allow_loopback_port(port)
            guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
            guard.socket_guard.allowlist.add(("127.0.0.1", port))
            with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                send_company_api_request(
                    cfg=cfg,
                    guard=guard,
                    audit_store=audit_store,
                    principal=PrincipalContext(principal_id="analyst-01", roles=("company_api_user",), status="active"),
                    allowed_roles={"company_api_user", "admin"},
                    url=f"https://{_EXPECTED_HOST}:{port}/v1/chat",
                    model_id="corp-llm-70b",
                    context_text=_PROOF_RAW_TEXT,
                    vault_get_secret=lambda _k: _PROOF_FAKE_KEY,
                    ssl_context=ephemeral_ctx,
                    config_service=svc,
                    logger=logger,
                )

        with closing(sqlite3.connect(audit_db)) as conn:
            rows = conn.execute(
                "SELECT event_type, rule_id, remote_ip, remote_port, details_json FROM audit_events"
            ).fetchall()
        if len(rows) == 1:
            details = json.loads(rows[0][4])
            expected_sha = hashlib.sha256(_PROOF_RAW_TEXT.encode("utf-8")).hexdigest()
            expected_bytes = len(_PROOF_RAW_TEXT.encode("utf-8"))
            serialized = json.dumps(rows) + "\n".join(log_lines)
            audit_zero_secrets = (
                details.get("destination_host") == _EXPECTED_HOST
                and details.get("model_id") == "corp-llm-70b"
                and details.get("principal") == "analyst-01"
                and details.get("context_sha256") == expected_sha
                and details.get("context_bytes") == expected_bytes
                and _PROOF_FAKE_KEY not in serialized
                and "John Smith" not in serialized
                and "555-0142" not in serialized
            )

    all_passed = (
        routes_blocked
        and truststore_ok
        and os_cert_store_writes == 0
        and ephemeral_ok
        and acl_denied_requests_sent == 0
        and audit_zero_secrets
    )

    result: dict[str, Any] = {
        "c3_closure_status": get_c3_closure_status(),
        "company_routes_locked_disabled": routes_blocked,
        "truststore_wired": truststore_ok,
        "os_cert_store_writes": os_cert_store_writes,
        "ephemeral_ca_evidence_label": EPHEMERAL_CA_EVIDENCE_LABEL,
        "ephemeral_ca_controls_status": "PASS" if ephemeral_ok else "FAIL",
        "pre_send_acl_denied_requests_sent": acl_denied_requests_sent,
        "audit_row_verified_zero_secrets": audit_zero_secrets,
        "status": "PASS" if all_passed else "FAIL",
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G1 Step 10 C3 component proof")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH, help="Output JSON evidence path")
    args = parser.parse_args(argv)
    result = run_proof(out_path=args.out)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
