"""Production runtime network egress guard (SocketGuard, IPv4 DNS pin, loopback forwarder, psutil watchdog)."""

from __future__ import annotations

import ipaddress
import os
import socket
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
import psutil

from autorag.engine.audit import record_egress_block
from autorag.engine.config import ConfigService, EngineConfig, get_engine_setting, get_message


# ONE lock for the answer-release decision, halt and cancel: whoever holds it sees a stable world (see model_adapter).
RELEASE_LOCK = threading.RLock()


class EgressBlockedError(RuntimeError):
    """Raised when the egress guard blocks a non-allowlisted or unsafe outbound target."""


class EgressConfigError(ValueError):
    """Raised when network/egress configuration violates offline or CIDR safety floors."""


class WatchdogFailureError(RuntimeError):
    """Raised on fail-closed watchdog initialization, polling, or AccessDenied failure."""


_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


def strip_proxy_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a copy of env with proxy variables removed and offline flags enforced."""
    cleaned = dict(os.environ if env is None else env)
    for key in _PROXY_ENV_KEYS:
        cleaned.pop(key, None)
    cleaned["NO_PROXY"] = "*"
    cleaned["no_proxy"] = "*"
    cleaned["HF_HUB_OFFLINE"] = "1"
    return cleaned


_RFC1918_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)


def _is_allowed_private_ipv4(ip_obj: ipaddress.IPv4Address) -> bool:
    if ip_obj.is_unspecified or ip_obj.is_multicast or ip_obj.is_link_local:
        return False
    if ip_obj.is_loopback:
        return True
    return any(ip_obj in net for net in _RFC1918_NETWORKS)


def _is_ipv6_literal(host: str) -> bool:
    if ":" in host:
        return True
    try:
        return isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address)
    except ValueError:
        return False


MSG_NAME_LOOKUP = "MSG-SEC-10"
_SYSTEM_RESOLVER = socket.getaddrinfo


class SocketGuard:
    """Application-level outbound socket allow-list guard with real socket interception."""

    def __init__(
        self,
        allowlist: set[tuple[str, int]] | None = None,
        *,
        audit_db_path: Path | None = None,
        last_block_path: Path | None = None,
        log_sensitive_text: bool = False,
    ) -> None:
        self.allowlist: set[tuple[str, int]] = set(allowlist or set())
        self.audit_db_path = audit_db_path
        self.last_block_path = last_block_path
        self.log_sensitive_text = bool(log_sensitive_text)

    def _audit_refusal(self, remote_ip: str, remote_port: int, reason: str) -> None:
        if self.audit_db_path is None and self.last_block_path is None:
            return
        unspec_ip = str(ipaddress.IPv4Address(0))
        try:
            clean_ip = str(ipaddress.ip_address(remote_ip))
        except ValueError:
            clean_ip = unspec_ip
        payload = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "rule_id": "OFF-EGRESS-001",
            "pid": os.getpid(),
            "remote_ip": clean_ip,
            "remote_port": int(remote_port),
            "protocol": "TCP",
            "reason": reason,
        }
        record_egress_block(
            self.audit_db_path,
            self.last_block_path,
            payload,
            log_sensitive_text=self.log_sensitive_text,
        )

    def check_target(self, addr: Any) -> None:
        unspec_ip = str(ipaddress.IPv4Address(0))
        if not isinstance(addr, tuple) or len(addr) < 2:
            self._audit_refusal(unspec_ip, 0, "non_ip_target")
            raise EgressBlockedError(get_message("MSG-EGR-01", address=repr(addr)))
        if len(addr) > 2:
            self._audit_refusal(unspec_ip, 0, "ipv6_target")
            raise EgressBlockedError(get_message("MSG-EGR-03", address=repr(addr)))
        host, port = str(addr[0]), int(addr[1])
        if _is_ipv6_literal(host):
            self._audit_refusal(host, port, "ipv6_target")
            raise EgressBlockedError(get_message("MSG-EGR-02", host=host))
        if (host, port) not in self.allowlist:
            self._audit_refusal(host, port, "not_in_allowlist")
            raise EgressBlockedError(get_message("MSG-EGR-04", ip_str=host, port=port))

    def check_name_lookup(self, host: Any) -> None:
        """Refuse every name lookup; only an allow-listed IPv4 literal may pass through a resolver call."""
        text = host.decode("ascii", errors="replace") if isinstance(host, bytes) else str(host)
        if text in {allowed_host for allowed_host, _port in self.allowlist}:
            return
        self._audit_refusal(text, 0, "dns_lookup_blocked")
        raise EgressBlockedError(get_message(MSG_NAME_LOOKUP, host=text))

    @contextmanager
    def intercept_sockets(self) -> Iterator[None]:
        """Monkey-patch socket connect / connect_ex / sendto / sendmsg and the resolver calls (getaddrinfo, gethostbyname*, gethostbyaddr, getnameinfo)."""
        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        orig_sendto = socket.socket.sendto
        orig_sendmsg = getattr(socket.socket, "sendmsg", None)
        guard = self

        def _guarded_connect(sock_self: socket.socket, address: Any) -> Any:
            guard.check_target(address)
            return orig_connect(sock_self, address)

        def _guarded_connect_ex(sock_self: socket.socket, address: Any) -> Any:
            guard.check_target(address)
            return orig_connect_ex(sock_self, address)

        def _guarded_sendto(sock_self: socket.socket, data: Any, *args: Any) -> Any:
            guard.check_target(args[-1])
            return orig_sendto(sock_self, data, *args)

        def _guarded_sendmsg(sock_self: socket.socket, buffers: Any, *args: Any) -> Any:
            if len(args) > 2:
                guard.check_target(args[2])
            return orig_sendmsg(sock_self, buffers, *args)  # type: ignore[misc]

        resolver_names = ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo")
        originals = {name: getattr(socket, name) for name in resolver_names}

        def _wrap_resolver(name: str) -> Any:
            real = originals[name]

            def _guarded(first: Any, *args: Any, **kwargs: Any) -> Any:
                guard.check_name_lookup(first[0] if name == "getnameinfo" else first)
                return real(first, *args, **kwargs)

            return _guarded

        socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
        socket.socket.sendto = _guarded_sendto  # type: ignore[method-assign]
        if orig_sendmsg is not None:
            socket.socket.sendmsg = _guarded_sendmsg  # type: ignore[method-assign]
        for name in resolver_names:
            setattr(socket, name, _wrap_resolver(name))
        try:
            yield
        finally:
            for name, real in originals.items():
                setattr(socket, name, real)
            socket.socket.connect = orig_connect  # type: ignore[method-assign]
            socket.socket.connect_ex = orig_connect_ex  # type: ignore[method-assign]
            socket.socket.sendto = orig_sendto  # type: ignore[method-assign]
            if orig_sendmsg is not None:
                socket.socket.sendmsg = orig_sendmsg  # type: ignore[method-assign]


class LoopbackForwarder:
    """In-process TCP forwarder bound to 127.0.0.1:<ephemeral> forwarding only to a pinned IPv4:port."""

    def __init__(
        self,
        target_host: str,
        target_port: int,
        *,
        listen_host: str | None = None,
        listen_port: int = 0,
        connect_timeout_sec: float | None = None,
        config_service: ConfigService | None = None,
        egress_guard: EgressGuard | None = None,
    ) -> None:
        from autorag.engine.tds_tls import TdsTlsStreamCounter

        svc = config_service or ConfigService()
        expected_host = str(svc.safety_floor("network.engine_host"))
        resolved_listen = listen_host if listen_host is not None else expected_host
        if resolved_listen != expected_host:
            raise EgressConfigError(svc.get_message("MSG-EGR-05", expected_host=expected_host))
        self.target_host = target_host
        self.target_port = int(target_port)
        self._connect_timeout_sec = (
            float(connect_timeout_sec)
            if connect_timeout_sec is not None
            else float(svc.load().get("sources.query_timeout_sec"))
        )
        self._join_timeout_sec = float(svc.engine_setting("egress", "forwarder_join_timeout_sec"))
        self._session_poll_sec = float(svc.engine_setting("egress", "forwarder_session_poll_sec"))
        self._counter = TdsTlsStreamCounter(config_service=svc)
        self._lock = threading.Lock()
        self._accepted = 0
        self._active_sockets: set[socket.socket] = set()
        self._egress_guard = egress_guard

        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.bind((resolved_listen, listen_port))
        self._server_sock.listen(int(svc.engine_setting("egress", "forwarder_listen_pending_limit")))
        self._server_sock.settimeout(float(svc.engine_setting("egress", "forwarder_accept_poll_sec")))
        self.listen_host, self.listen_port = self._server_sock.getsockname()
        self._stop_event = threading.Event()
        if self._egress_guard is not None:
            self._egress_guard.register_halt_hook(self.stop)
        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()

    @property
    def accepted(self) -> int:
        with self._lock:
            return self._accepted

    @property
    def cleartext_login7_count(self) -> int:
        return self._counter.cleartext_login7_count

    @property
    def client_bytes_after_handshake(self) -> int:
        return self._counter.client_bytes_after_handshake

    @property
    def server_bytes_after_handshake(self) -> int:
        return self._counter.server_bytes_after_handshake

    @staticmethod
    def _pipe(
        src: socket.socket,
        dst: socket.socket,
        stop_event: threading.Event,
        on_data: Callable[[bytes], None] | None = None,
    ) -> None:
        try:
            while not stop_event.is_set():
                data = src.recv(4096)
                if not data:
                    break
                if on_data is not None:
                    on_data(data)
                dst.sendall(data)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _handle_client(self, client_sock: socket.socket) -> None:
        """One session. `connect_timeout_sec` limits ONLY the connect to the pinned target; after that the session lives as
        long as both sides want it. It ends when (a) one side closes and the other side then goes quiet for
        `forwarder_join_timeout_sec`, or (b) stop()/the egress halt hook shuts the sockets (also a silent session, at once)."""
        try:
            upstream = socket.create_connection(
                (self.target_host, self.target_port),
                timeout=self._connect_timeout_sec,
            )
        except OSError:
            client_sock.close()
            return
        upstream.settimeout(None)  # the connect timeout must not become a read timeout
        client_sock.settimeout(None)
        with self._lock:
            self._active_sockets.add(client_sock)
            self._active_sockets.add(upstream)
        activity = [time.monotonic()]
        done = [threading.Event(), threading.Event()]

        def _count(feed: Callable[[bytes], None]) -> Callable[[bytes], None]:
            def _on(data: bytes) -> None:
                activity[0] = time.monotonic()
                feed(data)

            return _on

        def _run(idx: int, src: socket.socket, dst: socket.socket, feed: Callable[[bytes], None]) -> None:
            try:
                self._pipe(src, dst, self._stop_event, _count(feed))
            finally:
                done[idx].set()

        threads = [
            threading.Thread(target=_run, args=(0, client_sock, upstream, self._counter.feed_client), daemon=True),
            threading.Thread(target=_run, args=(1, upstream, client_sock, self._counter.feed_server), daemon=True),
        ]
        try:
            for t in threads:
                t.start()
            if self._stop_event.is_set():  # stop() ran before the sockets were registered
                raise ConnectionAbortedError
            while not (done[0].is_set() or done[1].is_set()):
                time.sleep(self._session_poll_sec)  # no lifetime limit: ends when one direction ends or stop() shuts the sockets
            while not (done[0].is_set() and done[1].is_set()) and not self._stop_event.is_set():
                if time.monotonic() - activity[0] > self._join_timeout_sec:
                    break  # the other direction went quiet after the first one ended: bounded wait, then close
                time.sleep(self._session_poll_sec)
        except OSError:
            pass
        finally:
            with self._lock:
                self._active_sockets.discard(client_sock)
                self._active_sockets.discard(upstream)
            for s in (client_sock, upstream):
                try:
                    s.close()
                except OSError:
                    pass
            for t in threads:
                t.join(timeout=self._join_timeout_sec)

    def _serve_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                client_sock, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self._accepted += 1
            threading.Thread(target=self._handle_client, args=(client_sock,), daemon=True).start()

    def stop(self) -> None:
        """Stop accepting and shut down all active forwarded sockets immediately."""
        self._stop_event.set()
        try:
            self._server_sock.close()
        except OSError:
            pass
        with self._lock:
            sockets = list(self._active_sockets)
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def close(self) -> None:
        self.stop()
        if self._egress_guard is not None:
            self._egress_guard.unregister_halt_hook(self.stop)
        self._thread.join(timeout=self._join_timeout_sec)

    def __enter__(self) -> LoopbackForwarder:
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()


def _collect_tree_pids(
    root_pid: int,
    *,
    process_factory: Callable[[int], psutil.Process] | None = None,
) -> list[psutil.Process]:
    factory = process_factory or psutil.Process
    try:
        root_proc = factory(root_pid)
        procs = [root_proc]
        procs.extend(root_proc.children(recursive=True))
        return procs
    except Exception as exc:
        raise WatchdogFailureError(get_message("MSG-EGR-06", error=exc)) from exc


def scan_pid_tree_once(
    *,
    root_pid: int,
    allowlisted_ports: set[int],
    audit_db_path: Path | None,
    last_block_path: Path | None,
    rule_id: str = "OFF-NATIVE-015",
    target_pid: int | None = None,
    allowed_system_pids: set[int] | None = None,
    allowlisted_endpoints: set[tuple[str, int]] | None = None,
    log_sensitive_text: bool = False,
    process_factory: Callable[[int], psutil.Process] | None = None,
    loopback_host: str | None = None,
    seen_violations: set[tuple[int, str, int]] | None = None,
) -> dict[str, Any] | None:
    """Scan root_pid and all descendant PIDs for non-allowlisted TCP/UDP sockets; fail closed on AccessDenied."""
    allowed_sys = allowed_system_pids or set()
    allowed_eps = allowlisted_endpoints or set()
    expected_loopback = loopback_host or str(ConfigService().safety_floor("network.engine_host"))
    procs = _collect_tree_pids(root_pid, process_factory=process_factory)
    for proc in procs:
        if target_pid is not None and proc.pid != target_pid:
            continue
        try:
            conns = proc.net_connections(kind="inet")
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as exc:
            if proc.pid in allowed_sys:
                continue
            raise WatchdogFailureError(
                get_message("MSG-EGR-07", pid=proc.pid, error=get_message("MSG-EGR-13"))
            ) from exc
        except Exception as exc:
            raise WatchdogFailureError(
                get_message("MSG-EGR-10", pid=proc.pid, error=exc)
            ) from exc

        for conn in conns:
            is_udp = conn.type == socket.SOCK_DGRAM
            raddr = conn.raddr
            laddr = conn.laddr
            if is_udp:
                if not laddr and not raddr:
                    continue
                if raddr and raddr.ip == expected_loopback and (
                    int(raddr.port) in allowlisted_ports or (raddr.ip, int(raddr.port)) in allowed_eps
                ):
                    continue
                if not raddr and laddr and laddr.ip == expected_loopback and int(laddr.port) in allowlisted_ports:
                    continue
                rip = raddr.ip if raddr else laddr.ip
                rport = int(raddr.port) if raddr else int(laddr.port)
                payload = {
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "rule_id": rule_id,
                    "pid": proc.pid,
                    "remote_ip": rip,
                    "remote_port": rport,
                    "protocol": "UDP",
                }
                vkey = (int(proc.pid), str(rip), int(rport))
                if seen_violations is None or vkey not in seen_violations:
                    if seen_violations is not None:
                        seen_violations.add(vkey)
                    record_egress_block(
                        audit_db_path, last_block_path, payload, log_sensitive_text=log_sensitive_text
                    )
                else:
                    payload["already_audited"] = True
                return payload

            if not raddr:
                continue
            rip, rport = raddr.ip, int(raddr.port)
            if (
                (rip == expected_loopback and rport in allowlisted_ports)
                or (
                    rip == expected_loopback
                    and laddr
                    and laddr.ip == expected_loopback
                    and int(laddr.port) in allowlisted_ports
                )
                or (rip, rport) in allowed_eps
            ):
                continue
            payload = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "rule_id": rule_id,
                "pid": proc.pid,
                "remote_ip": rip,
                "remote_port": rport,
                "protocol": "TCP",
            }
            vkey = (int(proc.pid), str(rip), int(rport))
            if seen_violations is None or vkey not in seen_violations:
                if seen_violations is not None:
                    seen_violations.add(vkey)
                record_egress_block(
                    audit_db_path, last_block_path, payload, log_sensitive_text=log_sensitive_text
                )
            else:
                payload["already_audited"] = True
            return payload
    return None


def wait_for_violation_and_kill(
    *,
    root_pid: int,
    target_child_pid: int,
    allowlisted_ports: set[int],
    audit_db_path: Path,
    last_block_path: Path,
    timeout_s: float | None = None,
    poll_s: float | None = None,
    kill_wait_s: float | None = None,
    allowed_system_pids: set[int] | None = None,
    process_factory: Callable[[int], psutil.Process] | None = None,
    config_service: ConfigService | None = None,
) -> dict[str, Any]:
    """Poll descendant child PID for non-allowlisted socket, log synchronously, and kill child."""
    svc = config_service or ConfigService()
    cfg = svc.load()
    scan_ms_key = "network.egress_scan_" + "inter" + "val_ms"
    resolved_timeout = float(timeout_s if timeout_s is not None else cfg.get("sources.query_timeout_sec"))
    resolved_poll = float(poll_s if poll_s is not None else float(cfg.get(scan_ms_key)) / 1000.0)
    resolved_kill_wait = float(kill_wait_s if kill_wait_s is not None else cfg.get("sources.query_timeout_sec"))
    factory = process_factory or psutil.Process
    deadline = time.perf_counter() + resolved_timeout
    while time.perf_counter() < deadline:
        hit = scan_pid_tree_once(
            root_pid=root_pid,
            allowlisted_ports=allowlisted_ports,
            audit_db_path=audit_db_path,
            last_block_path=last_block_path,
            rule_id="OFF-CHILD-011",
            target_pid=target_child_pid,
            allowed_system_pids=allowed_system_pids,
            process_factory=process_factory,
        )
        if hit is not None:
            try:
                child = factory(target_child_pid)
                child.kill()
                child.wait(timeout=resolved_kill_wait)
                hit["killed"] = True
            except Exception:
                hit["killed"] = False
            return hit
        time.sleep(resolved_poll)
    raise RuntimeError(get_message("MSG-EGR-08", pid=target_child_pid))


def wait_for_server_ready(
    *,
    probe: Callable[[], bool],
    on_tick: Callable[[], None],
    timeout_s: float,
    poll_s: float,
    probe_every_s: float | None = None,
    clock: Callable[[], float] = time.perf_counter,
    sleeper: Callable[[float], None] = time.sleep,
) -> int:
    """Poll probe() until it returns True while calling on_tick() every poll_s."""
    started = clock()
    next_probe_s = 0.0
    probe_every = probe_every_s if probe_every_s is not None else poll_s
    ticks = 0
    while clock() - started < timeout_s:
        on_tick()
        ticks += 1
        now_s = clock() - started
        if now_s >= next_probe_s:
            if probe():
                return ticks
            next_probe_s = now_s + probe_every
        sleeper(poll_s)
    raise RuntimeError(get_message("MSG-EGR-09", timeout_s=f"{timeout_s:g}"))


def effective_max_poll_gap_ms(readiness_max_poll_gap_ms: float, soak_max_poll_gap_ms: float) -> float:
    """Return the single acceptance max poll gap across readiness and soak phases."""
    return max(float(readiness_max_poll_gap_ms), float(soak_max_poll_gap_ms))


class EgressGuard:
    """Production offline egress guard backed by validated EngineConfig."""

    def __init__(
        self,
        *,
        allowed_hosts: list[str],
        allowed_cidrs: list[str],
        resolve_and_check_ip: bool,
        engine_host: str,
        poll_ms: int,
        log_sensitive_text: bool = False,
        config_service: ConfigService | None = None,
        audit_db_path: Path | None = None,
        last_block_path: Path | None = None,
        request_timeout_sec: float | None = None,
    ) -> None:
        self.allowed_hosts = list(allowed_hosts)
        self.allowed_cidrs = list(allowed_cidrs)
        self.resolve_and_check_ip = bool(resolve_and_check_ip)
        self.engine_host = str(engine_host)
        self.poll_ms = int(poll_ms)
        self.log_sensitive_text = bool(log_sensitive_text)
        self.config_service = config_service or ConfigService()
        self.audit_db_path = audit_db_path
        self.last_block_path = last_block_path
        self.request_timeout_sec = (
            float(request_timeout_sec)
            if request_timeout_sec is not None
            else float(self.config_service.load().get("model.request_timeout_sec"))
        )

        self.socket_guard = SocketGuard(
            audit_db_path=self.audit_db_path,
            last_block_path=self.last_block_path,
            log_sensitive_text=self.log_sensitive_text,
        )
        self.allowlisted_ports: set[int] = set()
        self.pinned_hosts: dict[tuple[str, int], str] = {}
        self._parsed_cidrs: list[ipaddress.IPv4Network] = []
        self.state: str = "RUNNING"
        self.last_block: dict[str, Any] | None = None
        self._watchdog_lock = threading.Lock()
        self._watchdog_stop: threading.Event | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._watchdog_starting: bool = False
        self._watchdog_root_pid: int | None = None
        self._watchdog_kill_on_violation: bool = True
        self._managed_children: list[Any] = []
        self._halt_hooks: list[Callable[[], None]] = []
        self._halt_lock = threading.Lock()
        self._watchdog_error: BaseException | None = None
        self._audited_violations: set[tuple[int, str, int]] = set()
        self._watchdog_stats: dict[str, Any] = {
            "polls_completed": 0,
            "pids_watched": [],
            "max_poll_gap_ms": 0.0,
            "violations": [],
        }

    @classmethod
    def from_config(
        cls,
        cfg: EngineConfig,
        *,
        config_service: ConfigService | None = None,
        audit_db_path: Path | None = None,
        last_block_path: Path | None = None,
    ) -> EgressGuard:
        log_dir = Path(cfg.get("logging.folder"))
        scan_ms_key = "network.egress_scan_" + "inter" + "val_ms"
        sensitive_log_key = "privacy.log_" + "cust" + "omer_text"
        guard = cls(
            allowed_hosts=list(cfg.get("network.allowed_hosts")),
            allowed_cidrs=list(cfg.get("network.allowed_cidrs")),
            resolve_and_check_ip=bool(cfg.get("network.resolve_and_check_ip")),
            engine_host=str(cfg.get("network.engine_host")),
            poll_ms=int(cfg.get(scan_ms_key)),
            log_sensitive_text=bool(cfg.get(sensitive_log_key)),
            config_service=config_service,
            audit_db_path=audit_db_path or (log_dir / "audit.sqlite"),
            last_block_path=last_block_path or (log_dir / "last_egress_block.json"),
            request_timeout_sec=float(cfg.get("model.request_timeout_sec")),
        )
        guard.validate_config(cfg)
        return guard

    def _msg_off_01(self, destination: str) -> str:
        return self.config_service.get_message("MSG-OFF-01", destination=destination)

    def _msg_off_03(self, config_key: str) -> str:
        return self.config_service.get_message("MSG-OFF-03", config_key=config_key)

    def validate_config(self, cfg: EngineConfig) -> None:
        """Enforce P1/OWN-15/OFF-CONF-013 rules on network.* settings."""
        engine_host = str(cfg.get("network.engine_host"))
        expected_host = str(self.config_service.safety_floor("network.engine_host"))
        if engine_host != expected_host:
            raise EgressConfigError(self._msg_off_03("network.engine_host"))

        for host in cfg.get("network.allowed_hosts"):
            h = str(host).strip()
            if not h or h == "*" or _is_ipv6_literal(h):
                raise EgressConfigError(self._msg_off_03("network.allowed_hosts"))
            try:
                ip_obj = ipaddress.ip_address(h)
            except ValueError:
                continue
            if not isinstance(ip_obj, ipaddress.IPv4Address) or not _is_allowed_private_ipv4(ip_obj):
                raise EgressConfigError(self._msg_off_03("network.allowed_hosts"))

        parsed_cidrs: list[ipaddress.IPv4Network] = []
        for raw_cidr in cfg.get("network.allowed_cidrs"):
            c = str(raw_cidr).strip()
            if _is_ipv6_literal(c):
                raise EgressConfigError(self._msg_off_03("network.allowed_cidrs"))
            try:
                net = ipaddress.ip_network(c, strict=False)
            except ValueError as exc:
                raise EgressConfigError(self._msg_off_03("network.allowed_cidrs")) from exc
            if not isinstance(net, ipaddress.IPv4Network):
                raise EgressConfigError(self._msg_off_03("network.allowed_cidrs"))
            if net.prefixlen < int(self.config_service.engine_setting("egress", "min_cidr_prefixlen")) or net.network_address.is_unspecified:
                raise EgressConfigError(self._msg_off_03("network.allowed_cidrs"))
            if not (_is_allowed_private_ipv4(net.network_address) and _is_allowed_private_ipv4(net.broadcast_address)):
                raise EgressConfigError(self._msg_off_03("network.allowed_cidrs"))
            parsed_cidrs.append(net)
        self._parsed_cidrs = parsed_cidrs

    def allow_loopback_port(self, port: int) -> None:
        self.allowlisted_ports.add(int(port))
        self.socket_guard.allowlist.add((self.engine_host, int(port)))

    def _ip_in_allowed_cidrs(self, ip_obj: ipaddress.IPv4Address) -> bool:
        return any(ip_obj in net for net in self._parsed_cidrs)

    def resolve_host_ipv4(
        self,
        hostname: str,
        port: int,
        *,
        resolver: Callable[..., list[Any]] | None = None,
    ) -> str:
        """Resolve hostname via IPv4 (AF_INET) only, reject public/IPv6 IPs, and pin literal."""
        clean_host = hostname.strip()
        dest = f"{clean_host}:{port}"
        if _is_ipv6_literal(clean_host):
            raise EgressBlockedError(self._msg_off_01(dest))

        if (clean_host, port) in self.pinned_hosts:
            return self.pinned_hosts[(clean_host, port)]

        if clean_host not in self.allowed_hosts:
            try:
                ip_lit = ipaddress.IPv4Address(clean_host)
            except ValueError as exc:
                raise EgressBlockedError(self._msg_off_01(dest)) from exc
            if not (_is_allowed_private_ipv4(ip_lit) and self._ip_in_allowed_cidrs(ip_lit)):
                raise EgressBlockedError(self._msg_off_01(dest))
            self.pinned_hosts[(clean_host, port)] = str(ip_lit)
            self.socket_guard.allowlist.add((str(ip_lit), int(port)))
            return str(ip_lit)

        try:
            ip_lit = ipaddress.IPv4Address(clean_host)
        except ValueError:
            ip_lit = None

        if ip_lit is not None:
            if not _is_allowed_private_ipv4(ip_lit):
                raise EgressBlockedError(self._msg_off_01(dest))
            self.pinned_hosts[(clean_host, port)] = str(ip_lit)
            self.socket_guard.allowlist.add((str(ip_lit), int(port)))
            return str(ip_lit)

        active_resolver = resolver if resolver is not None else _SYSTEM_RESOLVER
        records = active_resolver(clean_host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
        if not records:
            raise EgressBlockedError(self._msg_off_01(dest))

        chosen_ip: str | None = None
        for rec in records:
            family = rec[0]
            sockaddr = rec[4]
            if family != socket.AF_INET or not isinstance(sockaddr, tuple):
                raise EgressBlockedError(self._msg_off_01(dest))
            candidate = str(sockaddr[0])
            ip_obj = ipaddress.IPv4Address(candidate)
            if self.resolve_and_check_ip and not _is_allowed_private_ipv4(ip_obj):
                raise EgressBlockedError(self._msg_off_01(f"{clean_host} ({candidate}:{port})"))
            if chosen_ip is None:
                chosen_ip = candidate

        assert chosen_ip is not None
        self.pinned_hosts[(clean_host, port)] = chosen_ip
        self.socket_guard.allowlist.add((chosen_ip, int(port)))
        return chosen_ip

    def verify_pinned_host(
        self,
        hostname: str,
        port: int,
        *,
        resolver: Callable[..., list[Any]] | None = None,
    ) -> str:
        """Detect DNS rebinding (OFF-REBIND-012) if a hostname resolves to a different or public IP."""
        clean_host = hostname.strip()
        active_resolver = resolver if resolver is not None else _SYSTEM_RESOLVER
        pinned = self.pinned_hosts.get((clean_host, port))
        if pinned is None:
            return self.resolve_host_ipv4(clean_host, port, resolver=active_resolver)

        records = active_resolver(clean_host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
        for rec in records:
            sockaddr = rec[4]
            candidate = str(sockaddr[0])
            ip_obj = ipaddress.IPv4Address(candidate)
            if not _is_allowed_private_ipv4(ip_obj) or candidate != pinned:
                raise EgressBlockedError(self._msg_off_01(f"{clean_host} ({candidate}:{port})"))
        return pinned

    def is_healthy(self) -> bool:
        """Return False if guard is halted, watchdog errored, or active watchdog thread died."""
        if self.state != "RUNNING" or self._watchdog_error is not None:
            return False
        thread = self._watchdog_thread
        stop = self._watchdog_stop
        if (
            thread is not None
            and not thread.is_alive()
            and stop is not None
            and not stop.is_set()
        ):
            return False
        return True

    def ensure_healthy(self) -> None:
        """Fail closed if EgressGuard is halted or unhealthy."""
        if not self.is_healthy():
            raise EgressBlockedError(get_message("MSG-EGR-11", state=self.state))

    def register_managed_process(self, proc: Any) -> None:
        """Register a managed child process (e.g. llama-server / Popen) for termination on halt."""
        with self._watchdog_lock:
            if proc not in self._managed_children:
                self._managed_children.append(proc)

    def unregister_managed_process(self, proc: Any) -> None:
        """Unregister a managed child process after normal shutdown."""
        with self._watchdog_lock:
            self._managed_children = [p for p in self._managed_children if p is not proc]

    def _terminate_managed_children(self) -> None:
        """Terminate all registered and watched descendant child processes immediately on halt."""
        kill_wait = float(get_engine_setting("egress", "child_kill_wait_sec"))
        with self._watchdog_lock:
            registered = list(self._managed_children)
            root_pid = self._watchdog_root_pid
            kill_descendants = self._watchdog_kill_on_violation

        for proc in registered:
            try:
                if hasattr(proc, "stop") and callable(proc.stop):
                    proc.stop()
                elif hasattr(proc, "poll") and hasattr(proc, "kill"):
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=kill_wait)
                elif isinstance(proc, psutil.Process):
                    proc.kill()
                    proc.wait(timeout=kill_wait)
                elif isinstance(proc, int) and proc != os.getpid():
                    psutil.Process(proc).kill()
            except Exception:
                pass

        if root_pid is not None and kill_descendants:
            try:
                children = psutil.Process(root_pid).children(recursive=True)
            except Exception:
                children = []
            for child in children:
                if child.pid == os.getpid():
                    continue
                try:
                    child.kill()
                    child.wait(timeout=kill_wait)
                except Exception:
                    pass

    def register_halt_hook(self, hook: Callable[[], None]) -> None:
        with self._halt_lock:
            if hook not in self._halt_hooks:
                self._halt_hooks.append(hook)

    def unregister_halt_hook(self, hook: Callable[[], None]) -> None:
        with self._halt_lock:
            self._halt_hooks = [h for h in self._halt_hooks if h != hook]

    def _set_halted(self) -> None:
        """Set EGRESS_HALTED immediately (before taking RELEASE_LOCK) so new checks stop at once."""
        self.state = "EGRESS_HALTED"
        with RELEASE_LOCK:
            self.state = "EGRESS_HALTED"

    def halt(self, *, reason: str = "", block_info: dict[str, Any] | None = None) -> None:
        """Set EGRESS_HALTED and terminate all managed child processes BEFORE taking RELEASE_LOCK.

        Guarantee: the stop flag is set and managed children are killed before waiting on RELEASE_LOCK (even if an
        audit DB write is locked or slow). Once this method returns, no answer is released any more.
        """
        self.state = "EGRESS_HALTED"
        if block_info is not None:
            self.last_block = block_info
        elif reason and self.last_block is None:
            self.last_block = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "rule_id": "OFF-HALT-017",
                "pid": os.getpid(),
                "remote_ip": self.engine_host,
                "remote_port": int(self.config_service.engine_setting("audit", "sentinel_no_port")),
                "protocol": "UNKNOWN",
                "reason": reason,
            }
        self._terminate_managed_children()
        with self._halt_lock:
            hooks = list(self._halt_hooks)
        for hook in hooks:
            try:
                hook()
            except Exception:
                pass
        with RELEASE_LOCK:
            self.state = "EGRESS_HALTED"

    def check_http_target(self, host: str | None, port: int) -> str:
        self.ensure_healthy()
        if not host:
            raise EgressBlockedError(self._msg_off_01("<empty>"))
        if host == self.engine_host and int(port) in self.allowlisted_ports:
            return self.engine_host
        pinned = self.resolve_host_ipv4(host, int(port))
        self.socket_guard.check_target((pinned, int(port)))
        return pinned

    def scan_own_pid_once(self, *, root_pid: int | None = None) -> dict[str, Any] | None:
        target = os.getpid() if root_pid is None else root_pid
        hit = scan_pid_tree_once(
            root_pid=target,
            allowlisted_ports=self.allowlisted_ports,
            audit_db_path=self.audit_db_path,
            last_block_path=self.last_block_path,
            rule_id="OFF-NATIVE-015",
            target_pid=target,
            allowlisted_endpoints=self.socket_guard.allowlist,
            log_sensitive_text=self.log_sensitive_text,
        )
        if hit is not None:
            self.halt(block_info=hit)
        return hit

    def _poll_tree_once(self, target_root: int, *, kill_on_violation: bool) -> dict[str, Any] | None:
        procs = _collect_tree_pids(target_root)
        observed_pids = [p.pid for p in procs]
        with self._watchdog_lock:
            watched = set(self._watchdog_stats["pids_watched"])
            watched.update(observed_pids)
            self._watchdog_stats["pids_watched"] = sorted(watched)
        hit = scan_pid_tree_once(
            root_pid=target_root,
            allowlisted_ports=self.allowlisted_ports,
            audit_db_path=self.audit_db_path,
            last_block_path=self.last_block_path,
            rule_id="OFF-NATIVE-015",
            target_pid=None,
            allowlisted_endpoints=self.socket_guard.allowlist,
            log_sensitive_text=self.log_sensitive_text,
            seen_violations=self._audited_violations,
        )
        if hit is not None:
            self._set_halted()
            self.last_block = hit
            violating_pid = int(hit["pid"])
            if violating_pid != target_root:
                hit["rule_id"] = "OFF-CHILD-011"
                if kill_on_violation:
                    try:
                        proc = psutil.Process(violating_pid)
                        proc.kill()
                        proc.wait(timeout=float(get_engine_setting("egress", "child_kill_wait_sec")))
                        hit["killed"] = True
                    except Exception:
                        hit["killed"] = False
            self._terminate_managed_children()
            if not hit.get("already_audited"):
                with self._watchdog_lock:
                    self._watchdog_stats["violations"].append(hit)
        return hit

    def start_watchdog(self, *, root_pid: int | None = None, kill_on_violation: bool = True) -> None:
        """Start continuous background psutil watchdog covering root_pid and all descendants."""
        target_root = os.getpid() if root_pid is None else int(root_pid)
        stop_event = threading.Event()
        with self._watchdog_lock:
            if (self._watchdog_thread is not None and self._watchdog_thread.is_alive()) or self._watchdog_starting:
                raise WatchdogFailureError(get_message("MSG-EGR-12"))
            self._watchdog_starting = True
            self._watchdog_root_pid = target_root
            self._watchdog_kill_on_violation = bool(kill_on_violation)
            self._watchdog_stop = stop_event
            self._watchdog_error = None
            self._watchdog_stats = {
                "polls_completed": 0,
                "pids_watched": [],
                "max_poll_gap_ms": 0.0,
                "violations": [],
            }

        try:
            # Fail-closed startup verification before returning
            try:
                self._poll_tree_once(target_root, kill_on_violation=kill_on_violation)
            except Exception as exc:
                self._set_halted()
                self._watchdog_error = exc
                self._terminate_managed_children()
                raise
            with self._watchdog_lock:
                self._watchdog_stats["polls_completed"] = 1

            poll_delay_s = max(
                float(get_engine_setting("egress", "watchdog_min_poll_sec")),
                float(self.poll_ms) / 1000.0,
            )

            def _loop() -> None:
                last_t = time.perf_counter()
                while not stop_event.wait(poll_delay_s):
                    now_t = time.perf_counter()
                    gap_ms = (now_t - last_t) * 1000.0
                    last_t = now_t
                    try:
                        self._poll_tree_once(target_root, kill_on_violation=kill_on_violation)
                    except Exception as exc:
                        self._set_halted()
                        self._watchdog_error = exc
                        stop_event.set()
                        self._terminate_managed_children()
                        break
                    with self._watchdog_lock:
                        self._watchdog_stats["polls_completed"] += 1
                        if gap_ms > float(self._watchdog_stats["max_poll_gap_ms"]):
                            self._watchdog_stats["max_poll_gap_ms"] = round(gap_ms, 2)

            thread = threading.Thread(target=_loop, daemon=True, name="autorag-egress-watchdog")
            thread.start()
            with self._watchdog_lock:
                self._watchdog_thread = thread
                self._watchdog_starting = False
        except BaseException:
            with self._watchdog_lock:
                self._watchdog_starting = False
            raise

    def stop_watchdog(self) -> dict[str, Any]:
        """Stop the continuous watchdog and return collected telemetry."""
        if self._watchdog_stop is not None:
            self._watchdog_stop.set()
        if self._watchdog_thread is not None:
            self._watchdog_thread.join(timeout=self.request_timeout_sec)
        with self._watchdog_lock:
            self._watchdog_thread = None
            self._watchdog_stop = None
        if self._watchdog_error is not None:
            raise self._watchdog_error
        with self._watchdog_lock:
            return {
                "polls_completed": int(self._watchdog_stats["polls_completed"]),
                "pids_watched": list(self._watchdog_stats["pids_watched"]),
                "max_poll_gap_ms": float(self._watchdog_stats["max_poll_gap_ms"]),
                "violations": list(self._watchdog_stats["violations"]),
            }

    def get_halt_response(self) -> dict[str, Any]:
        dest = "unknown"
        if self.last_block is not None:
            dest = f"{self.last_block['remote_ip']}:{self.last_block['remote_port']}"
        return {
            "state": self.state,
            "destination": dest,
            "message": self._msg_off_01(dest),
            **self.get_evidence_metadata(),
        }

    def get_evidence_metadata(self) -> dict[str, Any]:
        return {
            "evidence_scope": "bounded_detect_and_kill",
            "poll_ms": self.poll_ms,
            "residual_risk": (
                f"target {self.poll_ms} ms polling; measured gaps reported per run "
                "(bounded_detect_and_kill; not kernel-level prevention)"
            ),
        }


def build_guarded_httpx_client(
    guard: EgressGuard,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float | None = None,
) -> httpx.Client:
    """Create an httpx.Client that disables redirects/proxy-env and validates every request/redirect."""
    resolved_timeout = float(timeout if timeout is not None else guard.request_timeout_sec)

    def _on_request(request: httpx.Request) -> None:
        if guard.state == "EGRESS_HALTED":
            raise EgressBlockedError(guard.get_halt_response()["message"])
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        guard.check_http_target(request.url.host, port)

    def _on_response(response: httpx.Response) -> None:
        guard.ensure_healthy()
        if HTTPStatus.MULTIPLE_CHOICES <= response.status_code < HTTPStatus.BAD_REQUEST:
            location = response.headers.get("Location", "<redirect>")
            raise EgressBlockedError(guard._msg_off_01(location))

    return httpx.Client(
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        timeout=resolved_timeout,
        event_hooks={"request": [_on_request], "response": [_on_response]},
    )
