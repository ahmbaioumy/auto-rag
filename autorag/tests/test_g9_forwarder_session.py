"""G9 fix 2f/2g: the loopback forwarder's session rules.

- `connect_timeout_sec` (the query timeout) limits the connect; an open session has no lifetime limit.
- After one direction ended, the other may stay quiet up to the query timeout, counted from the later of "first
  direction ended" and "last data"; when both ended and everything is delivered, the session ends at once.
- stop() ends every session at once, also one still connecting or not yet registered, and close() leaves no thread.
- At most `forwarder_max_sessions` sessions; the accept loop survives a failed thread start.

No SQL needed: a local fake server stands behind the forwarder. Every wait is a small multiple of the timeouts.
"""

from __future__ import annotations

import select
import socket
import threading
import time
import types
import unittest
from typing import Callable
from unittest import mock

import psutil

from autorag.engine.egress_guard import LoopbackForwarder

_CONNECT = 0.3
_LONG_QUERY = 3.0  # query timeout for the half-close tests: clearly above forwarder_join_timeout_sec (1.0)
_PAUSE = 1.6  # above forwarder_join_timeout_sec, below _LONG_QUERY


class _FakeServer:
    """Fake upstream: every accepted connection runs `handler(conn)` in its own thread."""

    def __init__(self, handler: Callable[[socket.socket], None]) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = int(self._sock.getsockname()[1])
        self._handler = handler
        self._threads: list[threading.Thread] = []
        self.release = threading.Event()  # handlers that wait "forever" wait on this
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            t = threading.Thread(target=self._serve, args=(conn,), daemon=True)
            self._threads.append(t)
            t.start()

    def _serve(self, conn: socket.socket) -> None:
        with conn:
            try:
                self._handler(conn)
            except OSError:
                pass

    def close(self) -> None:
        self.release.set()
        self._sock.close()
        self._thread.join(5)
        for t in list(self._threads):
            t.join(5)


def _echo(conn: socket.socket) -> None:
    conn.settimeout(15)
    while True:
        data = conn.recv(4096)
        if not data:
            return
        conn.sendall(data)


def _read_to_eof(conn: socket.socket) -> bytes:
    got = b""
    while True:
        part = conn.recv(4096)
        if not part:
            return got
        got += part


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            break
        buf += part
    return buf


def _recv_all(sock: socket.socket, timeout: float = 10.0) -> bytes:
    """Everything until EOF; a reset also ends it."""
    sock.settimeout(timeout)
    got = b""
    try:
        while True:
            part = sock.recv(65536)
            if not part:
                break
            got += part
    except OSError:
        pass
    return got


