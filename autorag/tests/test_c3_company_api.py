"""WO-G1 Step 10 Tests (Tests First): C3 component proof (truststore, locked gate, ephemeral-CA, pre-send ACL & audit)."""

from __future__ import annotations

import ctypes
import hashlib
import http.server
import json
import os
import sqlite3
import ssl
import tempfile
import threading
import unittest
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
from autorag.engine.config import ConfigError, ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.testsupport.tds_fixtures import LoopbackTdsTlsServer, _generate_ephemeral_ca_and_server_cert

_FAKE_TEST_API_KEY = "sk-test-fake-c3-api-key-never-in-logs-9999"
_RAW_CUSTOMER_TEXT = "Customer Jane Doe account 987654 phone 555-0199 complaint note"
_EXPECTED_HOST = "llm-internal.corp.local"
_WRONG_HOST = "wrong-llm.corp.local"


@contextmanager
def _loopback_https_server(
    srv_pem: Path,
    key_pem: Path,
    *,
    request_counter: list[int] | None = None,
) -> Iterator[int]:
    """Start a local 127.0.0.1-only HTTPS test server."""
    counter = request_counter if request_counter is not None else [0]

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            counter[0] += 1
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length) if length > 0 else b""
            body = json.dumps({"status": "ok", "model": "test-company-model"}).encode("utf-8")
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


def _make_guard(tmp_dir: Path, svc: ConfigService, allowed_hosts: list[str] | None = None) -> EgressGuard:
    return EgressGuard(
        allowed_hosts=allowed_hosts or ["127.0.0.1", _EXPECTED_HOST],
        allowed_cidrs=[],
        resolve_and_check_ip=True,
        engine_host="127.0.0.1",
        poll_ms=250,
        config_service=svc,
        audit_db_path=tmp_dir / "audit.sqlite",
        last_block_path=tmp_dir / "last_egress_block.json",
    )


def _unwrap_ssl_cert_error(exc: BaseException) -> ssl.SSLCertVerificationError | None:
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLCertVerificationError):
            return cur
        cur = cur.__cause__ or cur.__context__
    return None


class TestC3Group1LockedDisabledGate(unittest.TestCase):
    """Requirement 1: company_api_enabled=false (locked) blocks both company routes with MSG-OFF-03."""

    def test_defaults_and_locked_schema_block_both_company_routes(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        self.assertFalse(cfg.get("model.company_api_enabled"))
        self.assertEqual(cfg.get("model.source"), "local")
        self.assertIn("model.company_api_enabled", svc._locked_keys)
        self.assertFalse(svc._locked_keys["model.company_api_enabled"])

        for route in ("company_model_api", "local_first_with_company_fallback"):
            with self.subTest(route=route):
                with self.assertRaises(ConfigError):
                    svc._validate_and_build(
                        {**cfg.to_dict(), "model": {**cfg.to_dict()["model"], "source": route}}
                    )
                with self.assertRaises(CompanyApiConfigError) as ctx:
                    ensure_company_api_allowed(cfg, requested_source=route, config_service=svc)
                self.assertIn("MSG-OFF-03", str(ctx.exception))


class TestC3Group2TruststoreWiring(unittest.TestCase):
    """Requirement 2: truststore initializes as standard user, 0 OS cert-store writes, rejects untrusted cert."""

    def test_standard_user_not_admin(self) -> None:
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        if os.environ.get("GITHUB_ACTIONS") == "true" and is_admin:
            self.skipTest(
                "GitHub-hosted runners run as Administrator; "
                "standard-user proof (OWN-19) is enforced on local and clean-PC runs only."
            )
        self.assertFalse(is_admin)

    def test_truststore_standard_user_zero_writes_and_rejects_untrusted_loopback(self) -> None:
        self.assertEqual(get_c3_closure_status(), "PENDING_OWNER_COMPANY_ENDPOINT")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(tmp_path, _EXPECTED_HOST)

            def _init_and_probe() -> None:
                ctx = create_truststore_ssl_context()
                self.assertIsInstance(ctx, truststore.SSLContext)
                svc = ConfigService()
                guard = _make_guard(tmp_path, svc)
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
                        with self.assertRaises(httpx.ConnectError) as err_ctx:
                            client.post(f"https://{_EXPECTED_HOST}:{port}/v1/chat", json={"ping": 1})
                        self.assertIsNotNone(_unwrap_ssl_cert_error(err_ctx.exception))

            writes, measurement_note = measure_os_cert_store_writes(_init_and_probe)
            self.assertEqual(writes, 0)
            self.assertIn("enum_certificates", measurement_note)


class TestC3Group3EphemeralCaControls(unittest.TestCase):
    """Requirement 3: Ephemeral-CA controls via EgressGuard IPv4-pinned + sni_hostname httpx transport."""

    def test_ephemeral_ca_san_match_mismatch_http_and_unallowlisted(self) -> None:
        self.assertEqual(EPHEMERAL_CA_EVIDENCE_LABEL, "injected trust, not user-store evidence")
        svc = ConfigService()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            valid_dir = tmp_path / "valid"
            wrong_dir = tmp_path / "wrong"
            valid_dir.mkdir()
            wrong_dir.mkdir()

            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(valid_dir, _EXPECTED_HOST)
            _, wrong_srv_pem, wrong_key_pem = _generate_ephemeral_ca_and_server_cert(wrong_dir, _WRONG_HOST)

            ephemeral_ctx = ssl.create_default_context(cafile=str(ca_pem))
            guard = _make_guard(tmp_path, svc)

            # 3a. Matching SAN passes (injected trust)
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
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(transport.evidence_label, "injected trust, not user-store evidence")

            # 3b. Mismatched SAN fails with SSLCertVerificationError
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
                    with self.assertRaises(httpx.ConnectError) as err_ctx:
                        client.post(f"https://{_EXPECTED_HOST}:{port}/v1/chat", json={"ok": False})
                    self.assertIsNotNone(_unwrap_ssl_cert_error(err_ctx.exception))

            # 3c. http:// rejected with MSG-OFF-03
            with self.assertRaises(CompanyApiConfigError) as http_ctx:
                validate_company_api_url(f"http://{_EXPECTED_HOST}:8443/v1/chat", guard=guard, config_service=svc)
            self.assertIn("MSG-OFF-03", str(http_ctx.exception))

            # 3d. Non-allowlisted host rejected with MSG-OFF-03
            with self.assertRaises(CompanyApiConfigError) as host_ctx:
                validate_company_api_url("https://unapproved.example.com:443/v1/chat", guard=guard, config_service=svc)
            self.assertIn("MSG-OFF-03", str(host_ctx.exception))


class TestC3Group4PreSendAclAndAudit(unittest.TestCase):
    """Requirement 4: Pre-send ACL denial (0 requests sent) + authorized test-mode audit row with zero secrets."""

    def test_unauthorized_principal_denied_before_request_built(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(tmp_path, _EXPECTED_HOST)
            ephemeral_ctx = ssl.create_default_context(cafile=str(ca_pem))
            guard = _make_guard(tmp_path, svc)
            audit_store = AuditStore(tmp_path / "audit.sqlite")
            req_counter = [0]

            with _loopback_https_server(srv_pem, key_pem, request_counter=req_counter) as port:
                guard.allow_loopback_port(port)
                guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
                guard.socket_guard.allowlist.add(("127.0.0.1", port))

                denied_principal = PrincipalContext(
                    principal_id="user-unauth-01",
                    roles=("viewer",),
                    status="active",
                )
                with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                    with patch.object(httpx, "Request", side_effect=AssertionError("Request must not be built")):
                        with self.assertRaises(CompanyApiAccessDeniedError):
                            send_company_api_request(
                                cfg=cfg,
                                guard=guard,
                                audit_store=audit_store,
                                principal=denied_principal,
                                allowed_roles={"company_api_user", "admin"},
                                url=f"https://{_EXPECTED_HOST}:{port}/v1/chat",
                                model_id="corp-llm-70b",
                                context_text=_RAW_CUSTOMER_TEXT,
                                vault_get_secret=lambda _k: _FAKE_TEST_API_KEY,
                                ssl_context=ephemeral_ctx,
                                config_service=svc,
                            )
            self.assertEqual(req_counter[0], 0)

    def test_authorized_test_mode_call_writes_redacted_audit_row(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        log_lines: list[str] = []
        logger = configure_audit_logger(sink=log_lines.append, log_sensitive_text=False)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(tmp_path, _EXPECTED_HOST)
            ephemeral_ctx = ssl.create_default_context(cafile=str(ca_pem))
            guard = _make_guard(tmp_path, svc)
            audit_db = tmp_path / "audit.sqlite"
            audit_store = AuditStore(audit_db)
            req_counter = [0]

            with _loopback_https_server(srv_pem, key_pem, request_counter=req_counter) as port:
                guard.allow_loopback_port(port)
                guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
                guard.socket_guard.allowlist.add(("127.0.0.1", port))

                auth_principal = PrincipalContext(
                    principal_id="analyst-01",
                    roles=("company_api_user",),
                    status="active",
                )
                # Test-only override: production company_api_enabled remains False in config
                with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                    result = send_company_api_request(
                        cfg=cfg,
                        guard=guard,
                        audit_store=audit_store,
                        principal=auth_principal,
                        allowed_roles={"company_api_user", "admin"},
                        url=f"https://{_EXPECTED_HOST}:{port}/v1/chat",
                        model_id="corp-llm-70b",
                        context_text=_RAW_CUSTOMER_TEXT,
                        vault_get_secret=lambda _k: _FAKE_TEST_API_KEY,
                        ssl_context=ephemeral_ctx,
                        config_service=svc,
                        logger=logger,
                    )

            self.assertEqual(req_counter[0], 1)
            self.assertEqual(result["status_code"], 200)

            with closing(sqlite3.connect(audit_db)) as conn:
                rows = conn.execute(
                    "SELECT event_type, rule_id, remote_ip, remote_port, details_json FROM audit_events ORDER BY id"
                ).fetchall()
            # G9 round 3 row 8: exactly two rows - the call before sending, and the release record written only for an answer
            # that is really released (status "ok"; no such row exists for a stopped or halted call, see test_g9_release_boundary).
            self.assertEqual([r[0] for r in rows], ["company_api_call", "company_api_call_released"])
            self.assertEqual([r[1] for r in rows], ["OWN-14", "OWN-14"])
            sent, released = json.loads(rows[0][4]), json.loads(rows[1][4])
            self.assertNotIn("status", sent)
            self.assertEqual(released.pop("status"), "ok")
            self.assertEqual(sent, released)  # same fields, same correlation id: nothing raw is added by the release row
            self.assertEqual(
                set(sent), {"destination_host", "model_id", "principal", "context_sha256", "context_bytes", "correlation_id"}
            )
            details = sent
            self.assertEqual(details["destination_host"], _EXPECTED_HOST)
            self.assertEqual(details["model_id"], "corp-llm-70b")
            self.assertEqual(details["principal"], "analyst-01")
            self.assertEqual(
                details["context_sha256"],
                hashlib.sha256(_RAW_CUSTOMER_TEXT.encode("utf-8")).hexdigest(),
            )
            self.assertEqual(details["context_bytes"], len(_RAW_CUSTOMER_TEXT.encode("utf-8")))

            serialized_all = json.dumps(rows) + "\n".join(log_lines)
            self.assertNotIn(_FAKE_TEST_API_KEY, serialized_all)
            self.assertNotIn("Jane Doe", serialized_all)
            self.assertNotIn("555-0199", serialized_all)

    def test_injected_ssl_context_requires_cert_required_and_check_hostname(self) -> None:
        """F9: Injected ssl_context must enforce CERT_REQUIRED and check_hostname=True."""
        svc = ConfigService()
        cfg = svc.load()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guard = _make_guard(tmp_path, svc)
            guard.allow_loopback_port(8443)
            guard.pinned_hosts[(_EXPECTED_HOST, 8443)] = "127.0.0.1"
            guard.socket_guard.allowlist.add(("127.0.0.1", 8443))
            audit_store = AuditStore(tmp_path / "audit.sqlite")
            auth_principal = PrincipalContext(
                principal_id="analyst-01",
                roles=("company_api_user",),
                status="active",
            )

            no_verify_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            no_verify_ctx.check_hostname = False
            no_verify_ctx.verify_mode = ssl.CERT_NONE

            no_host_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            no_host_ctx.check_hostname = False
            no_host_ctx.verify_mode = ssl.CERT_REQUIRED

            with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                for bad_ctx in (no_verify_ctx, no_host_ctx):
                    with self.assertRaises(CompanyApiConfigError):
                        send_company_api_request(
                            cfg=cfg,
                            guard=guard,
                            audit_store=audit_store,
                            principal=auth_principal,
                            allowed_roles={"company_api_user"},
                            url=f"https://{_EXPECTED_HOST}:8443/v1/chat",
                            model_id="corp-llm-70b",
                            context_text="hello",
                            vault_get_secret=lambda _k: _FAKE_TEST_API_KEY,
                            ssl_context=bad_ctx,
                            config_service=svc,
                        )

    def test_a02_n6_halted_guard_refuses_company_api_and_tds_tls(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError
        from autorag.engine.tds_tls import connect_tds_tls

        svc = ConfigService()
        cfg = svc.load()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ca_pem, _srv_pem, _key_pem = _generate_ephemeral_ca_and_server_cert(tmp_path, _EXPECTED_HOST)
            ephemeral_ctx = ssl.create_default_context(cafile=str(ca_pem))
            guard = _make_guard(tmp_path, svc)
            guard.state = "EGRESS_HALTED"
            audit_store = AuditStore(tmp_path / "audit.sqlite")
            auth_principal = PrincipalContext(
                principal_id="analyst-01",
                roles=("company_api_user",),
                status="active",
            )
            with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                with self.assertRaises(EgressBlockedError):
                    send_company_api_request(
                        cfg=cfg,
                        guard=guard,
                        audit_store=audit_store,
                        principal=auth_principal,
                        allowed_roles={"company_api_user"},
                        url=f"https://{_EXPECTED_HOST}:8443/v1/chat",
                        model_id="corp-llm-70b",
                        context_text="hello",
                        vault_get_secret=lambda _k: _FAKE_TEST_API_KEY,
                        ssl_context=ephemeral_ctx,
                        config_service=svc,
                    )
            with self.assertRaises(EgressBlockedError):
                connect_tds_tls(
                    forwarder_host="127.0.0.1",
                    forwarder_port=1433,
                    server_hostname="sql-ro.corp.local",
                    database="master",
                    user="ro",
                    password="pw",
                    cafile=ca_pem,
                    validate_host=True,
                    egress_guard=guard,
                )

    def test_r08_halt_during_company_api_and_tds_tls_discards_response(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError, LoopbackForwarder
        from autorag.engine.tds_tls import connect_tds_tls

        svc = ConfigService()
        cfg = svc.load()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ca_pem, srv_pem, key_pem = _generate_ephemeral_ca_and_server_cert(tmp_path, _EXPECTED_HOST)
            ephemeral_ctx = ssl.create_default_context(cafile=str(ca_pem))
            guard = _make_guard(tmp_path, svc)
            audit_store = AuditStore(tmp_path / "audit.sqlite")
            auth_principal = PrincipalContext(
                principal_id="analyst-01",
                roles=("company_api_user",),
                status="active",
            )

            # 1. Halt triggered during in-flight company API HTTPS call discards response
            with _loopback_https_server(srv_pem, key_pem) as port:
                guard.allow_loopback_port(port)
                guard.pinned_hosts[(_EXPECTED_HOST, port)] = "127.0.0.1"
                guard.socket_guard.allowlist.add(("127.0.0.1", port))

                orig_post = httpx.Client.post

                def _halt_during_post(client_self: httpx.Client, *args: Any, **kwargs: Any) -> httpx.Response:
                    resp = orig_post(client_self, *args, **kwargs)
                    guard.halt(reason="r08_company_api_inflight_test")
                    return resp

                with patch.object(company_api_tls, "ensure_company_api_allowed", return_value=None):
                    with patch.object(httpx.Client, "post", _halt_during_post):
                        with self.assertRaises(EgressBlockedError):
                            send_company_api_request(
                                cfg=cfg,
                                guard=guard,
                                audit_store=audit_store,
                                principal=auth_principal,
                                allowed_roles={"company_api_user"},
                                url=f"https://{_EXPECTED_HOST}:{port}/v1/chat",
                                model_id="corp-llm-70b",
                                context_text="hello",
                                vault_get_secret=lambda _k: _FAKE_TEST_API_KEY,
                                ssl_context=ephemeral_ctx,
                                config_service=svc,
                            )
                self.assertTrue(audit_store.verify_chain())
                conn = sqlite3.connect(audit_store.db_path)
                try:
                    rows = conn.execute(
                        "SELECT event_type, details_json FROM audit_events ORDER BY id ASC"
                    ).fetchall()
                finally:
                    conn.close()
                kinds = [r[0] for r in rows]
                self.assertIn("company_api_call", kinds)
                self.assertIn("result_discarded_on_halt", kinds)
                call_details = json.loads(next(r[1] for r in rows if r[0] == "company_api_call"))
                comp_details = json.loads(next(r[1] for r in rows if r[0] == "result_discarded_on_halt"))
                self.assertTrue(call_details.get("correlation_id"))
                self.assertEqual(comp_details.get("correlation_id"), call_details.get("correlation_id"))
                self.assertEqual(comp_details.get("reason"), "EGRESS_HALTED")

            # 2. Halt triggered during in-flight pytds TLS handshake discards connection
            guard2 = _make_guard(tmp_path, svc)
            with LoopbackTdsTlsServer(cert_pem=srv_pem, key_pem=key_pem, prelogin_enc_flag=0x01) as srv:
                with LoopbackForwarder("127.0.0.1", srv.port) as fwd:
                    guard2.allow_loopback_port(fwd.listen_port)
                    guard2.allow_loopback_port(srv.port)
                    import pytds

                    orig_connect = pytds.connect

                    def _halt_during_tds(*args: Any, **kwargs: Any) -> Any:
                        conn = orig_connect(*args, **kwargs)
                        guard2.halt(reason="r08_tds_tls_inflight_test")
                        return conn

                    with patch("autorag.engine.tds_tls.pytds.connect", side_effect=_halt_during_tds):
                        with self.assertRaises(EgressBlockedError):
                            connect_tds_tls(
                                forwarder_host="127.0.0.1",
                                forwarder_port=fwd.listen_port,
                                server_hostname=_EXPECTED_HOST,
                                cafile=ca_pem,
                                validate_host=True,
                                user="ro_user",
                                password="pw",
                                egress_guard=guard2,
                            )


if __name__ == "__main__":
    unittest.main()