def _wait_for(cond: Callable[[], bool], timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class TestForwarderSession(unittest.TestCase):
    def _open(self, handler, connect_timeout: float = _CONNECT):  # type: ignore[no-untyped-def]
        server = _FakeServer(handler)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=connect_timeout)
        self.addCleanup(forwarder.close)
        client = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        self.addCleanup(client.close)
        return server, forwarder, client

    def _assert_session_ended(self, client: socket.socket, within: float) -> None:
        t0 = time.monotonic()
        client.settimeout(within + 2.0)
        try:
            data = client.recv(10)
        except OSError:
            data = b""
        self.assertEqual(data, b"")  # EOF or reset, never data
        self.assertLess(time.monotonic() - t0, within)

    # ---- long-lived sessions -------------------------------------------------------------------------------------
    def test_data_flow_longer_than_five_times_the_connect_timeout_is_not_cut(self) -> None:
        _s, _f, client = self._open(_echo)
        end = time.monotonic() + 6 * _CONNECT
        sent = 0
        while time.monotonic() < end:
            client.sendall(b"ping")
            self.assertEqual(_recv_exact(client, 4), b"ping")
            sent += 1
            time.sleep(0.1)
        self.assertGreater(sent, 10)
        client.sendall(b"last")  # still alive after more than five connect timeouts
        self.assertEqual(_recv_exact(client, 4), b"last")

    def test_long_silence_then_data_still_works(self) -> None:
        _s, _f, client = self._open(_echo)
        client.sendall(b"one")
        self.assertEqual(_recv_exact(client, 3), b"one")
        time.sleep(4 * _CONNECT)  # silent both ways, no direction ended: no limit applies
        client.sendall(b"two")
        self.assertEqual(_recv_exact(client, 3), b"two")

    def test_server_side_silence_longer_than_the_connect_timeout_then_reply(self) -> None:
        def slow_reply(conn: socket.socket) -> None:
            conn.settimeout(15)
            _recv_exact(conn, 3)
            time.sleep(3 * _CONNECT + 0.3)  # a slow query: the upstream socket must not time out reading
            conn.sendall(b"answer")
            time.sleep(0.2)

        _s, _f, client = self._open(slow_reply)
        client.sendall(b"qry")
        self.assertEqual(_recv_exact(client, 6), b"answer")

    # ---- half-close ----------------------------------------------------------------------------------------------
    def test_delayed_answer_after_half_close_arrives_whole(self) -> None:
        answer = b"r" * 5000

        def think_then_answer(conn: socket.socket) -> None:
            conn.settimeout(15)
            _read_to_eof(conn)
            time.sleep(_PAUSE)  # computes silently after the client's FIN, longer than forwarder_join_timeout_sec
            conn.sendall(answer)

        _s, _f, client = self._open(think_then_answer, connect_timeout=_LONG_QUERY)
        client.sendall(b"request")
        client.shutdown(socket.SHUT_WR)
        self.assertEqual(_recv_all(client), answer)

    def test_pause_while_the_answer_is_delivered(self) -> None:
        def answer_with_pause(conn: socket.socket) -> None:
            conn.settimeout(15)
            _read_to_eof(conn)
            conn.sendall(b"a" * 300)
            time.sleep(_PAUSE)  # gap inside the answer, longer than forwarder_join_timeout_sec
            conn.sendall(b"b" * 300)

        _s, _f, client = self._open(answer_with_pause, connect_timeout=_LONG_QUERY)
        client.sendall(b"request")
        client.shutdown(socket.SHUT_WR)
        self.assertEqual(_recv_all(client), b"a" * 300 + b"b" * 300)

    def test_server_close_after_fin_ends_the_session_at_once(self) -> None:
        def answer_and_close(conn: socket.socket) -> None:
            conn.settimeout(15)
            _read_to_eof(conn)
            conn.sendall(b"done")

        _s, forwarder, client = self._open(answer_and_close, connect_timeout=_LONG_QUERY)
        t0 = time.monotonic()
        client.sendall(b"request")
        client.shutdown(socket.SHUT_WR)
        self.assertEqual(_recv_all(client), b"done")
        self.assertLess(time.monotonic() - t0, 1.0)  # not the 3 s quiet limit
        self.assertTrue(_wait_for(lambda: forwarder.active_sessions == 0, 1.0))

    def test_quiet_limit_after_half_close_ends_a_silent_session(self) -> None:
        server_holder: list[_FakeServer] = []

        def never_answer(conn: socket.socket) -> None:
            _read_to_eof(conn)
            server_holder[0].release.wait(10)

        server, forwarder, client = self._open(never_answer)
        server_holder.append(server)
        client.sendall(b"request")
        client.shutdown(socket.SHUT_WR)
        self._assert_session_ended(client, within=_CONNECT + 1.0)
        self.assertTrue(_wait_for(lambda: forwarder.active_sessions == 0, 1.0))

    def test_slow_consumer_gets_every_byte(self) -> None:
        blob = bytes(range(256)) * 4096  # 1 MiB, far more than the socket buffers hold

        def dump_and_close(conn: socket.socket) -> None:
            conn.settimeout(15)
            conn.sendall(blob)

        _s, _f, client = self._open(dump_and_close)
        client.settimeout(10)
        got = b""
        while True:
            part = client.recv(32768)
            if not part:
                break
            got += part
            time.sleep(0.005)  # slow reader: each step stays far below the quiet limit
        self.assertEqual(got, blob)

    # ---- stop / halt ---------------------------------------------------------------------------------------------
    def test_stop_during_silence_ends_the_session_within_a_second(self) -> None:
        _s, forwarder, client = self._open(_echo)
        client.sendall(b"hi")
        self.assertEqual(_recv_exact(client, 2), b"hi")
        time.sleep(2 * _CONNECT)
        forwarder.stop()
        self._assert_session_ended(client, within=1.0)
        self.assertTrue(_wait_for(lambda: forwarder.active_sessions == 0, 1.0))

    def test_stop_while_connecting_ends_the_session(self) -> None:
        real_select = select.select
        in_connect = threading.Event()

        def connect_never_ready(r, w, x, t):  # type: ignore[no-untyped-def]
            if not r and w and x:  # the forwarder's connect wait: report "still connecting"
                in_connect.set()
                time.sleep(t)
                return [], [], []
            return real_select(r, w, x, t)

        with mock.patch("autorag.engine.egress_guard.select", types.SimpleNamespace(select=connect_never_ready)):
            _s, forwarder, client = self._open(_echo, connect_timeout=_LONG_QUERY)
            self.assertTrue(in_connect.wait(3.0))
            self.assertEqual(forwarder.active_sessions, 1)  # registered before the connect
            forwarder.stop()
            self._assert_session_ended(client, within=1.0)
            self.assertTrue(_wait_for(lambda: forwarder.active_sessions == 0, 1.0))

    def test_stop_between_accept_and_registration_closes_the_client(self) -> None:
        server = _FakeServer(_echo)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        self.addCleanup(forwarder.close)
        real_admit = forwarder._admit

        def stop_first(sock: socket.socket) -> None:
            forwarder.stop()  # the halt lands after accept(), before the session is registered
            real_admit(sock)

        forwarder._admit = stop_first  # type: ignore[method-assign]
        client = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        self.addCleanup(client.close)
        self._assert_session_ended(client, within=1.0)
        self.assertEqual(forwarder.accepted, 1)
        self.assertEqual(forwarder.refused, 1)
        self.assertEqual(forwarder.active_sessions, 0)

    def test_session_never_calls_a_blocking_resolver_and_close_leaves_no_thread(self) -> None:
        server = _FakeServer(_echo)
        self.addCleanup(server.close)
        release_resolver = threading.Event()
        resolver_called = threading.Event()

        def hanging_resolver(*args, **kwargs):  # type: ignore[no-untyped-def]
            resolver_called.set()
            release_resolver.wait(5)
            raise AssertionError("session entered the resolver")

        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_LONG_QUERY)
        self.addCleanup(forwarder.close)
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(client.close)
        try:
            with mock.patch("autorag.engine.egress_guard.socket.getaddrinfo", side_effect=hanging_resolver):
                client.settimeout(1.0)
                client.connect((forwarder.listen_host, forwarder.listen_port))  # numeric sockaddr, no client-side lookup
                client.sendall(b"ping")
                self.assertEqual(_recv_exact(client, 4), b"ping")
                self.assertFalse(resolver_called.is_set())
                forwarder.close()
                self.assertEqual(forwarder.active_sessions, 0)
                self.assertFalse(forwarder._thread.is_alive())
        finally:
            release_resolver.set()

    def test_constructor_refuses_a_target_that_is_not_a_numeric_ipv4_address(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError

        for target in ("not-an-ip.example", "localhost", "::1", "", "127.1"):
            with self.subTest(target=target):
                guard = mock.Mock()
                threads_before = {t.ident for t in threading.enumerate()}
                listeners_before = self._listening_ports()
                with (
                    mock.patch.object(socket, "getaddrinfo") as getaddrinfo,
                    mock.patch.object(socket, "gethostbyname") as gethostbyname,
                    mock.patch.object(socket, "socket", side_effect=AssertionError("socket created")) as sock_ctor,
                    mock.patch.object(threading.Thread, "start", side_effect=AssertionError("thread started")) as start,
                ):
                    with self.assertRaises(EgressBlockedError):
                        LoopbackForwarder(target, 1433, connect_timeout_sec=_CONNECT, egress_guard=guard)
                getaddrinfo.assert_not_called()
                gethostbyname.assert_not_called()
                sock_ctor.assert_not_called()
                start.assert_not_called()
                guard.register_halt_hook.assert_not_called()
                self.assertEqual({t.ident for t in threading.enumerate()}, threads_before)
                self.assertEqual(self._listening_ports(), listeners_before)

    @staticmethod
    def _listening_ports() -> set[int]:
        return {
            c.laddr.port
            for c in psutil.Process().net_connections(kind="tcp")
            if c.status == psutil.CONN_LISTEN
        }

    def test_session_thread_started_after_stop_never_attempts_connect(self) -> None:
        server = _FakeServer(_echo)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        self.addCleanup(forwarder.close)
        entered, proceed = threading.Event(), threading.Event()
        real_handle = forwarder._handle_client

        def delayed_handle(client_sock: socket.socket) -> None:
            entered.set()
            proceed.wait(2.0)
            real_handle(client_sock)

        forwarder._handle_client = delayed_handle  # type: ignore[method-assign]
        connect_attempts: list[tuple[str, int]] = []
        real_connect_ex = socket.socket.connect_ex

        def tracked_connect_ex(sock: socket.socket, address):  # type: ignore[no-untyped-def]
            connect_attempts.append(address)
            return real_connect_ex(sock, address)

        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(client.close)
        client.settimeout(2.0)
        client.connect((forwarder.listen_host, forwarder.listen_port))
        try:
            self.assertTrue(entered.wait(1.0))
            forwarder.stop()
            with mock.patch.object(socket.socket, "connect_ex", tracked_connect_ex):
                proceed.set()
                self._assert_session_ended(client, within=1.0)
                self.assertTrue(_wait_for(lambda: forwarder.active_sessions == 0, 1.0))
            self.assertEqual(connect_attempts, [])
        finally:
            proceed.set()

    def test_stop_during_a_blocked_send_ends_the_session(self) -> None:
        def flood(conn: socket.socket) -> None:
            conn.settimeout(5)
            chunk = b"z" * 65536
            while True:
                conn.sendall(chunk)  # ends with an error once the forwarder closes the session

        _s, forwarder, client = self._open(flood)
        time.sleep(0.5)  # the client never reads: the forwarder's send to it is blocked
        self.assertEqual(forwarder.active_sessions, 1)
        t0 = time.monotonic()
        forwarder.stop()
        self.assertTrue(_wait_for(lambda: forwarder.active_sessions == 0, 1.0))
        self.assertLess(time.monotonic() - t0, 1.0)
        _recv_all(client, timeout=3.0)  # buffered bytes, then EOF or reset

    # ---- admission -----------------------------------------------------------------------------------------------
    def test_thread_start_fails_once_then_the_next_connection_works(self) -> None:
        server = _FakeServer(_echo)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        self.addCleanup(forwarder.close)
        real_start = threading.Thread.start
        failed: list[threading.Thread] = []

        def flaky_start(thread: threading.Thread) -> None:
            if not failed and getattr(thread, "_target", None) == forwarder._handle_client:
                failed.append(thread)
                raise RuntimeError("can't start new thread")
            real_start(thread)

        with mock.patch.object(threading.Thread, "start", flaky_start):
            first = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
            self.addCleanup(first.close)
            self._assert_session_ended(first, within=1.0)
            second = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=5)
            self.addCleanup(second.close)
            second.sendall(b"ok")
            self.assertEqual(_recv_exact(second, 2), b"ok")
        self.assertEqual(len(failed), 1)
        self.assertEqual(forwarder.refused, 1)

    def test_session_limit_refuses_and_counts_extra_clients(self) -> None:
        server = _FakeServer(_echo)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        self.addCleanup(forwarder.close)
        forwarder._max_sessions = 2  # the setting is forwarder_max_sessions; a small value keeps the test short

        def connect() -> socket.socket:
            sock = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=5)
            self.addCleanup(sock.close)
            return sock

        a, b = connect(), connect()
        for sock in (a, b):
            sock.sendall(b"x")
            self.assertEqual(_recv_exact(sock, 1), b"x")
        extra = connect()
        self._assert_session_ended(extra, within=1.0)
        self.assertEqual(forwarder.refused, 1)
        a.close()
        self.assertTrue(_wait_for(lambda: forwarder.active_sessions < 2, 2.0))
        again = connect()
        again.sendall(b"y")
        self.assertEqual(_recv_exact(again, 1), b"y")
        self.assertEqual(forwarder.refused, 1)

    # ---- cleanup -------------------------------------------------------------------------------------------------
    def test_no_thread_or_socket_left_after_sessions_and_close(self) -> None:
        before = set(threading.enumerate())
        server = _FakeServer(_echo)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        ports = {forwarder.listen_port, server.port}
        done = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        done.sendall(b"x")
        self.assertEqual(_recv_exact(done, 1), b"x")
        done.close()
        silent = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        silent.sendall(b"y")
        self.assertEqual(_recv_exact(silent, 1), b"y")
        forwarder.close()  # one silent session still open
        self.assertEqual(forwarder.active_sessions, 0)
        silent.close()
        server.close()
        self.assertTrue(_wait_for(lambda: not (set(threading.enumerate()) - before), 3.0))
        self.assertEqual(set(threading.enumerate()) - before, set())  # no thread of ours left (others' do not count)

        def ours() -> list[object]:
            return [
                c
                for c in psutil.Process().net_connections(kind="tcp")
                if (c.laddr and c.laddr.port in ports) or (c.raddr and c.raddr.port in ports)
            ]

        self.assertTrue(_wait_for(lambda: not ours(), 3.0))
        self.assertEqual(ours(), [])


if __name__ == "__main__":
    unittest.main()
